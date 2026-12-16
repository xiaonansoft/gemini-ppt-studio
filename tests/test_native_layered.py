"""Unit tests for 100% Native Vector SVG-to-PPTX compiler, Hybrid RGBA Table/Card Composer, and Proactive AI Layering."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Type

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from ppt_engine.config import EngineSettings
from ppt_engine.hybrid_composer import (
    HybridCardSpecSchema,
    HybridFooterBarSchema,
    HybridIllustrationSlotSchema,
    HybridSlideBlueprintSchema,
    HybridTableSpecSchema,
    add_hybrid_slide_to_pptx,
    render_hybrid_preview_png,
)
from ppt_engine.image_ops import clean_and_trim_rgba_cutout, image_to_bytes
from ppt_engine.prompts import infer_slide_layer_plan
from ppt_engine.schemas import ColorPalette, DeckOptions
from ppt_engine.storage import ProjectStore
from ppt_engine.svg_to_pptx import add_svg_as_native_pptx_shapes, export_svgs_to_native_pptx
from ppt_engine.workflow import PPTWorkflowEngine


SAMPLE_LAYERED_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">
  <defs>
    <linearGradient id="hdrGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#1E3A8A" />
      <stop offset="100%" stop-color="#2563EB" />
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="1920" height="1080" fill="#F8FAFC" />
  <rect x="60" y="50" width="12" height="54" rx="6" fill="#1E3A8A" />
  <text x="90" y="90" font-size="38" font-weight="bold" fill="#0F172A">五个现场问题 ＋ 五个组织短板</text>

  <!-- Table header & card -->
  <rect x="60" y="150" width="1800" height="56" rx="8" fill="url(#hdrGrad)" />
  <rect x="60" y="206" width="1800" height="120" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.5" />
  <line x1="260" y1="150" x2="260" y2="326" stroke="#CBD5E1" stroke-width="1.5" />

  <!-- Fused centered pill badge -->
  <rect x="92" y="236" width="136" height="44" rx="22" fill="#DBEAFE" stroke="#2563EB" stroke-width="1.5" />
  <text x="160" y="264" font-size="20" font-weight="bold" fill="#1E40AF" text-anchor="middle">P1 红外判据</text>

  <!-- Multi-line tspan cell text -->
  <text x="290" y="248" font-size="22" fill="#1E293B">
    <tspan x="290" dy="0">管廊光线昏暗，水汽与酸雾降低能见度；</tspan>
    <tspan x="290" dy="32">夜间缺少红外感知手段，存在早期漏检风险。</tspan>
  </text>

  <!-- Vector icon path + polygon -->
  <polygon points="80,400 110,400 95,430" fill="#EA580C" />
  <path d="M 140 400 L 180 400 Q 200 400 200 420 L 200 440 Z" fill="#10B981" />
</svg>
"""


def _make_fake_rgba_png() -> bytes:
    img = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    # Add sparse low-alpha noise (<16) around border to verify cleanup
    img.putpixel((5, 5), (120, 130, 140, 8))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([80, 50, 320, 250], radius=28, fill=(37, 99, 235, 255), outline=(234, 88, 12, 255), width=6)
    return image_to_bytes(img, fmt="PNG")


class LayeredMockGemini:
    def __init__(self, settings: EngineSettings) -> None:
        self.settings = settings
        self.calls: list[str] = []

    def generate_structured(self, prompt: str, schema_cls: Type, **kwargs: Any) -> Any:
        self.calls.append(f"structured:{schema_cls.__name__}")
        if schema_cls is HybridSlideBlueprintSchema:
            return HybridSlideBlueprintSchema(
                title="空地协同三层感知 ＋ 两级研判四类证据",
                subtitle="任一感知层停用时其余两层无缝接续，证据不足一律转人工复核",
                header_tag="P8｜技术路线",
                tables=[
                    HybridTableSpecSchema(
                        section_title="三层立体感知分工（先利旧、后增配）",
                        box=[190, 440, 560, 960],
                        headers=["感知层级", "核心装备配置", "覆盖范围与职责"],
                        rows=[
                            ["空中巡航层", "全自动机场＋无人机", "架空管廊与罐顶红外普查"],
                            ["固定监测层", "利旧摄像机＋双光谱云台", "关键阀门7×24h连续监测"],
                            ["地面机动层", "防爆轮式巡检机器人", "装置通道气体与声学检测"],
                        ],
                    )
                ],
                cards=[
                    HybridCardSpecSchema(
                        badge="证据闭环",
                        title="四类证据交叉印证",
                        bullets=["可见光读数＋红外热像温差", "声学频谱＋30天历史趋势比对"],
                        variant="primary",
                        box=[600, 40, 875, 485],
                    ),
                    HybridCardSpecSchema(
                        badge="⚠️ 硬性门禁",
                        title="研判输出收敛为两类结论",
                        bullets=["确诊告警：双证据达标自动派单", "疑似异常：证据不足一律转人工核查"],
                        variant="warning",
                        box=[600, 515, 875, 960],
                    ),
                ],
                illustrations=[
                    HybridIllustrationSlotSchema(
                        box=[190, 40, 560, 420],
                        caption="空地固三层协同立体示意",
                        transparent_prompt="2.5D isometric chemical plant drone and explosion-proof robot, pure transparent background",
                    )
                ],
                footer_bar=HybridFooterBarSchema(
                    box=[905, 40, 955, 960],
                    text="考核红线：全平台30天日均无效告警 ≤ 5 条，杜绝单一视觉误报扰民",
                    variant="info",
                ),
            )
        raise AssertionError(f"Unexpected schema {schema_cls}")

    def generate_transparent_image(self, prompt: str, **kwargs: Any) -> bytes:
        self.calls.append("transparent_rgba")
        return _make_fake_rgba_png()

    def generate_layered_svg(self, prompt: str, **kwargs: Any) -> tuple[Optional[str], Optional[bytes]]:
        self.calls.append("svg_layering")
        preview = image_to_bytes(Image.new("RGB", (1280, 720), (248, 250, 252)), fmt="PNG")
        return SAMPLE_LAYERED_SVG, preview

    def generate_image(self, prompt: str, **kwargs: Any) -> bytes:
        self.calls.append("generate_image")
        return image_to_bytes(Image.new("RGB", (1280, 720), (248, 250, 252)), fmt="PNG")


def test_svg_to_native_pptx_compiler_zero_bitmaps(tmp_path: Path):
    out_pptx = tmp_path / "native_svg.pptx"
    export_svgs_to_native_pptx([SAMPLE_LAYERED_SVG], out_pptx, title="SVG 原生矢量测试")
    assert out_pptx.exists()

    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == 1
    slide = prs.slides[0]

    pictures = [sh for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pictures) == 0, "100% vector SVG mode must produce 0 bitmap pictures!"

    all_texts = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
    joined = "\n".join(all_texts)
    assert "五个现场问题 ＋ 五个组织短板" in joined
    assert "P1 红外判据" in joined
    assert "管廊光线昏暗" in joined
    assert "夜间缺少红外感知手段" in joined

    # Confirm P1 pill text was fused directly into an AutoShape (not a loose overlapping textbox)
    fused_badges = [
        sh
        for sh in slide.shapes
        if sh.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and sh.has_text_frame and "P1 红外判据" in sh.text_frame.text
    ]
    assert len(fused_badges) == 1


def test_rgba_trim_and_hybrid_table_card_pptx_assembly(tmp_path: Path):
    cleaned = clean_and_trim_rgba_cutout(_make_fake_rgba_png(), alpha_threshold=16)
    rgba_img = Image.open(Path(tmp_path / "cut.png") if False else __import__("io").BytesIO(cleaned))
    assert rgba_img.mode == "RGBA"
    # Cropped tightly around the 240x200 rounded rect (+margin), smaller than original 400x300
    assert rgba_img.width < 320 and rgba_img.height < 260

    rgba_file = tmp_path / "cutout.png"
    rgba_file.write_bytes(cleaned)

    prs = Presentation()
    prs.slide_width = int(13.333 * 914400)
    prs.slide_height = int(7.5 * 914400)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    spec = {
        "title": "混合分层架构测试",
        "subtitle": "左透明 RGBA 插画 ＋ 右 PPT 原生表格 ＋ 底部原生卡片",
        "header_tag": "P8｜架构",
        "tables": [
            {
                "section_title": "感知矩阵",
                "box": [190, 440, 560, 960],
                "headers": ["层级", "职责"],
                "rows": [["空中无人机", "管廊巡航"], ["地面机器人", "通道检测"]],
            }
        ],
        "cards": [
            {
                "badge": "B1",
                "title": "多源证据",
                "bullets": ["红外＋可见光交叉印证"],
                "variant": "primary",
                "box": [610, 40, 880, 960],
            }
        ],
        "illustrations": [
            {
                "box": [190, 40, 560, 420],
                "caption": "2.5D空地协同插画",
                "rgba_path": str(rgba_file),
            }
        ],
        "footer_bar": {
            "box": [905, 40, 955, 960],
            "text": "注：所有元素均为独立原生图层",
            "variant": "info",
        },
    }
    stats = add_hybrid_slide_to_pptx(slide, spec, palette=ColorPalette())
    assert stats["native_tables"] == 1
    assert stats["rgba_layers"] == 1
    assert stats["native_cards"] == 1

    preview_bytes = render_hybrid_preview_png(spec, palette=ColorPalette())
    prev_img = Image.open(__import__("io").BytesIO(preview_bytes))
    assert prev_img.size == (1920, 1080)


def test_proactive_layer_plan_and_native_layered_workflow_export(tmp_path: Path):
    # 1. Verify proactive AI layer classification heuristics & Markdown directives
    p_cover = infer_slide_layer_plan(title="项目立项汇报", content="汇报单位：智能制造部", page_role="封面页")
    assert p_cover.recommended_mode == "raster_editable"

    p_table = infer_slide_layer_plan(
        title="现状痛点与组织短板",
        content="| 编号 | 问题 |\n| --- | --- |\n| P1 | 夜间盲区 |",
        custom_prompt="上表下卡布局",
        page_role="正文页",
    )
    assert p_table.recommended_mode == "vector_svg"

    p_hybrid = infer_slide_layer_plan(
        title="空地协同三层感知技术路线",
        content="| 层级 | 设备 |\n| --- | --- |\n| 空中 | 无人机 |",
        custom_prompt="左侧绘制厂区无人机与防爆机器人 2.5D 等轴测立体协同示意图，右侧展示分工表",
        page_role="正文页",
    )
    assert p_hybrid.recommended_mode == "hybrid_layered"
    assert p_hybrid.transparent_asset_prompt

    # 2. End-to-end workflow with demo Markdown -> apply_recommended_layer_modes -> generate -> native_layered_pptx
    settings = EngineSettings(gemini_api_key="fake-key", data_dir=tmp_path, stagger_seconds=0.0)
    mock_gemini = LayeredMockGemini(settings)
    engine = PPTWorkflowEngine(settings, store=ProjectStore(tmp_path), gemini=mock_gemini)  # type: ignore[arg-type]

    demo_md = (Path(__file__).resolve().parent.parent / "examples" / "ppt_prompt_demo.md").read_text(encoding="utf-8")
    proj = engine.create_from_text_or_word(text=demo_md)
    assert proj.pages[3].render_mode == "vector_svg"     # P4 table + cards
    assert proj.pages[5].render_mode == "hybrid_layered"  # P6 2.5D drone/robot + table/cards

    target_ids = [proj.pages[3].id, proj.pages[5].id]
    proj = engine.generate_slides(proj.id, target_page_ids=target_ids)
    assert proj.pages[3].svg_path and Path(proj.pages[3].svg_path).exists()
    assert proj.pages[5].hybrid_spec is not None

    out_pptx = engine.export_project(proj.id, mode="native_layered_pptx", page_ids=target_ids)
    assert out_pptx.exists()

    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == 2

    # Slide 1 (P4 vector_svg): 0 bitmap pictures, pure native vector shapes
    s1_pics = [sh for sh in prs.slides[0].shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(s1_pics) == 0

    # Slide 2 (P6 hybrid_layered): 1 native PPT table + 1 RGBA transparent cutout picture
    s2_tables = [sh for sh in prs.slides[1].shapes if sh.has_table]
    s2_pics = [sh for sh in prs.slides[1].shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(s2_tables) == 1
    assert len(s2_pics) == 1
