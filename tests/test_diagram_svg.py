"""End-to-end tests for the Clean-Room Parametric Business Diagram SVG Engine (`diagram_svg.py`)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from ppt_engine.config import EngineSettings
from ppt_engine.diagram_svg import (
    DIAGRAM_CATALOG,
    DiagramKind,
    infer_diagram_spec,
    populate_diagram_spec,
    render_diagram_svg,
)
from ppt_engine.schemas import ColorPalette, DeckOptions, SlideCard
from ppt_engine.security import parse_safe_xml, sanitize_svg
from ppt_engine.template_engine import export_template_deck_pptx, infer_template_spec_from_slide
from server import create_app


def test_two_stage_semantic_diagram_router_covers_all_8_families() -> None:
    cases: list[tuple[str, str, list[str], DiagramKind]] = [
        (
            "告警感知与处置自进化闭环飞轮",
            "",
            ["秒级感知：24路摄像机实时监测", "多模态研判：大模型过滤误报", "工单派发：60秒直达班组", "数据复盘：反哺模型迭代"],
            "cycle_loop",
        ),
        (
            "一脑多端：智能调度中枢赋能全域终端",
            "",
            ["中枢：统一AI调度大脑", "高空无人机：广域热成像巡航", "轮式机器人：地面仪表精读", "定点枪球机：重点阀门24h值守"],
            "hub_orbit",
        ),
        (
            "场景落地优先级 2×2 四象限评估矩阵",
            "SWOT 分析",
            ["核心优势：现有光纤与电力100%利旧", "当前短板：高温酸雾区域人工巡检盲区", "外部机会：集团智能化专项补贴", "潜在风险：老旧仪表无数字接口"],
            "quadrant_2x2",
        ),
        (
            "从战略顶层设计到基础设施金字塔体系",
            "",
            ["顶层战略：零重大安全事故目标", "制度规范：三级联动SOP标准", "平台支撑：三维数字孪生底座", "硬件设施：防爆感知终端群"],
            "pyramid_tiers",
        ),
        (
            "多级告警降噪收敛漏斗：误报率下降 92%",
            "",
            ["原始视频事件：日均 12000 条动态触发", "边缘规则初筛：保留 15% 疑似异常", "大模型多模态复核：收敛至 3% 真实隐患", "人工确认派单：100% 高价值闭环"],
            "funnel_stages",
        ),
        (
            "端到端交付五步法工序流",
            "",
            ["现场勘测：点位标定", "网络利旧：光纤连通", "边缘部署：一体机上架", "联调测试：算法标定", "验收移交：班组培训"],
            "chevron_flow",
        ),
        (
            "工艺机理、视觉算法与运维制度三位一体协同",
            "",
            ["工艺机理：硫酸浓度与温压边界", "多模态视觉：烟雾跑冒滴漏识别", "班组SOP：一分钟应急响应机制"],
            "venn_synergy",
        ),
        (
            "年度降本增效核心目标逻辑树拆解（三大抓手）",
            "",
            ["设备利旧抓手：节约采购费 145 万元", "无人值守抓手：减少夜班巡检 60% 工时", "预测性维护：非计划停机下降 45%"],
            "tree_decomposition",
        ),
    ]

    for title, prompt, bullets, expected_kind in cases:
        spec = infer_diagram_spec(title, prompt, bullets)
        assert spec is not None, f"Expected match for {title}"
        assert spec.kind == expected_kind
        assert len(spec.nodes) >= 3
        if "SWOT" in prompt:
            assert spec.nodes[0].badge.startswith("S")


def test_all_8_diagrams_render_safe_xml_and_compile_to_100_percent_native_pptx(tmp_path: Path) -> None:
    sample_bullets = [
        "感知采集：24 路视频 & <红外> 实时接入（99.5%）",
        "智能研判：多模态大模型交叉验证 \"零漏报\"",
        "自动调度：1 分钟内触发联动工单",
        "闭环复盘：沉淀高质量行业知识库",
    ]
    palettes = [
        ColorPalette(main="#1E3A8A", secondary="#FFFFFF", accent="#0EA5E9"),
        ColorPalette(main="#38BDF8", secondary="#0F172A", accent="#F59E0B"),
    ]

    slides: list[SlideCard] = []
    for idx, item in enumerate(DIAGRAM_CATALOG):
        kind: DiagramKind = item["id"]  # type: ignore[assignment]
        d_spec = populate_diagram_spec(kind, f"{item['name']}测试页", sample_bullets)
        for pal in palettes:
            svg_str = render_diagram_svg(d_spec, palette=pal)
            assert "<foreignObject" not in svg_str
            assert "NaN" not in svg_str
            root = parse_safe_xml(sanitize_svg(svg_str))
            assert root.tag.endswith("svg")

        slide = SlideCard(
            id=f"diag_{idx + 1}",
            page_role="正文页",
            title=f"{item['name']}：核心机制拆解",
            content="\n".join(f"- {b}" for b in sample_bullets),
        )
        t_spec = infer_template_spec_from_slide(slide, page_index=idx)
        t_spec.layout_id = "smart_diagram"
        t_spec.slots.diagram = d_spec
        t_spec.slots.callout = "核心结论：所有图形均编译为 100% 原生可编辑 PowerPoint 矢量形状"
        slide.template_spec = t_spec.model_dump()
        slides.append(slide)

    out_pptx = tmp_path / "all_8_diagrams_native.pptx"
    export_template_deck_pptx(
        slides,
        out_pptx,
        options=DeckOptions(color_palette=palettes[0]),
        title="8类参数化商务关系图原生导出验收",
    )
    assert out_pptx.is_file()

    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == len(DIAGRAM_CATALOG)
    for s_idx, ppt_slide in enumerate(prs.slides):
        # Zero raster bitmap pictures — 100% native vector shapes, connectors, and textboxes!
        pic_shapes = [sh for sh in ppt_slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert len(pic_shapes) == 0, f"Slide {s_idx + 1} unexpectedly contained bitmap picture"
        assert len(ppt_slide.shapes) >= 8
        all_text = "\n".join(
            sh.text_frame.text for sh in ppt_slide.shapes if getattr(sh, "has_text_frame", False)
        )
        assert "感知采集" in all_text


def test_diagram_api_endpoints_and_consistency_batch_replace(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    r_cat = client.get("/api/diagrams/catalog")
    assert r_cat.status_code == 200
    assert len(r_cat.json()["diagrams"]) == 8

    r_svg = client.post(
        "/api/diagrams/render-svg",
        json={
            "diagram": {
                "kind": "hub_orbit",
                "center_title": "调度大脑",
                "nodes": [
                    {"badge": "01", "title": "无人机巡航", "detail": "高空热成像"},
                    {"badge": "02", "title": "轮式机器人", "detail": "地面精读"},
                    {"badge": "03", "title": "定点摄像机", "detail": "24路值守"},
                ],
            }
        },
    )
    assert r_svg.status_code == 200
    assert "CORE HUB" in r_svg.json()["svg"]

    # Create a markdown project with a flywheel slide and verify batch-replace updates diagram nodes safely
    r_proj = client.post(
        "/api/projects/from-text",
        json={
            "project_name": "关系图联动测试",
            "text": (
                "## 【P1｜封面页】 智能巡检汇报\n- 汇报单位：数字工程部\n\n"
                "## 【P2｜正文页】 告警处置自进化闭环飞轮\n- 秒级感知：接入 24 路摄像机\n- 智能研判：过滤误报\n- 闭环派单：60 秒响应"
            ),
        },
    )
    assert r_proj.status_code == 200
    proj = r_proj.json()
    pid = proj["id"]
    page_id = proj["pages"][1]["id"]

    r_ts = client.post(f"/api/projects/{pid}/pages/{page_id}/template-spec")
    assert r_ts.status_code == 200
    assert r_ts.json()["template_spec"]["layout_id"] == "smart_diagram"
    assert r_ts.json()["template_spec"]["slots"]["diagram"]["kind"] == "cycle_loop"

    # Batch replace "24 路" -> "32 路" must update diagram node text while preserving `kind == "cycle_loop"`
    r_rep = client.post(
        f"/api/projects/{pid}/batch-replace",
        json={"find_text": "24 路", "replace_text": "32 路"},
    )
    assert r_rep.status_code == 200
    updated_spec = r_rep.json()["project"]["pages"][1]["template_spec"]
    assert updated_spec["slots"]["diagram"]["kind"] == "cycle_loop"
    assert "32 路" in updated_spec["slots"]["diagram"]["nodes"][0]["detail"]
