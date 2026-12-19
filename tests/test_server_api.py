"""FastAPI REST endpoint verification tests."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from ppt_engine.config import EngineSettings
from server import create_app
from tests.test_workflow_and_export import FakeGeminiService, _render_dummy_slide


def test_server_end_to_end_api(tmp_path: Path):
    settings = EngineSettings(gemini_api_key="test-key-1234567890", data_dir=tmp_path, stagger_seconds=0.0)
    fake = FakeGeminiService(settings)
    app = create_app(settings_override=settings, gemini_override=fake)
    client = TestClient(app)

    # Health & Meta
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True

    meta = client.get("/api/meta").json()
    assert len(meta["preset_styles"]) >= 10
    assert len(meta["curated_palettes"]) >= 10
    assert meta["settings"]["has_api_key"] is True
    assert "test-k..." in meta["settings"]["api_key_masked"]

    # Create from outline
    proj = client.post(
        "/api/projects/from-outline",
        json={"theme": "AI 智能体架构演进", "page_count": 6, "requirements": "偏技术架构"},
    ).json()
    pid = proj["id"]
    assert len(proj["pages"]) == 6

    # Upload style reference
    r_style = client.post(
        f"/api/projects/{pid}/style-reference",
        files={"file": ("ref.png", _render_dummy_slide(), "image/png")},
    )
    assert r_style.status_code == 200
    assert r_style.json()["style_gene"]["regions"]

    # Trigger async slide generation job and poll
    job = client.post(f"/api/projects/{pid}/generate", json={"page_ids": [proj["pages"][0]["id"]]}).json()
    for _ in range(40):
        st = client.get(f"/api/jobs/{job['id']}").json()
        if st["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st["status"] == "completed"

    # Trigger editable PPTX export job and download
    exp_job = client.post(
        f"/api/projects/{pid}/export",
        json={"mode": "editable_pptx", "page_ids": [proj["pages"][0]["id"]]},
    ).json()
    for _ in range(40):
        est = client.get(f"/api/jobs/{exp_job['id']}").json()
        if est["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert est["status"] == "completed"
    dl_url = est["result"]["download_url"]
    dl = client.get(dl_url)
    assert dl.status_code == 200
    assert dl.content[:2] == b"PK"  # valid ZIP/PPTX header

    # Export history should list the generated file
    hist = client.get(f"/api/projects/{pid}/exports").json()
    assert len(hist["items"]) >= 1
    assert hist["items"][0]["download_url"] == dl_url


def test_usability_upgrades_auto_route_anchor_lock_brand_kit_and_crud(tmp_path: Path):
    """Verify P0-P2 upgrades: auto smart routing, anchor lock injection, Brand Kit logo/font, asset delete, AI rewrite, comments, delivery pack."""
    import io
    import zipfile
    from PIL import Image
    from pptx import Presentation

    settings = EngineSettings(gemini_api_key="test-key-1234567890", data_dir=tmp_path, stagger_seconds=0.0)
    fake = FakeGeminiService(settings)

    # Track labeled_images passed into generate_image to prove anchor_locked injects anchor reference
    seen_labels: list[str] = []
    orig_gen = fake.generate_image

    def _spy_gen(prompt: str, **kwargs):
        for lbl, _ in kwargs.get("labeled_images") or []:
            seen_labels.append(lbl)
        return orig_gen(prompt, **kwargs)

    fake.generate_image = _spy_gen  # type: ignore[method-assign]

    app = create_app(settings_override=settings, gemini_override=fake)
    client = TestClient(app)

    # 1. Create blank project + dense table slide (render_mode='auto' should auto-route to vector_svg!)
    proj = client.post("/api/projects", json={"name": "易用性全链路验收"}).json()
    pid = proj["id"]
    p0_id = proj["pages"][0]["id"]

    proj = client.post(
        f"/api/projects/{pid}/pages",
        json={
            "page_role": "正文页",
            "title": "核心对比指标表",
            "content": "| 指标 | 现状 | 目标 |\n| --- | --- | --- |\n| 耗时 | 45m | 15m |\n| 准确率 | 82% | 96% |",
            "render_mode": "auto",
        },
    ).json()
    table_page_id = proj["pages"][-1]["id"]

    # 2. Brand Kit with logo upload + apply
    kit = client.post(
        "/api/brand-kits",
        json={"name": "企业规范", "main_color": "#1E3A8A", "font_family": "PingFang SC", "logo_position": "top-right"},
    ).json()
    logo_buf = io.BytesIO()
    Image.new("RGBA", (120, 40), (30, 58, 138, 255)).save(logo_buf, format="PNG")
    r_logo = client.post(
        f"/api/brand-kits/{kit['id']}/logo",
        files={"file": ("logo.png", logo_buf.getvalue(), "image/png")},
    )
    assert r_logo.status_code == 200
    applied = client.post(f"/api/projects/{pid}/apply-brand-kit/{kit['id']}").json()
    assert applied["brand_kit_id"] == kit["id"]

    # 3. Generate cover anchor first, lock anchor, then generate remaining slides
    j1 = client.post(f"/api/projects/{pid}/generate", json={"page_ids": [p0_id]}).json()
    for _ in range(40):
        st = client.get(f"/api/jobs/{j1['id']}").json()
        if st["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st["status"] == "completed"

    locked = client.post(f"/api/projects/{pid}/anchor-lock", json={"anchor_page_ids": [p0_id], "locked": True}).json()
    assert locked["anchor_locked"] is True

    j2 = client.post(f"/api/projects/{pid}/generate", json={"regenerate_existing": False}).json()
    for _ in range(40):
        st2 = client.get(f"/api/jobs/{j2['id']}").json()
        if st2["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st2["status"] == "completed"

    # Verify auto-routing chose vector_svg for the table slide & anchor image was injected on raster slide
    after = client.get(f"/api/projects/{pid}").json()
    table_slide = next(p for p in after["pages"] if p["id"] == table_page_id)
    assert table_slide["resolved_render_mode"] == "vector_svg"
    assert table_slide["svg_url"] is not None
    assert any("已锁定视觉锚点样张" in lbl for lbl in seen_labels)

    # 4. Upload & delete page asset + dirty badge check
    up = client.post(
        f"/api/projects/{pid}/pages/{p0_id}/assets",
        files={"file": ("chart.png", _render_dummy_slide(), "image/png")},
    ).json()
    p0_up = next(p for p in up["pages"] if p["id"] == p0_id)
    assert len(p0_up["asset_paths"]) == 1
    assert p0_up["content_dirty"] is True

    del_res = client.delete(f"/api/projects/{pid}/pages/{p0_id}/assets/0").json()
    p0_del = next(p for p in del_res["pages"] if p["id"] == p0_id)
    assert len(p0_del["asset_paths"]) == 0

    # 5. Comment-to-Edit CRUD + speaker notes patch + AI rewrite
    c_proj = client.post(
        f"/api/projects/{pid}/pages/{p0_id}/comments",
        json={"author": "总工", "text": "把标题数字加大"},
    ).json()
    cid = next(p for p in c_proj["pages"] if p["id"] == p0_id)["comments"][0]["id"]
    c_done = client.patch(
        f"/api/projects/{pid}/pages/{p0_id}/comments/{cid}", json={"resolved": True}
    ).json()
    assert next(p for p in c_done["pages"] if p["id"] == p0_id)["comments"][0]["resolved"] is True

    patched = client.patch(
        f"/api/projects/{pid}/pages/{p0_id}", json={"speaker_notes": "开场白：展示核心成效"}
    ).json()
    assert next(p for p in patched["pages"] if p["id"] == p0_id)["speaker_notes"] == "开场白：展示核心成效"

    rw = client.post(
        f"/api/projects/{pid}/pages/{p0_id}/ai-rewrite",
        json={"action": "add_notes"},
    )
    assert rw.status_code == 200

    # 6. Export delivery_pack (.zip containing PPTX + PDF + teleprompter) & verify Brand Kit logo stamped in PPTX
    pack_job = client.post(f"/api/projects/{pid}/export", json={"mode": "delivery_pack"}).json()
    for _ in range(60):
        pst = client.get(f"/api/jobs/{pack_job['id']}").json()
        if pst["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert pst["status"] == "completed"
    pack_dl = client.get(pst["result"]["download_url"])
    assert pack_dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(pack_dl.content), "r") as zf:
        names = zf.namelist()
        assert any(n.endswith(".pptx") for n in names)
        assert any(n.endswith(".pdf") for n in names)
        assert any(n.endswith(".md") for n in names)
        pptx_name = next(n for n in names if n.endswith(".pptx"))
        prs = Presentation(io.BytesIO(zf.read(pptx_name)))
        assert len(prs.slides) >= 2
        # Brand kit logo picture shape should be present on slide 0
        pic_shapes = [sh for sh in prs.slides[0].shapes if sh.shape_type == 13]  # PICTURE
        assert len(pic_shapes) >= 1

    # 7. Security & API 404 regression (BUG-04): unknown /api/* & traversal must never fall through to SPA HTML
    r_bad_api = client.get("/api/nonexistent/route")
    assert r_bad_api.status_code == 404
    r_trav = client.get(f"/api/exports/{pid}/../../.env")
    assert r_trav.status_code == 404
    r_trav_enc = client.get(f"/api/exports/{pid}/..%2F..%2Fenv")
    assert r_trav_enc.status_code == 404

    # 8. Non-Destructive Trial Draft Sandbox: test style/aspect/brand before saving → keep or discard
    before_opts = client.get(f"/api/projects/{pid}").json()["options"]
    before_img = next(p for p in client.get(f"/api/projects/{pid}").json()["pages"] if p["id"] == p0_id)["generated_image_path"]
    trial_opts = dict(before_opts)
    trial_opts.update({"preset_style": "科技未来", "aspect_ratio": "4:3", "image_size": "1K"})
    r_trial = client.post(
        f"/api/projects/{pid}/trial-drafts",
        json={"page_ids": [p0_id], "options": trial_opts},
    )
    assert r_trial.status_code == 200
    draft = r_trial.json()["draft"]
    assert draft["id"]
    assert p0_id in draft["images"]
    assert Path(draft["images"][p0_id]).exists()
    # Project must remain UNCHANGED before confirming apply!
    mid_proj = client.get(f"/api/projects/{pid}").json()
    assert mid_proj["options"]["preset_style"] == before_opts["preset_style"]
    mid_p0 = next(p for p in mid_proj["pages"] if p["id"] == p0_id)
    assert mid_p0["generated_image_path"] == before_img

    # Now confirm apply → saved to project & reversible
    r_apply = client.post(
        f"/api/projects/{pid}/trial-drafts/{draft['id']}/apply",
        json={"trial_id": draft["id"]},
    )
    assert r_apply.status_code == 200
    after_apply = r_apply.json()
    assert after_apply["options"]["preset_style"] == "科技未来"
    assert after_apply["options"]["aspect_ratio"] == "4:3"
    assert after_apply["previous_saved_snapshot"] is not None
    # Undo saved options
    r_rev = client.post(f"/api/projects/{pid}/revert-options")
    assert r_rev.status_code == 200
    assert r_rev.json()["options"]["preset_style"] == before_opts["preset_style"]
