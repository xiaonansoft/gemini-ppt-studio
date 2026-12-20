"""Unit and API tests for Storyline Diagnostics & Cross-Slide Consistency Copilot."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from ppt_engine.config import EngineSettings
from ppt_engine.deck_consistency import (
    audit_deck_storyline,
    batch_replace_in_project,
    scan_deck_consistency,
)
from ppt_engine.schemas import OCRTextItem, Project, SlideCard
from ppt_engine.storage import ProjectStore
from server import create_app


def test_storyline_audit_detects_weak_titles_and_layout_collisions() -> None:
    pages = [
        SlideCard(page_role="封面页", title="硫酸厂智能巡检解决方案", content="副标题"),
        SlideCard(page_role="正文页", title="项目背景", content="- 背景一\n- 背景二\n- 背景三\n- 背景四\n- 背景五"),
        SlideCard(page_role="正文页", title="存在问题...", content="- 痛点一\n- 痛点二\n- 痛点三\n- 痛点四\n- 痛点五"),
        SlideCard(page_role="正文页", title="解决方案。", content="- 举措一\n- 举措二\n- 举措三\n- 举措四\n- 举措五"),
        SlideCard(page_role="结束页", title="谢谢观看", content="敬请指正"),
    ]
    res = audit_deck_storyline(pages)
    kinds = {iss["kind"] for iss in res["issues"]}
    assert "weak_title" in kinds
    assert "title_punctuation" in kinds
    assert "layout_collision" in kinds
    assert res["health_score"] < 100


def test_consistency_scanner_catches_metric_conflicts_and_synonym_drift() -> None:
    pages = [
        SlideCard(
            page_role="封面页",
            title="智能巡检立项汇报",
            content="项目总投资 680 万元，纳管定点摄像头 14 路",
        ),
        SlideCard(
            page_role="正文页",
            title="移动装备协同：机器狗与无人机联动",
            content="- 地面部署机器狗开展夜间精细巡检\n- 巡检覆盖率从 62% 提升至 98%",
        ),
        SlideCard(
            page_role="正文页",
            title="预算测算：总投资 520 万元即可完成一期建设",
            content="- 利旧定点摄像机 24 路\n- 配备轮式巡检机器人 2 台",
            speaker_notes="注意向领导解释总投资 520 万元已扣除利旧部分。",
        ),
    ]
    res = scan_deck_consistency(pages)
    concepts = {mc["concept"] for mc in res["metric_conflicts"]}
    assert "总投资" in concepts
    assert "视频/摄像路数" in concepts
    # "从 62% 提升至 98%" on a single before/after line must NOT trigger a false conflict
    assert "巡检覆盖率" not in concepts

    groups = {tv["group"] for tv in res["term_variants"]}
    assert "移动巡检装备称谓" in groups
    assert "视频采集设备称谓" in groups


def test_overlap_safe_batch_replace_and_api_roundtrip(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    client = TestClient(create_app(settings_override=settings))

    proj = Project(
        name="口径联动测试",
        pages=[
            SlideCard(
                page_role="封面页",
                title="总投资 680 万元巡检改造",
                content="配备巡检机器人与智能巡检机器人",
                speaker_notes="口播强调总投资 680 万元",
                template_spec={
                    "layout_id": "cover_hero",
                    "theme_id": "default",
                    "header": {"kicker": "", "title": "总投资 680 万元巡检改造", "subtitle": ""},
                    "slots": {
                        "cards": [],
                        "bullets": [],
                        "table": {"headers": [], "rows": []},
                        "steps": [],
                        "illustration": {"enabled": False, "prompt": "", "placement": "right"},
                        "meta_line": "预算 680 万元",
                        "section_num": "01",
                        "callout": "",
                    },
                    "footer_note": "",
                    "speaker_notes": "模板备注 680 万元",
                },
                ocr_items=[
                    OCRTextItem(
                        original_text="总投资 680 万元",
                        new_text="总投资 680 万元",
                        bounding_box=[100, 100, 180, 500],
                    )
                ],
            ),
            SlideCard(
                page_role="正文页",
                title="预算表：总投资 520 万元",
                content="- 设备采购与巡检机器人部署",
            ),
        ],
    )
    store.save_project(proj)

    # 1. GET consistency-audit detects the 680 vs 520 conflict
    r_audit = client.get(f"/api/projects/{proj.id}/consistency-audit")
    assert r_audit.status_code == 200
    assert r_audit.json()["consistency"]["conflict_count"] >= 1

    # 2. POST batch-replace unifies 680 万元 -> 520 万元 across title, notes, template_spec, and ocr_items
    r_rep = client.post(
        f"/api/projects/{proj.id}/batch-replace",
        json={"find_text": "680 万元", "replace_text": "520 万元", "include_notes": True},
    )
    assert r_rep.status_code == 200
    body = r_rep.json()
    assert body["total_replacements"] >= 4
    assert body["audit"]["consistency"]["metric_conflicts"] == []
    p0 = body["project"]["pages"][0]
    assert "520 万元" in p0["title"]
    assert "520 万元" in p0["speaker_notes"]
    assert "520 万元" in p0["template_spec"]["slots"]["meta_line"]
    assert p0["ocr_items"][0]["new_text"] == "总投资 520 万元"

    # 3. Overlap guard: replacing "巡检机器人" -> "智能巡检机器人" must NOT turn existing "智能巡检机器人" into "智能智能巡检机器人"
    loaded = store.load_project(proj.id)
    assert loaded is not None
    batch_replace_in_project(loaded, "巡检机器人", "智能巡检机器人")
    assert "智能智能巡检机器人" not in loaded.pages[0].content
    assert loaded.pages[0].content == "配备智能巡检机器人与智能巡检机器人"
