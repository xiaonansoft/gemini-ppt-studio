"""Tests for reverse-engineered native reconstruction (effect image -> 100% editable PPTX)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Type

import numpy as np
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from ppt_engine.reconstruct import (
    ReconstructBlockSchema,
    ReconstructPageSchema,
    ReconstructTableSchema,
    ReconstructTextRunSchema,
    build_reconstruct_prompt,
    build_text_free_canvas,
    calibrate_spec,
    compose_background,
    export_reconstructed_pptx,
    normalize_spec,
    ocr_text_coverage,
    reconstruct_slide_from_image,
)
from ppt_engine.schemas import DeckOptions, OCRTextItem


# ---------------------------------------------------------------------------
# Synthetic effect image (1600x900, flat shapes + ink blocks)
# ---------------------------------------------------------------------------

W, H = 1600, 900


def _make_effect_image() -> bytes:
    img = Image.new("RGB", (W, H), (250, 250, 252))
    d = ImageDraw.Draw(img)
    # title ink (top-left)
    d.rectangle([60, 52, 400, 78], fill=(30, 41, 59))
    # rounded card
    d.rounded_rectangle([40, 110, 1560, 360], radius=16, fill=(255, 255, 255), outline=(203, 213, 225), width=3)
    # pill badges inside card
    for i in range(2):
        x0 = 80 + i * 320
        d.rounded_rectangle([x0, 290, x0 + 280, 330], radius=20, fill=(230, 235, 250), outline=(170, 180, 215), width=2)
        d.rectangle([x0 + 40, 305, x0 + 150, 318], fill=(60, 90, 170))
    # blue table header band with white header ink
    d.rectangle([40, 400, 1560, 450], fill=(37, 99, 235))
    for c in range(4):
        cx = 70 + c * 370
        d.rectangle([cx, 415, cx + 90, 435], fill=(255, 255, 255))
    # zebra rows with dark ink
    for r in range(3):
        y0 = 450 + r * 80
        if r % 2 == 1:
            d.rectangle([40, y0, 1560, y0 + 80], fill=(244, 248, 255))
        for c in range(4):
            cx = 70 + c * 370
            d.rectangle([cx, y0 + 24, cx + 110, y0 + 44], fill=(50, 50, 60))
    # blue rounded footer bar + short white ink towards its right
    d.rounded_rectangle([40, 760, 1560, 840], radius=36, fill=(37, 99, 235))
    d.rectangle([900, 790, 1200, 810], fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _ocr_items() -> list[OCRTextItem]:
    # bounding boxes use the project's 0..1000 normalized space
    return [
        OCRTextItem(id="t1", original_text="示例标题", bounding_box=[57, 37, 86, 250], font_size=32, font_color="#1E293B", font_weight="bold", text_align="left"),
        OCRTextItem(id="p1", original_text="胶囊甲", bounding_box=[340, 50, 353, 100], font_size=14, font_color="#1E40AF", text_align="center"),
        OCRTextItem(id="p2", original_text="胶囊乙", bounding_box=[340, 250, 353, 300], font_size=14, font_color="#1E40AF", text_align="center"),
        OCRTextItem(id="h1", original_text="编号", bounding_box=[448, 45, 495, 95], font_size=14, font_color="#FFFFFF", text_align="center"),
        OCRTextItem(id="h2", original_text="名称", bounding_box=[448, 300, 495, 360], font_size=14, font_color="#FFFFFF", text_align="left"),
        OCRTextItem(id="r1", original_text="A1", bounding_box=[530, 45, 553, 90], font_size=13, font_color="#1E40AF", text_align="center"),
        OCRTextItem(id="f1", original_text="底部结论文字", bounding_box=[872, 562, 905, 750], font_size=18, font_color="#FFFFFF", text_align="center"),
    ]


def _mock_spec() -> dict[str, Any]:
    return ReconstructPageSchema(
        canvas="#FAFAFC",
        blocks=[
            ReconstructBlockSchema(
                role="text", box=[57, 37, 86, 250], text="示例标题", font_size_px=36, color="#1E293B", bold=True, align="left"
            ),
            ReconstructBlockSchema(role="card", box=[122, 25, 400, 975], fill="#FFFFFF", stroke="#CBD5E1", radius=16),
            ReconstructBlockSchema(role="pill", box=[322, 50, 366, 225], fill="#E6EBFA", stroke="#B4BEDC", radius=20),
            ReconstructBlockSchema(role="text", box=[340, 50, 353, 100], text="胶囊甲", font_size_px=16, color="#1E40AF", align="center"),
            ReconstructBlockSchema(role="pill", box=[322, 250, 366, 425], fill="#E6EBFA", stroke="#B4BEDC", radius=20),
            ReconstructBlockSchema(role="text", box=[340, 250, 353, 300], text="胶囊乙", font_size_px=16, color="#1E40AF", align="center"),
            ReconstructBlockSchema(
                role="table",
                box=[444, 25, 767, 975],
                table=ReconstructTableSchema(
                    header_rows=1,
                    cols=["编号", "名称"],
                    rows=[["A1", "水色异常识别"], ["A2", "人员行为识别"], ["A3", "泄漏检测"]],
                    header_fill="#2563EB",
                    header_color="#FFFFFF",
                    body_color="#334155",
                ),
            ),
            ReconstructBlockSchema(role="bar", box=[844, 25, 933, 975], fill="#2563EB", radius=36),
            ReconstructBlockSchema(
                role="text",
                box=[872, 562, 905, 750],
                text="底部结论文字",
                font_size_px=28,
                color="#FFFFFF",
                bold=True,
                align="center",
                runs=[
                    ReconstructTextRunSchema(text="底部", color="#FFFFFF", bold=True),
                    ReconstructTextRunSchema(text="结论文字", color="#A5BBFC", bold=True),
                ],
            ),
        ],
    ).model_dump()


class _MockGemini:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def generate_structured(self, prompt: str, schema_cls: Type, **kwargs: Any) -> Any:
        self.calls.append(f"structured:{schema_cls.__name__}")
        assert schema_cls is ReconstructPageSchema
        return ReconstructPageSchema(**_mock_spec())


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_prompt_includes_ocr_inventory():
    prompt = build_reconstruct_prompt(_ocr_items(), title="示例标题")
    assert "示例标题" in prompt
    assert "胶囊甲" in prompt
    assert "0..1000" in prompt


def test_normalize_spec_drops_ungrounded_text():
    spec = _mock_spec()
    spec["blocks"].append(
        {
            "role": "text",
            "box": [900, 40, 940, 400],
            "text": "这句是模型编造的",
            "font_size_px": 20,
            "color": "#000000",
            "bold": False,
            "align": "left",
        }
    )
    out = normalize_spec(spec, _ocr_items())
    texts = [b.get("text") for b in out["blocks"] if b["role"] == "text"]
    assert "这句是模型编造的" not in texts


def test_text_free_canvas_masks_ink_and_coverage():
    img = _make_effect_image()
    items = _ocr_items()
    tf, mask = build_text_free_canvas(img, items)
    arr = np.asarray(tf)
    # header white ink is masked out
    # sample the white header ink inside the h1 OCR box ([448,45,495,95])
    y, x = int(470 / 1000 * arr.shape[0]), int(70 / 1000 * arr.shape[1])
    assert mask[y, x]
    spec = normalize_spec(_mock_spec(), items)
    assert ocr_text_coverage(spec, items) >= 0.9


def test_calibrate_measures_pixel_fills_and_text_color():
    img = _make_effect_image()
    items = _ocr_items()
    tf, mask = build_text_free_canvas(img, items)
    orig = Image.open(io.BytesIO(img)).convert("RGB")
    spec = calibrate_spec(normalize_spec(_mock_spec(), items), orig, items, text_free_img=tf, mask=mask)
    by_role: dict[str, list[dict[str, Any]]] = {}
    for b in spec["blocks"]:
        by_role.setdefault(b["role"], []).append(b)

    # table header measured to the real blue band (#2563EB = 37,99,235)
    hf = by_role["table"][0]["table"]["header_fill"].lstrip("#")
    assert int(hf[0:2], 16) < 90 and int(hf[4:6], 16) > 180
    # footer bar fill is blue and its box is measured to the real geometry
    bar = by_role["bar"][0]
    bf = bar["fill"].lstrip("#")
    assert int(bf[4:6], 16) > 180
    assert bar["box"][2] - bar["box"][0] >= 60  # bar band height ~80 units
    # title text ink snapped to the OCR font color
    title = next(t for t in by_role["text"] if "示例标题" in t["text"])
    assert title["color"].upper() == "#1E293B"
    # footer text adopts OCR white ink
    foot = next(t for t in by_role["text"] if "底部结论文字" in t["text"])
    assert foot["color"].upper() == "#FFFFFF"


def test_export_native_shapes_tables_textboxes(tmp_path: Path | None = None):
    out_dir = tmp_path or Path("/tmp/recon_test_out")
    out_dir.mkdir(parents=True, exist_ok=True)

    img = _make_effect_image()
    items = _ocr_items()
    tf, mask = build_text_free_canvas(img, items)
    orig = Image.open(io.BytesIO(img)).convert("RGB")
    spec = calibrate_spec(normalize_spec(_mock_spec(), items), orig, items, text_free_img=tf, mask=mask)
    bg = compose_background(tf, spec["blocks"], canvas_hex="#FAFAFC")
    buf = io.BytesIO()
    bg.save(buf, format="JPEG", quality=90)

    out = out_dir / "recon.pptx"
    export_reconstructed_pptx(
        [{"reconstruct_spec": spec, "background_image_bytes": buf.getvalue()}],
        out,
        options=DeckOptions(aspect_ratio="16:9", language="zh"),
    )
    prs = Presentation(str(out))
    slide = prs.slides[0]
    kinds = [sh.shape_type for sh in slide.shapes]

    assert kinds.count(MSO_SHAPE_TYPE.PICTURE) == 1  # clean visual background layer only
    assert kinds.count(MSO_SHAPE_TYPE.AUTO_SHAPE) >= 4  # card + pills + bar
    assert kinds.count(MSO_SHAPE_TYPE.TABLE) == 1
    assert kinds.count(MSO_SHAPE_TYPE.TEXT_BOX) >= 2

    table_shape = next(sh for sh in slide.shapes if sh.has_table)
    tbl = table_shape.table
    assert len(tbl.rows) == 4 and len(tbl.columns) == 2
    assert tbl.cell(0, 0).text == "编号"
    assert tbl.cell(1, 1).text == "水色异常识别"

    title_boxes = [sh for sh in slide.shapes if sh.has_text_frame and "示例标题" in sh.text_frame.text]
    assert title_boxes
    body_boxes = [sh for sh in slide.shapes if sh.has_text_frame and "底部" in sh.text_frame.text]
    assert body_boxes and len(body_boxes[0].text_frame.paragraphs[0].runs) == 2


def test_reconstruct_slide_from_image_pipeline():
    img = _make_effect_image()
    items = _ocr_items()
    gem = _MockGemini()
    saved: dict[str, Path] = {}

    def _save(tag: str, raw: bytes) -> Path:
        p = Path(f"/tmp/_recon_test_{tag}.jpg")
        p.write_bytes(raw)
        saved[tag] = p
        return p

    spec, bg_bytes = reconstruct_slide_from_image(
        gemini=gem, image_bytes=img, ocr_items=items, title="示例标题", save_asset_fn=_save
    )
    assert gem.calls == ["structured:ReconstructPageSchema"]
    assert spec["blocks"]
    assert bg_bytes[:2] == b"\xff\xd8"  # JPEG background layer
    assert "reconstruct_bg_jpeg" in saved
    for b in spec["blocks"]:
        if b["role"] == "table":
            assert b["table"]["rows"]


# ---------------------------------------------------------------------------
# Edge-case tests: truncated JSON salvage, monochrome vs multi-colour runs,
# top-up of missing OCR text, API + workflow integration
# ---------------------------------------------------------------------------


def test_salvage_truncated_json_keeps_complete_blocks():
    import json as _json

    from ppt_engine.reconstruct import _salvage_truncated_json

    full = {
        "canvas": "#F5F7FA",
        "blocks": [
            {"role": "text", "box": [1, 2, 3, 4], "text": "标题", "font_size_px": 30, "color": "#111111", "bold": True, "align": "left"},
            {"role": "card", "box": [10, 20, 30, 40], "fill": "#FFFFFF", "stroke": "#CBD5E1", "radius": 12},
        ],
    }
    txt = _json.dumps(full, ensure_ascii=False)
    # chop in the middle of the second block
    cut = txt[: int(len(txt) * 0.72)]
    salvaged = _salvage_truncated_json(cut)
    assert isinstance(salvaged, dict) and salvaged["blocks"]
    assert salvaged["blocks"][0]["text"] == "标题"


def test_retry_and_salvage_in_pipeline():
    """When the first structured response is truncated, the pipeline salvages / retries."""
    import json as _json

    from ppt_engine.reconstruct import reconstruct_slide_from_image

    img = _make_effect_image()
    items = _ocr_items()

    class _FlakyGemini:
        def __init__(self) -> None:
            self.n = 0

        def generate_structured(self, prompt, schema_cls, **kwargs):
            self.n += 1
            if self.n == 1:
                # truncated JSON raises the same way gemini_client does
                raise ValueError(_json.dumps(_mock_spec(), ensure_ascii=False)[:600])
            return ReconstructPageSchema(**_mock_spec())

    spec, bg = reconstruct_slide_from_image(gemini=_FlakyGemini(), image_bytes=img, ocr_items=items, title="T")
    assert spec["blocks"] and bg[:2] == b"\xff\xd8"


def test_top_up_recovers_missing_ocr_line():
    from ppt_engine.reconstruct import top_up_missing_ocr_text

    items = _ocr_items()
    spec = _mock_spec()
    # drop the footer text block (simulating a VLM omission)
    spec["blocks"] = [b for b in spec["blocks"] if b["role"] != "text" or b["text"] != "底部结论文字"]
    before = ocr_text_coverage(spec, items)
    assert before < 1.0
    topped = top_up_missing_ocr_text(spec, items)
    assert ocr_text_coverage(topped, items) >= 0.99
    recovered = [b for b in topped["blocks"] if b["role"] == "text" and b["text"] == "底部结论文字"]
    assert recovered and recovered[0]["box"] == [872, 562, 905, 750]


def test_multicolor_runs_detection_on_blue_dark_image():
    from ppt_engine.reconstruct import detect_multicolor_runs_from_pixels

    # line: blue half + dark half
    img = Image.new("RGB", (1200, 200), (250, 250, 252))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 60, 560, 140], fill=(30, 60, 180))  # blue
    d.rectangle([600, 60, 1100, 140], fill=(32, 32, 36))  # dark
    runs = detect_multicolor_runs_from_pixels(img, [0, 0, 1000, 1000], "蓝图先行，落地为王")
    assert len(runs) >= 2
    assert "".join(r["text"] for r in runs)  # non-empty
    # the first run should be blue-ish and last dark-ish
    first_c = runs[0]["color"].lstrip("#")
    assert int(first_c[4:6], 16) > 120


def test_workflow_reconstruct_mode_and_server_endpoint(tmp_path: Path | None = None):
    """End-to-end through the FastAPI app: reconstruct a generated slide then export reconstruct_pptx."""
    import time

    from fastapi.testclient import TestClient

    from ppt_engine.config import EngineSettings
    from ppt_engine.workflow import PPTWorkflowEngine
    from server import create_app
    from tests.test_workflow_and_export import FakeGeminiService, _render_dummy_slide

    work_dir = tmp_path or Path("/tmp/recon_api_test")
    work_dir.mkdir(parents=True, exist_ok=True)
    settings = EngineSettings(gemini_api_key="test-key-1234567890", data_dir=work_dir, stagger_seconds=0.0)
    fake = FakeGeminiService(settings)
    app = create_app(settings_override=settings, gemini_override=fake)
    client = TestClient(app)

    proj = client.post("/api/projects", json={"name": "重建测试"}).json()
    pid = proj["id"]
    page_id = proj["pages"][0]["id"]

    # give the page a generated image (dummy slide) + OCR items via the store
    store = __import__("ppt_engine.storage", fromlist=["ProjectStore"]).ProjectStore(work_dir)
    real_proj = store.load_project(pid)
    img_path = store.subdir(pid, "slides") / "dummy.png"
    img_path.write_bytes(_render_dummy_slide())
    real_proj.pages[0].generated_image_path = str(img_path)
    real_proj.pages[0].ocr_items = _ocr_items()
    store.save_project(real_proj)

    # Patch the engine's structured call so reconstruct uses our deterministic blueprint
    from ppt_engine import reconstruct as recon_mod

    class _ReconGemini(FakeGeminiService):
        def generate_structured(self, prompt, schema_cls, **kwargs):
            if schema_cls is recon_mod.ReconstructPageSchema:
                return ReconstructPageSchema(**_mock_spec())
            return super().generate_structured(prompt, schema_cls, **kwargs)

    app2 = create_app(settings_override=settings, gemini_override=_ReconGemini(settings))
    client2 = TestClient(app2)

    r = client2.post(f"/api/projects/{pid}/pages/{page_id}/reconstruct-layer", json={"extra_hint": ""})
    assert r.status_code == 200, r.text
    data = r.json()
    page = next(p for p in data["pages"] if p["id"] == page_id)
    assert page["reconstruct_spec"] and page["has_reconstruct"] is True

    # export reconstruct_pptx job
    job = client2.post(f"/api/projects/{pid}/export", json={"mode": "reconstruct_pptx"}).json()
    for _ in range(60):
        st = client2.get(f"/api/jobs/{job['id']}").json()
        if st["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st["status"] == "completed", st.get("error")
    dl = client2.get(st["result"]["download_url"])
    assert dl.status_code == 200 and dl.content[:2] == b"PK"


def test_photo_card_is_not_painted_white_in_background():
    """A card that hosts a photo must keep the photo pixels (regression: real photo-wall page)."""
    img = Image.new("RGB", (800, 600), (250, 250, 252))
    d = ImageDraw.Draw(img)
    # a photo region made of many distinct colours
    for i in range(40):
        d.rectangle([40 + i * 18, 120, 40 + i * 18 + 18, 300], fill=(i * 5 % 255, (i * 7) % 255, (i * 11) % 255))
    spec = {
        "canvas": "#FFFFFF",
        "blocks": [
            {"role": "card", "box": [90, 24, 540, 760], "fill": "#FFFFFF", "stroke": "#D6DCE5", "radius": 12},
            {"role": "photo", "box": [100, 40, 520, 740]},
        ],
    }
    tf = img.copy()
    bg = compose_background(tf, spec["blocks"], canvas_hex="#FFFFFF")
    px = bg.getpixel((400, 360))  # inside the photo
    assert px != (255, 255, 255), "photo pixels were overwritten by the card fill"


def test_container_overlap_with_photo_is_detected():
    from ppt_engine.reconstruct import compose_background as _cb

    img = Image.new("RGB", (400, 300), (10, 20, 30))
    # card fully covers the photo -> must not paint over; card without photo -> painted
    spec = {
        "canvas": "#FFFFFF",
        "blocks": [
            {"role": "card", "box": [100, 100, 900, 900], "fill": "#FF0000", "stroke": "#000000"},
            {"role": "photo", "box": [200, 200, 800, 800]},
        ],
    }
    bg = _cb(img, spec["blocks"], canvas_hex="#FFFFFF")
    assert bg.getpixel((200, 150)) == (10, 20, 30)  # photo intact
