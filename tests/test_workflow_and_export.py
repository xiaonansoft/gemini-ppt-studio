"""End-to-end mocked workflow, document parser, and Editable PPTX OOXML verification tests."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any, Optional, Sequence, Type

import pymupdf as fitz
from docx import Document
from PIL import Image, ImageDraw
from pptx import Presentation

from ppt_engine.config import EngineSettings
from ppt_engine.export_pptx import export_editable_pptx, export_image_pptx, export_pdf
from ppt_engine.image_ops import image_to_bytes
from ppt_engine.parsers import chunk_text_lossless, docx_to_markdown, pdf_to_reference_strip, pdf_to_slide_images
from ppt_engine.schemas import (
    ColorPalette,
    ColorPaletteResponseSchema,
    DeckOptions,
    DetectedVisualAssetSchema,
    OCRStructuredResponseSchema,
    OCRTextElementSchema,
    OutlineResponseSchema,
    OutlineSlideSchema,
    PhotoPlacementResponseSchema,
    AssetPlacementSchema,
    SlideOptimizeMergedSchema,
    StyleRegionSchema,
    StyleRegionsResponseSchema,
    TextSplitResponseSchema,
    TextSplitSlideSchema,
)
from ppt_engine.storage import ProjectStore
from ppt_engine.workflow import PPTWorkflowEngine


def _render_dummy_slide(bg=(248, 250, 252), accent=(30, 58, 138)) -> bytes:
    img = Image.new("RGB", (1280, 720), bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([60, 50, 500, 105], fill=accent)
    draw.rectangle([60, 160, 600, 178], fill=(30, 41, 59))
    draw.rectangle([60, 192, 580, 210], fill=(30, 41, 59))
    draw.rectangle([740, 160, 1180, 540], fill=(16, 185, 129))
    return image_to_bytes(img, fmt="PNG")


class FakeGeminiService:
    """Deterministic in-memory mock implementing the exact GeminiService interface."""

    def __init__(self, settings: EngineSettings) -> None:
        self.settings = settings
        self.calls: list[str] = []

    def generate_text(self, prompt: str, **kwargs: Any) -> str:
        self.calls.append("generate_text")
        return "BACKGROUND: #F8FAFC clean matte paper. COLOR SYSTEM: #1E3A8A primary, #F97316 accent."

    def generate_structured(self, prompt: str, schema_cls: Type, **kwargs: Any) -> Any:
        self.calls.append(f"structured:{schema_cls.__name__}")
        if schema_cls is OutlineResponseSchema:
            return OutlineResponseSchema(
                slides=[
                    OutlineSlideSchema(title="2026 AI 战略规划", content="汇报人：战略部｜2026年", page_role="封面页"),
                    OutlineSlideSchema(title="目录", content="1. 市场趋势\n2. 核心方案", page_role="目录页"),
                    OutlineSlideSchema(title="第一章 市场趋势", content="行业增速与机会窗口", page_role="章节过渡页"),
                    OutlineSlideSchema(title="核心增长指标", content="营收同比增长 45%，毛利率提升至 62%。", page_role="正文页"),
                    OutlineSlideSchema(title="第二章 核心方案", content="技术与商业双轮驱动", page_role="章节过渡页"),
                    OutlineSlideSchema(title="感谢聆听", content="欢迎交流与指正", page_role="结束页"),
                ]
            )
        if schema_cls is TextSplitResponseSchema:
            return TextSplitResponseSchema(
                slides=[
                    TextSplitSlideSchema(level=0, title="年度经营报告", content="2026年"),
                    TextSplitSlideSchema(level=1, title="业绩亮点", content=""),
                    TextSplitSlideSchema(level=2, title="核心数据表", content="| 指标 | 数值 |\n| --- | --- |\n| ARR | 1.2亿 |", suggestions="使用双柱对比图"),
                ]
            )
        if schema_cls is StyleRegionsResponseSchema:
            return StyleRegionsResponseSchema(
                background_tone="light",
                regions=[
                    StyleRegionSchema(role="封面页", x=0, y=0, width=1000, height=500, confidence=0.98),
                    StyleRegionSchema(role="正文页", x=0, y=500, width=1000, height=500, confidence=0.96),
                ],
            )
        if schema_cls is ColorPaletteResponseSchema:
            return ColorPaletteResponseSchema(main="#1E3A8A", secondary="#F8FAFC", accent="#F97316")
        if schema_cls is SlideOptimizeMergedSchema:
            return SlideOptimizeMergedSchema(
                assets=[
                    DetectedVisualAssetSchema(
                        type="photo",
                        label="产品实景图",
                        associated_text="核心亮点",
                        bounding_box=[222, 578, 750, 921],
                    )
                ],
                extracted_text="旧版核心亮点\n全年交付效率提升 3.2 倍",
            )
        if schema_cls is PhotoPlacementResponseSchema:
            return PhotoPlacementResponseSchema(
                placements=[AssetPlacementSchema(index=0, bounding_box=[220, 560, 740, 920])]
            )
        if schema_cls is OCRStructuredResponseSchema:
            return OCRStructuredResponseSchema(
                items=[
                    OCRTextElementSchema(
                        id="ocr-1",
                        original_text="2026 AI 战略规划",
                        bounding_box=[70, 46, 146, 390],
                        font_size=28.0,
                        font_color="#1E3A8A",
                        font_weight="bold",
                    ),
                    OCRTextElementSchema(
                        id="ocr-2",
                        original_text="营收同比增长 45%，核心产品线实现规模盈利。",
                        bounding_box=[222, 46, 248, 468],
                        font_size=14.0,
                        font_color="#1E293B",
                        font_weight="normal",
                    ),
                    OCRTextElementSchema(
                        id="ocr-3",
                        original_text="全年毛利率提升至 62%，研发转化率领先行业。",
                        bounding_box=[266, 46, 292, 453],
                        font_size=14.0,
                        font_color="#1E293B",
                        font_weight="normal",
                    ),
                    OCRTextElementSchema(
                        id="ocr-4",
                        original_text="3D 艺术主视觉字",
                        bounding_box=[600, 600, 700, 900],
                        font_size=44.0,
                        is_artistic=True,
                    ),
                ]
            )
        raise AssertionError(f"Unexpected schema: {schema_cls}")

    def generate_image(self, prompt: str, **kwargs: Any) -> bytes:
        self.calls.append("generate_image")
        return _render_dummy_slide()

    def edit_image_with_hard_mask(self, base_image_bytes: bytes, mask_image_bytes: bytes, prompt: str, **kwargs: Any) -> bytes:
        self.calls.append("edit_hard_mask")
        # Return clean blank background color for erased regions
        return image_to_bytes(Image.new("RGB", (1280, 720), (248, 250, 252)), fmt="PNG")

    def upscale_image(self, image_bytes: bytes, target_size: str = "4K", **kwargs: Any) -> bytes:
        self.calls.append("upscale")
        return image_bytes

    def generate_layered_svg(self, prompt: str, **kwargs: Any) -> tuple[Optional[str], Optional[bytes]]:
        self.calls.append("svg_layering")
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text x="60" y="90">Slide</text></svg>', _render_dummy_slide()


def test_word_and_pdf_parsers(tmp_path: Path):
    # Create a real .docx with heading + table
    doc = Document()
    doc.add_heading("季度复盘", level=1)
    doc.add_paragraph("整体达成率 112%")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "区域"
    tbl.cell(0, 1).text = "增长"
    tbl.cell(1, 0).text = "华东"
    tbl.cell(1, 1).text = "+38%"
    buf = io.BytesIO()
    doc.save(buf)

    md = docx_to_markdown(buf.getvalue())
    assert "# 季度复盘" in md
    assert "| 区域 | 增长 |" in md
    assert "| 华东 | +38% |" in md

    # Lossless chunking
    long_text = "\n".join(f"第{i}行内容测试数据" * 20 for i in range(60))
    chunks = chunk_text_lossless(long_text, max_chars=2000)
    assert len(chunks) >= 3
    assert "".join(chunks) == long_text

    # Create a 2-page PDF and test slide render + reference strip stitch
    pdf_doc = fitz.open()
    for _ in range(2):
        p = pdf_doc.new_page(width=960, height=540)
        p.insert_image(fitz.Rect(0, 0, 960, 540), stream=_render_dummy_slide())
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    imgs = pdf_to_slide_images(pdf_bytes, tmp_path / "pdf_pages")
    assert len(imgs) == 2 and all(p.exists() for p in imgs)
    strip = pdf_to_reference_strip(pdf_bytes)
    assert len(strip) > 1000


def test_full_deck_generation_section_master_and_editable_pptx(tmp_path: Path):
    settings = EngineSettings(gemini_api_key="fake-key", data_dir=tmp_path, stagger_seconds=0.0, max_concurrency=2)
    fake_gemini = FakeGeminiService(settings)
    engine = PPTWorkflowEngine(settings, store=ProjectStore(tmp_path), gemini=fake_gemini)

    # 1. Theme outline + TOC numbering strip
    proj = engine.create_from_outline("2026 AI 战略规划", page_count=6)
    assert len(proj.pages) == 6
    assert proj.pages[1].page_role == "目录页"
    assert "1." not in proj.pages[1].content  # cleaned TOC numbering

    # 2. Style clone analysis
    gene = engine.analyze_style_reference(proj.id, file_bytes=_render_dummy_slide(), filename="ref.png")
    assert len(gene.regions) == 2
    assert gene.palette and gene.palette.main == "#1E3A8A"

    # 3. Generate all 6 slides (2 section dividers share 1-master-to-many reuse!)
    proj = engine.generate_slides(proj.id)
    assert all(p.status == "done" and p.generated_image_path for p in proj.pages)

    # 4. Studio hard-mask refine + OCR + SVG layer
    first_id = proj.pages[0].id
    ocr_items = engine.studio_ocr_slide(proj.id, first_id)
    assert len(ocr_items) == 4
    mask_png = image_to_bytes(Image.new("L", (1280, 720), 255), "PNG")
    engine.studio_refine_with_mask(proj.id, first_id, instruction="微调标题", mask_bytes=mask_png)
    assert "edit_hard_mask" in fake_gemini.calls
    svg_slide = engine.studio_generate_svg_layer(proj.id, first_id)
    assert svg_slide.svg_path and Path(svg_slide.svg_path).exists()

    # 5. Export Editable PPTX & verify native editable textboxes, artistic-text skip, and OOXML thumbnail!
    out_pptx = engine.export_project(proj.id, mode="editable_pptx", page_ids=[proj.pages[0].id, proj.pages[3].id])
    assert out_pptx.exists()

    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == 2
    slide0_texts = [sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame]
    joined = "\n".join(slide0_texts)
    assert "2026 AI 战略规划" in joined
    assert "营收同比增长 45%" in joined
    assert "全年毛利率提升至 62%" in joined
    # Artistic text should stay in pixels, NOT become a plain textbox
    assert "3D 艺术主视觉字" not in joined
    # Two consecutive body lines should be clustered into a single multi-line text frame!
    assert any("营收同比增长 45%" in t and "全年毛利率提升至 62%" in t for t in slide0_texts)

    # Verify OOXML cover thumbnail was injected
    with zipfile.ZipFile(out_pptx, "r") as zf:
        assert "docProps/thumbnail.jpeg" in zf.namelist()
        assert "docProps/thumbnail.jpeg" in zf.read("_rels/.rels").decode("utf-8")

    # Also test image PPTX and PDF exports
    img_pptx = engine.export_project(proj.id, mode="image_pptx")
    pdf_out = engine.export_project(proj.id, mode="pdf")
    assert img_pptx.exists() and pdf_out.exists()


def test_pdf_beautification_two_pass_photorestore(tmp_path: Path):
    settings = EngineSettings(gemini_api_key="fake-key", data_dir=tmp_path, stagger_seconds=0.0)
    fake_gemini = FakeGeminiService(settings)
    engine = PPTWorkflowEngine(settings, store=ProjectStore(tmp_path), gemini=fake_gemini)

    proj = engine.create_from_pdf_or_images(image_files=[("old_slide.png", _render_dummy_slide())])
    proj = engine.generate_slides(proj.id)
    assert proj.pages[0].status == "done"
    assert len(proj.pages[0].extracted_assets) == 1
    assert "structured:SlideOptimizeMergedSchema" in fake_gemini.calls
    assert "structured:PhotoPlacementResponseSchema" in fake_gemini.calls


def test_structured_ppt_prompt_markdown_deterministic_import(tmp_path: Path):
    settings = EngineSettings(gemini_api_key="fake-key", data_dir=tmp_path, stagger_seconds=0.0)
    fake_gemini = FakeGeminiService(settings)
    engine = PPTWorkflowEngine(settings, store=ProjectStore(tmp_path), gemini=fake_gemini)

    demo_md = (Path(__file__).resolve().parent.parent / "examples" / "ppt_prompt_demo.md").read_text(encoding="utf-8")
    proj = engine.create_from_text_or_word(text=demo_md)

    # Zero LLM calls needed for explicit structured PPT Markdown!
    assert fake_gemini.calls == []
    assert len(proj.pages) == 10
    assert proj.options.color_palette.accent == "#EA580C"
    assert proj.pages[0].page_role == "封面页"
    assert proj.pages[1].page_role == "目录页"
    assert proj.pages[2].page_role == "章节过渡页"
    assert proj.pages[3].page_role == "正文页"
    assert proj.pages[9].page_role == "结束页"
    # Design hint routed to custom_prompt & stripped from content; speaker notes & appendices excluded!
    assert "三枚精致指标胶囊" in proj.pages[0].custom_prompt
    assert "排版建议" not in proj.pages[0].content
    assert "讲稿备注" not in proj.pages[0].content
    assert not any("备答口径" in p.title or "备答口径" in p.content for p in proj.pages)
