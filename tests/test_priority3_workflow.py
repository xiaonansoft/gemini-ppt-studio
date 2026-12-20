"""Unit and API tests for Priority 3 Workflow:
1. Corporate `.pptx` Blank Master Inheritance in BrandKit & Template Export
2. Multi-Source Context Basket (`.docx` + `.csv` + `.png` screenshots) & 3-Question Solution Briefing
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from ppt_engine.config import EngineSettings
from ppt_engine.schemas import OutlineResponseSchema, OutlineSlideSchema, Project, SlideCard
from ppt_engine.storage import ProjectStore
from ppt_engine.template_engine import infer_template_spec_from_slide
from ppt_engine.workflow import PPTWorkflowEngine
from server import create_app


def _make_sample_png_bytes(color: tuple[int, int, int] = (15, 118, 110)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (160, 90), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_docx_bytes(heading: str, body: str) -> bytes:
    doc = Document()
    doc.add_heading(heading, level=1)
    doc.add_paragraph(body)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_corporate_master_pptx_bytes() -> bytes:
    prs = Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(7.5)
    # Stamp corporate master identity & footer text directly on the Slide Master
    prs.slide_masters[0].name = "CORPORATE_MASTER_2026"
    for ph in prs.slide_masters[0].placeholders:
        if ph.has_text_frame:
            ph.text_frame.text = "CORPORATE_MASTER_HEADER"
            break
    # Add 2 sample slides that MUST be stripped during export
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "不应残留的母版示例封面"
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "不应残留的母版示例正文"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def test_brand_kit_corporate_master_pptx_upload_and_inheritance(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    # 1. Create BrandKit
    r_kit = client.post(
        "/api/brand-kits",
        json={"name": "集团投标标准母版", "logo_position": "none", "font_family": "微软雅黑"},
    )
    assert r_kit.status_code == 200
    kit_id = r_kit.json()["id"]

    # 2. Reject invalid non-PPTX file
    r_bad = client.post(
        f"/api/brand-kits/{kit_id}/master-pptx",
        files={"file": ("broken.pptx", b"not-a-valid-zip-pptx", "application/octet-stream")},
    )
    assert r_bad.status_code == 400

    # 3. Upload valid corporate master .pptx
    master_raw = _make_corporate_master_pptx_bytes()
    r_up = client.post(
        f"/api/brand-kits/{kit_id}/master-pptx",
        files={
            "file": (
                "group_standard_2026.pptx",
                master_raw,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert r_up.status_code == 200
    up_body = r_up.json()
    assert up_body["has_master_pptx"] is True
    assert up_body["master_pptx_name"] == "group_standard_2026.pptx"

    # 4. Bind BrandKit to project and export template_pptx
    proj = Project(
        name="母版继承验收",
        brand_kit_id=kit_id,
        pages=[
            SlideCard(page_role="封面页", title="智能工厂升级方案", content="技术投标版"),
            SlideCard(
                page_role="正文页",
                title="核心指标提升显著",
                content="- 巡检效率提升：42%\n- 漏检率降低：93%",
            ),
        ],
    )
    store.save_project(proj)

    engine = PPTWorkflowEngine(settings, store=store)
    out_pptx = engine.export_project(proj.id, mode="template_pptx")
    assert out_pptx.exists()

    exported = Presentation(str(out_pptx))
    assert len(exported.slides) == 2
    assert abs(exported.slide_width.inches - 10.0) < 0.05
    assert exported.slide_masters[0].name == "CORPORATE_MASTER_2026"
    master_texts = [
        sh.text_frame.text for sh in exported.slide_masters[0].shapes if sh.has_text_frame
    ]
    assert "CORPORATE_MASTER_HEADER" in master_texts

    all_slide_texts = "\n".join(
        sh.text_frame.text
        for sl in exported.slides
        for sh in sl.shapes
        if sh.has_text_frame
    )
    assert "不应残留的母版示例" not in all_slide_texts
    assert "核心指标提升显著" in all_slide_texts
    # Body slide preserves Slide Master background instead of painting an opaque solid override
    assert exported.slides[1].follow_master_background is True

    # 5. Remove master .pptx cleanly
    r_del = client.delete(f"/api/brand-kits/{kit_id}/master-pptx")
    assert r_del.status_code == 200
    assert r_del.json()["has_master_pptx"] is False


def test_multi_source_context_basket_and_solution_brief_pipeline(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    docx_bytes = _make_sample_docx_bytes(
        "硫酸车间智能巡检改造需求书",
        "一期项目总投资 520 万元，计划纳管定点摄像机 24 路，建设周期 4 个月。",
    )
    csv_bytes = "指标,目标值\n识别准确率,98.5%\n隐患响应耗时,60秒\n".encode("utf-8")
    shot1 = _make_sample_png_bytes((14, 165, 233))
    shot2 = _make_sample_png_bytes((37, 99, 235))

    upload_files = [
        ("files", ("需求纪要.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
        ("files", ("考核指标.csv", csv_bytes, "text/csv")),
        ("files", ("监控大屏1.png", shot1, "image/png")),
        ("files", ("告警工单2.png", shot2, "image/png")),
    ]

    # Step 1: Instant 0-Token 3-question solution briefing analysis
    r_brief = client.post(
        "/api/projects/solution-brief",
        data={"theme": "", "requirements": "立项汇报"},
        files=upload_files,
    )
    assert r_brief.status_code == 200
    brief = r_brief.json()
    assert brief["inferred_theme"] == "硫酸车间智能巡检改造需求书"
    assert len(brief["doc_summaries"]) == 2
    assert brief["image_count"] == 2
    assert any("520" in n for n in brief["extracted_numbers"])
    assert len(brief["questions"]) == 3

    # Step 2: Create project from briefed answers + multi-source files (mocking LLM structured outline)
    fake_outline = OutlineResponseSchema(
        slides=[
            OutlineSlideSchema(page_role="封面页", title="硫酸车间智能巡检改造方案", content="总投资 520 万元"),
            OutlineSlideSchema(
                page_role="正文页",
                title="总体架构：三层协同巡检体系",
                content="- 应用决策层：告警闭环 + 运维工单\n- 智能分析层：表计识别 + 跑冒滴漏\n- 边缘感知层：24 路摄像机 + 轮式巡检机器人",
            ),
            OutlineSlideSchema(
                page_role="正文页",
                title="监控平台与工单大屏界面展示",
                content="- 实时汇聚 24 路高清视频\n- 60 秒内自动派发复核工单",
            ),
            OutlineSlideSchema(page_role="结束页", title="请批事项与下一步计划", content="敬请审议"),
        ]
    )

    captured_prompts: list[str] = []

    def _fake_gen_structured(prompt: str, schema_cls, **kwargs):
        captured_prompts.append(prompt)
        return fake_outline

    with patch("ppt_engine.gemini_client.GeminiService.generate_structured", side_effect=_fake_gen_structured):
        r_create = client.post(
            "/api/projects/from-brief",
            data={
                "theme": "",
                "page_count": "4",
                "requirements": "面向厂长立项汇报",
                "answers_json": json.dumps(
                    {
                        "stance": "甲方内部立项请示",
                        "structure_focus": "平台与产品实证导向（分层架构 + 真实系统界面样机展示）",
                        "locked_anchors": "总投资 520 万元、定点摄像机 24 路",
                    },
                    ensure_ascii=False,
                ),
                "options_json": json.dumps({"preset_style": "政企汇报", "prompt_skill_id": "industrial-25d-blueprint"}, ensure_ascii=False),
            },
            files=upload_files,
        )

    assert r_create.status_code == 200, r_create.text
    created = r_create.json()
    assert len(created["pages"]) == 4
    assert captured_prompts
    assert "总投资 520 万元" in captured_prompts[0]
    assert "考核指标.csv" in captured_prompts[0]

    # Verify the 2 uploaded PNG screenshots were automatically mounted onto the showcase slide!
    loaded_proj = store.load_project(created["id"])
    assert loaded_proj is not None
    showcase_page = loaded_proj.pages[2]
    assert len(showcase_page.asset_paths) == 2
    inferred_spec = infer_template_spec_from_slide(showcase_page, page_index=2)
    assert inferred_spec.layout_id == "screenshot_showcase"
    assert len(inferred_spec.slots.screenshots) == 2


def test_solution_brief_validation_and_master_xxe_guard(tmp_path: Path) -> None:
    import zipfile

    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    # 1. Corrupt PDF in Context Basket returns clean 400 (not 500)
    r_bad_pdf = client.post(
        "/api/projects/solution-brief",
        data={"theme": "测试"},
        files=[("files", ("corrupt.pdf", b"not-a-valid-pdf", "application/pdf"))],
    )
    assert r_bad_pdf.status_code == 400
    assert "无法解析 PDF" in r_bad_pdf.json()["detail"]

    # 2. Out-of-range page_count or malformed JSON on /api/projects/from-brief returns 400
    r_bad_count = client.post(
        "/api/projects/from-brief",
        data={"theme": "测试", "page_count": "0"},
    )
    assert r_bad_count.status_code == 400

    r_bad_json = client.post(
        "/api/projects/from-brief",
        data={"theme": "测试", "page_count": "6", "answers_json": "{broken"},
    )
    assert r_bad_json.status_code == 400

    # 3. Corporate master PPTX with <!DOCTYPE / <!ENTITY inside theme1.xml does not expand XXE
    base_pptx = _make_corporate_master_pptx_bytes()
    tampered = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base_pptx), "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "ppt/theme/theme1.xml":
                data = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "PWNED">]><root>&xxe;</root>'
            zout.writestr(item, data)
    _, hints = store.save_brand_kit_master_pptx("bk_xxetest1", "xxe.pptx", tampered.getvalue())
    assert hints == {}

