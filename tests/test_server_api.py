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
