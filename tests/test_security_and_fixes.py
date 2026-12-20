"""Regression tests covering security hardening and bug fixes from full audit."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

from ppt_engine import native_restyle as nr
from ppt_engine import reconstruct as rc
from ppt_engine.ark_client import VolcengineArkService
from ppt_engine.config import EngineSettings
from ppt_engine.markdown_compiler import parse_structured_ppt_markdown
from ppt_engine.models_v2 import BrandKit
from ppt_engine.schemas import ColorPalette, DeckOptions, OCRTextItem, Project, SlideCard
from ppt_engine.security import parse_safe_xml, sanitize_svg
from ppt_engine.storage import ProjectStore
from ppt_engine.workflow import PPTWorkflowEngine, is_slide_exportable
from server import create_app


def _make_png_bytes(color: tuple[int, int, int] = (240, 245, 255), size: tuple[int, int] = (64, 36)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_test_client(tmp_path: Path) -> tuple[TestClient, EngineSettings, ProjectStore]:
    settings = EngineSettings(
        gemini_api_key="test-key-placeholder",
        data_dir=tmp_path,
        stagger_seconds=0.0,
    )
    app = create_app(settings_override=settings)
    return TestClient(app), settings, ProjectStore(tmp_path)


def test_media_allowlist_blocks_sensitive_files(tmp_path: Path):
    client, _settings, store = _make_test_client(tmp_path)
    (tmp_path / "settings.json").write_text('{"gemini_api_key":"secret"}', encoding="utf-8")
    (tmp_path / "jobs_state.json").write_text("[]", encoding="utf-8")
    proj = Project(name="media-guard", pages=[SlideCard(title="P1", content="hello")])
    store.save_project(proj)
    store.save_unique_bytes(proj.id, "slides", "ok", "png", _make_png_bytes())

    assert client.get("/media/settings.json").status_code == 404
    assert client.get("/media/jobs_state.json").status_code == 404
    assert client.get(f"/media/projects/{proj.id}/project.json").status_code == 404

    slide_files = list(store.subdir(proj.id, "slides").glob("*.png"))
    assert len(slide_files) == 1
    ok = client.get(f"/media/projects/{proj.id}/slides/{slide_files[0].name}")
    assert ok.status_code == 200
    assert ok.headers.get("x-content-type-options") == "nosniff"


def test_traversal_delete_and_cors_guard(tmp_path: Path):
    client, _settings, store = _make_test_client(tmp_path)
    proj = Project(name="keep-me", pages=[SlideCard(title="P1", content="ok")])
    store.save_project(proj)

    r1 = client.delete("/api/projects/%2E%2E")
    assert r1.status_code in (400, 404)
    r2 = client.delete("/api/brand-kits/%2E%2E")
    assert r2.status_code in (400, 404)
    assert store.load_project(proj.id) is not None

    blocked = client.get("/api/meta", headers={"Origin": "https://evil.example"})
    assert blocked.status_code == 403

    allowed = client.get("/api/meta", headers={"Origin": "http://127.0.0.1:5173"})
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-credentials") != "true"


def test_upload_rejects_svg_and_html(tmp_path: Path):
    client, _settings, store = _make_test_client(tmp_path)
    proj = Project(name="upload-guard", pages=[SlideCard(title="P1", content="ok")])
    store.save_project(proj)
    page_id = proj.pages[0].id
    kit = store.save_brand_kit(BrandKit(name="kit1"))

    svg_payload = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    html_payload = b"<html><body>hi</body></html>"

    assert client.post(
        f"/api/projects/{proj.id}/bg-template",
        files={"file": ("bg.svg", svg_payload, "image/svg+xml")},
    ).status_code == 400
    assert client.post(
        f"/api/projects/{proj.id}/pages/{page_id}/assets",
        files={"file": ("a.html", html_payload, "text/html")},
    ).status_code == 400
    assert client.post(
        f"/api/brand-kits/{kit.id}/logo",
        files={"file": ("logo.svg", svg_payload, "image/svg+xml")},
    ).status_code == 400


def test_zip_import_sanitizes_traversal_and_svg_xml_guards(tmp_path: Path):
    store = ProjectStore(tmp_path)
    sentinel = tmp_path / "settings.json"
    sentinel.write_text("SAFE", encoding="utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        proj_json = {
            "id": "src1",
            "name": "evil",
            "pages": [
                {
                    "id": "p1",
                    "type": "text",
                    "title": "P1",
                    "content": "hello",
                    "generated_image_path": "__PROJECT_ROOT__/../../settings.json",
                }
            ],
        }
        zf.writestr("project.json", json.dumps(proj_json))
        zf.writestr("slides/p1.png", _make_png_bytes())

    with pytest.raises(ValueError, match="Unsafe path"):
        store.import_project_bundle(buf.getvalue(), new_project_id="imp_safe")
    assert not (tmp_path / "projects" / "imp_safe").exists()
    assert sentinel.read_text(encoding="utf-8") == "SAFE"

    cleaned = sanitize_svg('<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script><rect onload="y()" width="10" height="10"/></svg>')
    assert "<script" not in cleaned.lower()
    assert "onload" not in cleaned.lower()
    with pytest.raises(ValueError):
        parse_safe_xml('<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg>&xxe;</svg>')


def test_native_restyle_rollback_hex_retries_and_dark_palette(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert nr._rgb("#FFF") == nr._rgb("#FFFFFF")
    dark_opts = DeckOptions(color_palette=ColorPalette(main="#38BDF8", secondary="#0B1120", accent="#818CF8"))
    pal = nr._resolve_palette(dark_opts)
    assert pal["canvas"] == "#0B1120"
    assert pal["text"] == "#F8FAFC"

    calls = 0

    def bad_provider(_slide, _idx):
        nonlocal calls
        calls += 1
        return "not-an-svg"

    assert nr._generate_valid_svg(bad_provider, SlideCard(title="T"), 0, layout="", has_brand_background=False, retries=0) is None
    assert calls == 1

    def failing_compile(slide, _svg, **_kw):
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text_frame.text = "partial"
        raise RuntimeError("boom")

    monkeypatch.setattr(nr, "add_svg_as_native_pptx_shapes", failing_compile)
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg_bytes = _make_png_bytes((255, 255, 255), (160, 90))
    info = nr.compile_native_slide(slide, svg_text="<svg xmlns='http://www.w3.org/2000/svg'/>", brand_background=bg_bytes)
    assert "compile_error" in info
    tags = [el.tag.rsplit("}", 1)[-1] for el in slide.shapes._spTree]
    assert "nvGrpSpPr" in tags and "grpSpPr" in tags
    assert sum(1 for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE) == 1
    assert sum(1 for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text == "partial") == 0


def test_reconstruct_fixes(tmp_path: Path):
    ocr = [
        OCRTextItem(original_text="AI", bounding_box=[10, 10, 40, 80]),
        OCRTextItem(original_text="1", bounding_box=[50, 10, 80, 40]),
        OCRTextItem(original_text="%", bounding_box=[50, 45, 80, 80]),
    ]
    spec = {
        "canvas": "#FFFFFF",
        "blocks": [
            {"role": "line", "box": [200, 100, 202, 900], "stroke": "#CBD5E1"},
            {"role": "text", "box": [10, 10, 40, 80], "text": "AI"},
            {"role": "table", "box": [300, 100, 600, 900], "table": {"cols": ["1", "%"], "rows": []}},
        ],
    }
    norm = rc.normalize_spec(spec, ocr)
    assert any(b["role"] == "line" for b in norm["blocks"])
    img = Image.new("RGB", (400, 225), (255, 255, 255))
    cal = rc.calibrate_spec(norm, img, ocr)
    assert any(b["role"] == "line" for b in cal["blocks"])
    topped = rc.top_up_missing_ocr_text(
        {"blocks": [{"role": "text", "box": [0, 0, 20, 20], "text": "1"}, {"role": "text", "box": [0, 30, 20, 50], "text": "%"}]},
        [OCRTextItem(original_text="1%", bounding_box=[10, 10, 30, 60])],
    )
    assert len(topped["blocks"]) == 3

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    tb = rc._add_textbox(
        s,
        box=[100, 100, 300, 800],
        text="第一行\n第二行",
        font_pt=14,
        font_face="Arial",
        color_hex="#111111",
        bold=True,
        align="left",
        w_in=13.333,
        h_in=7.5,
        runs=[
            {"text": "第一行", "color": "#111111", "bold": None},
            {"text": "\n第二行", "color": "#2563EB", "bold": False},
        ],
    )
    assert len(tb.text_frame.paragraphs) == 2
    assert tb.text_frame.paragraphs[0].text == "第一行"
    assert tb.text_frame.paragraphs[0].runs[0].font.bold is True
    assert tb.text_frame.paragraphs[1].text == "第二行"
    assert tb.text_frame.paragraphs[1].runs[0].font.bold is False

    rc._draw_table(
        s,
        {"box": [400, 100, 550, 900]},
        {"cols": ["列A", "列B"], "rows": []},
        font_face="Arial",
        w_in=13.333,
        h_in=7.5,
        default_body_color="#333333",
        default_line="#CCCCCC",
    )

    salvaged = rc._salvage_truncated_json('{"canvas":"#FFFFFF","blocks":[{"role":"text","text":"ok"},{"role":"text","text":"cut')
    assert salvaged is not None and len(salvaged["blocks"]) >= 1 and salvaged["blocks"][0]["text"] == "ok"


def test_markdown_compiler_fixes():
    md = """# P01 封面与定位
## 1. 页面定位
- **页码**：P01
- 核心一句话定位
## 5. 演讲者备注
开场白
## 6. 延伸备忘
不应漏进演讲备注

## Page 2 实施路线
不上屏备注：第二页口播内容
- 关键举措

<!-- 以下内容不上页 -->
## Page 3 附录草稿
不该生成
"""
    deck = parse_structured_ppt_markdown(md)
    assert len(deck.slides) == 2
    assert deck.slides[0].page_num == 1
    assert "不应漏进演讲备注" not in deck.slides[0].speaker_notes
    assert "不应漏进演讲备注" in deck.slides[0].content
    assert deck.slides[1].page_num == 2
    assert "第二页口播内容" in deck.slides[1].speaker_notes


def test_workflow_export_ocr_flags_brand_kit_and_ark_ocr_gate(tmp_path: Path):
    client, settings, store = _make_test_client(tmp_path)
    engine = PPTWorkflowEngine(settings, store=store)

    spec_slide = SlideCard(
        title="重建页",
        content="正文",
        reconstruct_spec={"canvas": "#FFFFFF", "blocks": [{"role": "text", "box": [100, 100, 200, 600], "text": "旧标题", "font_size_px": 24, "color": "#111111"}]},
        ocr_items=[OCRTextItem(original_text="旧标题", new_text="新标题", bounding_box=[100, 100, 200, 600])],
    )
    assert is_slide_exportable(spec_slide, "reconstruct_pptx") is True
    assert is_slide_exportable(spec_slide, "image_pptx") is False

    text_only = SlideCard(title="纯文本", content="内容")
    assert is_slide_exportable(text_only, "native_restyle_pptx") is True
    assert is_slide_exportable(text_only, "delivery_pack") is False

    proj = Project(name="wf-fixes", pages=[spec_slide])
    store.save_project(proj)

    out_pptx = engine.export_project(proj.id, mode="reconstruct_pptx")
    assert out_pptx.exists() and out_pptx.stat().st_size > 0

    updated_slide = engine.studio_apply_reconstructed_spec(proj.id, spec_slide.id)
    assert updated_slide.reconstruct_spec["blocks"][0]["text"] == "新标题"

    # OCR flag persistence clears stale erased path
    ocr_id = spec_slide.ocr_items[0].id
    store.mutate_project(proj.id, lambda p: setattr(p.pages[0], "erased_image_path", str(tmp_path / "stale.png")) or p)
    r_flag = client.patch(
        f"/api/projects/{proj.id}/pages/{spec_slide.id}/ocr-flags",
        json={"items": [{"id": ocr_id, "is_artistic": True}]},
    )
    assert r_flag.status_code == 200
    reloaded = store.load_project(proj.id)
    assert reloaded is not None and reloaded.pages[0].ocr_items[0].is_artistic is True
    assert reloaded.pages[0].erased_image_path is None

    # Brand kit apply hydrates visual_dna when reference image exists
    kit = BrandKit(name="vk", style_prompt="蓝白政企")
    ref_path = store.save_brand_kit_reference_image(kit.id, "ref.png", _make_png_bytes())
    kit.reference_image_path = str(ref_path)
    kit.style_gene = {"summary_prompt": "legacy"}
    store.save_brand_kit(kit)
    r_bk = client.post(f"/api/projects/{proj.id}/apply-brand-kit/{kit.id}")
    assert r_bk.status_code == 200
    reloaded2 = store.load_project(proj.id)
    assert reloaded2 is not None and reloaded2.style_gene is not None
    assert reloaded2.style_gene.visual_dna == "蓝白政企"

    # Trial unbind honors brand_kit_id_explicit=True with None & isolates artifacts under trial/<id>/
    class _FakeGen:
        def generate_image(self, *args, **kwargs):
            return _make_png_bytes((20, 40, 80), (160, 90))

    engine_fake = PPTWorkflowEngine(settings, store=store, gemini=_FakeGen())
    draft = engine_fake._build_trial_draft(
        reloaded2,
        page_ids=[spec_slide.id],
        brand_kit_id=None,
        brand_kit_id_explicit=True,
    )
    assert draft["brand_kit_id"] is None
    assert spec_slide.id in draft["images"]
    trial_img = Path(draft["images"][spec_slide.id])
    assert trial_img.exists() and f"/trial/{draft['id']}/" in trial_img.as_posix()
    assert not list(store.subdir(proj.id, "slides").glob("*"))
    engine_fake.cleanup_trial_files(proj.id, draft["id"])
    assert not trial_img.exists()

    # Ark cross-provider OCR fallback defaults to False
    ark_settings = EngineSettings(provider="volcengine", ark_api_key="ark-test", gemini_api_key="gem-test", data_dir=tmp_path)
    assert ark_settings.allow_cross_provider_ocr is False
    ark = VolcengineArkService(ark_settings)
    assert ark._gemini_ocr_fallback is None


def test_validate_external_url_allows_tun_fake_ip_for_public_domains_but_blocks_ssrf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket
    from ppt_engine.security import validate_external_url

    # 1. Public domain resolving to Clash / Surge TUN Fake-IP (198.18.0.235) MUST be permitted
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.235", port))],
    )
    assert (
        validate_external_url("https://ark.cn-beijing.volces.com/api/v3", allow_private=False)
        == "https://ark.cn-beijing.volces.com/api/v3"
    )

    # 2. Direct literal Fake-IP or LAN/loopback/IMDS literal IPs MUST still be rejected
    for bad_lit in (
        "https://198.18.0.235/api/v3",
        "https://127.0.0.1/api",
        "https://192.168.1.10/api",
        "https://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(ValueError):
            validate_external_url(bad_lit, allow_private=False)

    # 3. DNS rebinding of a domain to real LAN / loopback / IMDS IPs MUST still be rejected
    for rebind_ip in ("127.0.0.1", "10.0.0.8", "192.168.0.1", "169.254.169.254"):
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, port, _ip=rebind_ip, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_ip, port))],
        )
        with pytest.raises(ValueError):
            validate_external_url("https://rebind.example.com/api", allow_private=False)

