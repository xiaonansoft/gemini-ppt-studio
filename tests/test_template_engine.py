"""Unit and API tests for Hybrid Template Engine v1 (T1.4–T1.6)."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from ppt_engine.config import EngineSettings
from ppt_engine.schemas import ColorPalette, DeckOptions, Project, SlideCard
from ppt_engine.storage import ProjectStore
from ppt_engine.template_engine import (
    LAYOUT_CATALOG,
    MIN_BODY_PT,
    TemplateArchLayer,
    TemplateCardItem,
    TemplateHeader,
    TemplateIllustrationSlot,
    TemplateScreenshotItem,
    TemplateSlideSpec,
    TemplateSlots,
    TemplateStepItem,
    TemplateTableData,
    audit_template_spec,
    auto_fix_slide_overflow,
    export_template_deck_pptx,
    infer_template_spec_from_slide,
    render_template_slide_to_pptx,
)
from ppt_engine.workflow import PPTWorkflowEngine, is_slide_exportable
from server import create_app


def _sample_specs() -> list[TemplateSlideSpec]:
    return [
        TemplateSlideSpec(
            layout_id="cover_hero",
            header=TemplateHeader(title="智能化巡检项目汇报", subtitle="空地协同与闭环处置"),
            slots=TemplateSlots(meta_line="汇报部门：智能制造部 ｜ 2026 Q4"),
            speaker_notes="开场白备注",
        ),
        TemplateSlideSpec(
            layout_id="toc_grid",
            header=TemplateHeader(kicker="CONTENTS", title="目录"),
            slots=TemplateSlots(
                steps=[
                    TemplateStepItem(step="01", title="现状与痛点"),
                    TemplateStepItem(step="02", title="总体架构"),
                    TemplateStepItem(step="03", title="实施路线"),
                    TemplateStepItem(step="04", title="成效展望"),
                ]
            ),
        ),
        TemplateSlideSpec(
            layout_id="section_divider",
            header=TemplateHeader(title="总体架构设计", subtitle="五层协同打通感知与决策"),
            slots=TemplateSlots(section_num="02"),
        ),
        TemplateSlideSpec(
            layout_id="kpi_cards_3",
            header=TemplateHeader(kicker="成效", title="隐患发现时效提升 4.2 倍"),
            slots=TemplateSlots(
                cards=[
                    TemplateCardItem(metric="96.4%", label="识别准确率", detail="覆盖 6 类典型异常"),
                    TemplateCardItem(metric="< 60s", label="发现到派单", detail="三级联动闭环"),
                    TemplateCardItem(metric="-38%", label="人工工时", detail="减少高危夜间巡检"),
                ],
                callout="数据口径：2026 Q3 试点运行统计",
            ),
        ),
        TemplateSlideSpec(
            layout_id="comparison_table",
            header=TemplateHeader(kicker="对比", title="改造前后核心指标对比"),
            slots=TemplateSlots(
                table=TemplateTableData(
                    headers=["维度", "改造前", "改造后"],
                    rows=[["频次", "每日 2 次", "7x24 小时"], ["误报率", "18%", "3.6%"]],
                ),
                callout="综合运维成本下降显著",
            ),
        ),
        TemplateSlideSpec(
            layout_id="process_timeline",
            header=TemplateHeader(kicker="路线图", title="三阶段推进路径"),
            slots=TemplateSlots(
                steps=[
                    TemplateStepItem(step="01", title="试点验证", detail="跑通核心点位"),
                    TemplateStepItem(step="02", title="平台集成", detail="打通工单系统"),
                    TemplateStepItem(step="03", title="全面推广", detail="复制至全厂区"),
                ]
            ),
        ),
        TemplateSlideSpec(
            layout_id="architecture_stack",
            header=TemplateHeader(kicker="ARCHITECTURE", title="总体架构：四层协同打通感知与决策"),
            slots=TemplateSlots(
                layers=[
                    TemplateArchLayer(badge="L4", name="应用决策层", modules=["工单编排", "风险看板", "指挥调度"]),
                    TemplateArchLayer(badge="L3", name="算法智能层", modules=["表计读数", "泄漏检测", "红外诊断"]),
                    TemplateArchLayer(badge="L2", name="数字底座层", modules=["三维孪生", "视频融合", "时序数仓"]),
                    TemplateArchLayer(badge="L1", name="立体感知层", modules=["无人机", "轮式机器人", "定点相机"]),
                ],
                side_pillars=["安全合规体系", "标准运维保障"],
                callout="自下而上数据贯通，分钟级闭环",
            ),
        ),
        TemplateSlideSpec(
            layout_id="smart_diagram",
            header=TemplateHeader(kicker="闭环模型", title="感知研判与处置自进化闭环飞轮"),
            slots=TemplateSlots(
                bullets=["秒级感知：全域终端采集", "智能研判：多模态过滤误报", "自动派单：一分钟直达班组", "数据复盘：持续迭代模型"],
                callout="四步数据飞轮驱动隐患处置提速 80%",
            ),
        ),
        TemplateSlideSpec(
            layout_id="screenshot_showcase",
            header=TemplateHeader(kicker="SYSTEM SHOWCASE", title="监控指挥大屏界面展示"),
            slots=TemplateSlots(
                screenshots=[],
                bullets=["实时汇聚 14 路视频与告警热力点位", "一键派发复核任务并追踪闭环工单"],
            ),
        ),
        TemplateSlideSpec(
            layout_id="split_media_text",
            header=TemplateHeader(kicker="方案", title="透明插画缺失时优雅折叠为全宽卡片"),
            slots=TemplateSlots(
                bullets=["第一条要点说明", "第二条要点说明", "第三条要点说明"],
                illustration=TemplateIllustrationSlot(enabled=True, asset_path="/nonexistent/missing.png"),
            ),
        ),
        TemplateSlideSpec(
            layout_id="closing_cta",
            header=TemplateHeader(title="下一步推进建议"),
            slots=TemplateSlots(bullets=["批准一期试点预算", "组建跨部门联合小组", "锁定 Q1 里程碑验收"]),
            footer_note="感谢聆听 · 敬请指正",
        ),
    ]


def test_all_8_layouts_render_light_dark_and_ratios(tmp_path: Path):
    specs = _sample_specs()
    assert len(specs) == len(LAYOUT_CATALOG) == 11

    for theme_name, palette in [
        ("light", ColorPalette(main="#1E3A8A", secondary="#FFFFFF", accent="#0EA5E9")),
        ("dark", ColorPalette(main="#38BDF8", secondary="#0B1120", accent="#818CF8")),
    ]:
        for ratio in ("16:9", "4:3"):
            opts = DeckOptions(aspect_ratio=ratio, color_palette=palette)  # type: ignore[arg-type]
            slides = [
                SlideCard(title=s.header.title, content="", template_spec=s.model_dump())
                for s in specs
            ]
            out_path = tmp_path / f"tpl_{theme_name}_{ratio.replace(':', 'x')}.pptx"
            saved = export_template_deck_pptx(slides, out_path, options=opts, title="Template Test")
            assert saved.exists() and saved.stat().st_size > 0

            prs = Presentation(str(saved))
            assert len(prs.slides) == 11
            # Cover has speaker notes injected
            assert "开场白备注" in prs.slides[0].notes_slide.notes_text_frame.text
            # Comparison table is a real native PPTX table
            has_table = any(sh.has_table for sh in prs.slides[4].shapes)
            assert has_table is True
            # No accidental full-page raster pictures on any layout
            for sl in prs.slides:
                assert all(sh.shape_type != MSO_SHAPE_TYPE.PICTURE for sh in sl.shapes)


def test_overflow_auto_shrink_respects_min_body_pt_and_audit():
    long_detail = "这是一段非常非常长的业务说明文字用于测试自动缩字号机制是否会把字号收敛到合理下限。" * 6
    spec = TemplateSlideSpec(
        layout_id="kpi_cards_3",
        header=TemplateHeader(title="一个" + "超" * 40 + "长标题"),
        slots=TemplateSlots(
            cards=[TemplateCardItem(metric="99%", label="测试", detail=long_detail)]
        ),
    )
    warnings = audit_template_spec(spec)
    assert warnings

    prs = Presentation()
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    render_template_slide_to_pptx(sl, spec, font_face="Arial")
    for sh in sl.shapes:
        if sh.has_text_frame:
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if r.font.size is not None:
                        assert r.font.size.pt >= MIN_BODY_PT


def test_infer_template_spec_and_illustration_embed(tmp_path: Path):
    img_path = tmp_path / "illus.png"
    buf = io.BytesIO()
    Image.new("RGBA", (120, 90), (14, 165, 233, 255)).save(buf, format="PNG")
    img_path.write_bytes(buf.getvalue())

    cover = infer_template_spec_from_slide(SlideCard(page_role="封面页", title="标题", content="副标题\n团队"), page_index=0)
    assert cover.layout_id == "cover_hero"

    tbl = infer_template_spec_from_slide(
        SlideCard(title="对比", content="| A | B |\n| --- | --- |\n| 1 | 2 |\n结论要点"),
        page_index=1,
    )
    assert tbl.layout_id == "comparison_table"
    assert tbl.slots.table.headers == ["A", "B"]

    tl = infer_template_spec_from_slide(
        SlideCard(title="三阶段实施路径", content="- 阶段一：启动\n- 阶段二：开发\n- 阶段三：上线"),
        page_index=2,
    )
    assert tl.layout_id == "process_timeline"
    assert len(tl.slots.steps) == 3

    media = infer_template_spec_from_slide(
        SlideCard(title="架构解读", content="- 要点一\n- 要点二", asset_paths=[str(img_path)]),
        page_index=3,
    )
    assert media.layout_id == "split_media_text"
    prs = Presentation()
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    stats = render_template_slide_to_pptx(sl, media, font_face="Arial")
    assert stats["has_illustration"] is True

    # Architecture stack inference & rendering
    arch = infer_template_spec_from_slide(
        SlideCard(
            title="总体架构：四层协同体系",
            content=(
                "- 应用决策层：智能调度 + 风险看板\n"
                "- 算法分析层：视觉检测 + 多模态研判\n"
                "- 数字底座层：三维孪生 + 时序库\n"
                "- 立体感知层：无人机 + 巡检机器人\n"
                "- 纵贯：安全合规体系、运维保障"
            ),
        ),
        page_index=4,
    )
    assert arch.layout_id == "architecture_stack"
    assert len(arch.slots.layers) == 4
    assert len(arch.slots.side_pillars) == 2

    # Screenshot showcase inference & lossless multi-image embed
    showcase = infer_template_spec_from_slide(
        SlideCard(
            title="视频监控平台界面展示",
            content="- 实时告警高亮\n- 工单闭环联动",
            asset_paths=[str(img_path), str(img_path)],
        ),
        page_index=5,
    )
    assert showcase.layout_id == "screenshot_showcase"
    assert len(showcase.slots.screenshots) == 2
    sl_sc = prs.slides.add_slide(prs.slide_layouts[6])
    sc_stats = render_template_slide_to_pptx(sl_sc, showcase, font_face="Arial")
    assert sc_stats["has_illustration"] is True
    pic_count = sum(1 for sh in sl_sc.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)
    assert pic_count == 2


def test_template_api_endpoints_and_workflow_export(tmp_path: Path):
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    r_layouts = client.get("/api/templates/layouts")
    assert r_layouts.status_code == 200
    assert len(r_layouts.json()["layouts"]) == 11

    proj = Project(
        name="模板直出测试",
        pages=[
            SlideCard(page_role="封面页", title="项目总结", content="年度汇报"),
            SlideCard(title="核心指标", content="- 效率提升 40%\n- 成本降低 25%"),
        ],
    )
    store.save_project(proj)
    assert is_slide_exportable(proj.pages[0], "template_pptx") is True

    pid = proj.pages[1].id
    r_gen = client.post(f"/api/projects/{proj.id}/pages/{pid}/template-spec")
    assert r_gen.status_code == 200
    spec = r_gen.json()["template_spec"]
    spec["header"]["title"] = "实时修改后的标题"

    r_patch = client.patch(f"/api/projects/{proj.id}/pages/{pid}/template-spec", json=spec)
    assert r_patch.status_code == 200
    assert r_patch.json()["template_spec"]["header"]["title"] == "实时修改后的标题"

    engine = PPTWorkflowEngine(settings, store=store)
    out = engine.export_project(proj.id, mode="template_pptx")
    assert out.exists() and out.stat().st_size > 0
    prs = Presentation(str(out))
    assert len(prs.slides) == 2
    all_text = "\n".join(sh.text_frame.text for sh in prs.slides[1].shapes if sh.has_text_frame)
    assert "实时修改后的标题" in all_text


def test_qa_auto_fix_loop_and_api(tmp_path: Path):
    # 1. Missing illustration + >4 KPI cards + long title with separator
    overcrowded = TemplateSlideSpec(
        layout_id="kpi_cards_3",
        header=TemplateHeader(
            title="这是一个非常长的核心业务汇报结论标题——用来测试自动将后半句下移副标题不会丢字"
        ),
        slots=TemplateSlots(
            cards=[
                TemplateCardItem(metric=f"{i}%", label=f"指标{i}", detail="说明")
                for i in range(1, 7)
            ],
            illustration=TemplateIllustrationSlot(enabled=True, asset_path="/nonexistent/foo.png"),
        ),
    )
    low_contrast = ColorPalette(main="#FFFFFF", secondary="#F8FAFC", accent="#FFFFFF")
    res = auto_fix_slide_overflow(overcrowded, palette=low_contrast)
    assert res["fixed"] is True
    assert res["spec"].layout_id == "split_media_text"
    assert res["spec"].slots.illustration.enabled is False
    assert len(res["spec"].header.title) <= 36
    assert "用来测试" in res["spec"].header.subtitle
    assert any("对比度" in w for w in res["before_warnings"])
    assert len(res["after_warnings"]) < len(res["before_warnings"])

    # 2. Idempotency check: running auto-fix again doesn't lose data or break layout
    res2 = auto_fix_slide_overflow(res["spec"])
    assert res2["spec"].layout_id == "split_media_text"
    assert len(res2["spec"].slots.bullets) == 6

    # 3. Large table flags split_suggested without dropping any rows
    big_table = TemplateSlideSpec(
        layout_id="comparison_table",
        header=TemplateHeader(title="大表格"),
        slots=TemplateSlots(
            table=TemplateTableData(headers=[], rows=[[f"r{i}c1", f"r{i}c2"] for i in range(9)])
        ),
    )
    tbl_res = auto_fix_slide_overflow(big_table)
    assert tbl_res["split_suggested"] is True
    assert len(tbl_res["spec"].slots.table.rows) == 9
    assert tbl_res["spec"].slots.table.headers == ["列 1", "列 2"]

    # 4. API endpoint round-trip
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path, stagger_seconds=0.0)
    store = ProjectStore(tmp_path)
    client = TestClient(create_app(settings_override=settings))
    proj = Project(
        name="QA自动修复测试",
        pages=[
            SlideCard(title="超挤页", template_spec=overcrowded.model_dump()),
            SlideCard(title="健康页", content="- 要点一\n- 要点二"),
        ],
    )
    store.save_project(proj)
    r = client.post(f"/api/projects/{proj.id}/template-auto-fix")
    assert r.status_code == 200
    body = r.json()
    assert body["fixed_pages"] >= 1
    assert body["warnings_after"] < body["warnings_before"]
