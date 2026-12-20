"""Pydantic v2 domain models & Gemini structured-output schemas."""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .models_v2 import PageV2Fields, ProjectV2Fields


PageRole = Literal["封面页", "目录页", "章节过渡页", "正文页", "结束页"]
ConcreteRenderMode = Literal["vector_svg", "hybrid_layered", "raster_editable"]
RenderMode = Literal["auto", "vector_svg", "hybrid_layered", "raster_editable"]
IllustrationPlacement = Literal["none", "left", "right", "top", "center_hero"]
AspectRatio = Literal["16:9", "4:3", "1:1", "9:16", "3:4", "21:9"]
ImageSize = Literal["1K", "2K", "4K"]
ThinkingLevel = Literal["minimal", "medium", "high"]
AssetType = Literal[
    "photo",
    "document_screenshot",
    "scientific_diagram",
    "logo",
    "brand_logo",
    "product",
    "map",
]

ASSET_TYPE_LABELS: dict[str, str] = {
    "photo": "照片/实景图",
    "document_screenshot": "文件/界面截图",
    "scientific_diagram": "科研图示/专业图表",
    "logo": "Logo/品牌标识",
    "brand_logo": "Logo/品牌标识",
    "product": "产品/设备图",
    "map": "地图/区位规划图",
}


class ColorPalette(BaseModel):
    main: str = Field(default="#1E3A8A", description="Primary theme color (#RRGGBB)")
    secondary: str = Field(default="#FFFFFF", description="Canvas background color (#RRGGBB)")
    accent: str = Field(default="#F97316", description="Highlight accent color (#RRGGBB)")


class StyleRegion(BaseModel):
    role: PageRole
    x: int = Field(ge=0, le=1000)
    y: int = Field(ge=0, le=1000)
    width: int = Field(ge=1, le=1000)
    height: int = Field(ge=1, le=1000)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class StyleGene(BaseModel):
    name: str = "自定义参考风格"
    source_type: Literal["preset", "upload", "clone"] = "preset"
    background_tone: Optional[Literal["dark", "light", "mixed"]] = None
    palette: Optional[ColorPalette] = None
    visual_dna: str = ""
    reference_image_path: Optional[str] = None
    regions: list[StyleRegion] = Field(default_factory=list)


class VisualAsset(BaseModel):
    type: str = "photo"
    type_label: str = "照片/实景图"
    label: str = ""
    associated_text: str = ""
    bounding_box: list[int] = Field(
        default_factory=list, description="[ymin, xmin, ymax, xmax] normalized 0~1000"
    )
    cropped_path: Optional[str] = None
    enabled: bool = True


class ContainerInfo(BaseModel):
    type: Literal["rectangle", "rounded_rectangle", "circle"] = "rounded_rectangle"
    bounding_box: list[int] = Field(default_factory=list)
    background_color: Optional[str] = None
    border_color: Optional[str] = None


class TextRun(BaseModel):
    text: str
    color: str  # hex without '#' e.g. '1E3A8A'


class OCRTextItem(BaseModel):
    id: str = Field(default_factory=lambda: f"txt-{uuid.uuid4().hex[:8]}")
    original_text: str
    new_text: Optional[str] = None
    bounding_box: list[int] = Field(
        description="[ymin, xmin, ymax, xmax] normalized 0~1000"
    )
    visual_center: Optional[list[int]] = None
    font_size: float = 18.0
    font_color: str = "#1E293B"
    font_weight: Literal["normal", "bold"] = "normal"
    text_align: Literal["left", "center", "right"] = "left"
    is_multi_line: bool = False
    is_vertical: bool = False
    is_artistic: bool = False
    container_info: Optional[ContainerInfo] = None
    runs: Optional[list[TextRun]] = None

    def model_post_init(self, __context) -> None:
        if self.new_text is None:
            self.new_text = self.original_text


class DeckOptions(BaseModel):
    language: Literal["zh", "en"] = "zh"
    aspect_ratio: AspectRatio = "16:9"
    image_size: ImageSize = "2K"
    thinking_level: ThinkingLevel = "medium"
    use_google_search: bool = True
    preset_style: str = "智能匹配"
    prompt_skill_id: str = ""
    custom_style_prompt: str = ""
    use_smart_color: bool = True
    color_palette: ColorPalette = Field(default_factory=ColorPalette)
    is_solid_background: bool = False
    bg_image_path: Optional[str] = None
    seed: Optional[int] = None


class TrialDraft(BaseModel):
    """Non-destructive sandbox draft for testing style/aspect/brand changes before saving."""

    id: str = Field(default_factory=lambda: f"trial_{uuid.uuid4().hex[:8]}")
    created_at: float = Field(default_factory=time.time)
    page_ids: list[str] = Field(default_factory=list)
    options: DeckOptions = Field(default_factory=DeckOptions)
    brand_kit_id: Optional[str] = None
    style_gene: Optional[StyleGene] = None
    images: dict[str, str] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)


class SlideLayerPlan(BaseModel):
    """Proactive layer architecture plan computed by AI Smart Split / Outline / Markdown Parser."""

    recommended_mode: ConcreteRenderMode = Field(
        default="vector_svg",
        description="vector_svg (100%原生PPT矢量形状) | hybrid_layered (原生表格卡片+透明RGBA插画) | raster_editable (全画幅海报+无痕擦字)",
    )
    layer_summary: str = Field(
        default="",
        description="Human-readable Chinese summary of this slide's layer breakdown",
    )
    illustration_placement: IllustrationPlacement = Field(
        default="none",
        description="Where the isolated RGBA transparent illustration sits when hybrid_layered",
    )
    transparent_asset_prompt: str = Field(
        default="",
        description="Dedicated prompt for Nano Banana 3 background='transparent' RGBA cutout layer",
    )
    native_components: list[str] = Field(
        default_factory=list,
        description="List of native editable PPT vector/table components on this slide",
    )


class SlideCard(PageV2Fields):
    id: str = Field(default_factory=lambda: f"slide-{uuid.uuid4().hex[:10]}")
    type: Literal["text", "image"] = "text"
    page_role: Optional[PageRole] = None
    render_mode: RenderMode = "auto"
    layer_plan: Optional[SlideLayerPlan] = None
    hybrid_spec: Optional[dict[str, Any]] = None
    reconstruct_spec: Optional[dict[str, Any]] = None
    title: str = ""
    content: str = ""
    custom_prompt: str = ""
    source_image_path: Optional[str] = None
    generated_image_path: Optional[str] = None
    erased_image_path: Optional[str] = None
    svg_path: Optional[str] = None
    native_svg_key: Optional[str] = None
    native_svg_path: Optional[str] = None
    template_spec: Optional[dict[str, Any]] = None
    bg_image_path: Optional[str] = None
    asset_paths: list[str] = Field(default_factory=list)
    extracted_assets: list[VisualAsset] = Field(default_factory=list)
    ocr_items: list[OCRTextItem] = Field(default_factory=list)
    status: Literal["idle", "generating", "done", "error"] = "idle"
    error: Optional[str] = None


class Project(ProjectV2Fields):
    id: str = Field(default_factory=lambda: f"proj-{uuid.uuid4().hex[:10]}")
    name: str = "未命名演示文稿"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    global_blueprint: str = ""
    options: DeckOptions = Field(default_factory=DeckOptions)
    style_gene: Optional[StyleGene] = None
    pages: list[SlideCard] = Field(default_factory=list)
    trial_drafts: list[dict[str, Any]] = Field(default_factory=list)
    previous_saved_snapshot: Optional[dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Strict Gemini Structured Output Schemas (passed to Interactions response_format)
# ---------------------------------------------------------------------------


class OutlineSlideSchema(BaseModel):
    title: str = Field(description="本页幻灯片主标题（正文页采用结论先行标题）")
    content: str = Field(description="本页幻灯片上屏正文内容（支持 Markdown 列表与表格，禁含编辑提示语）")
    custom_prompt: str = Field(
        default="",
        description="本页配图建议和设计排版建议（严禁提及具体颜色/配色）",
    )
    page_role: Optional[PageRole] = Field(
        default=None,
        description="页面属性：封面页 | 目录页 | 章节过渡页 | 正文页 | 结束页",
    )
    recommended_mode: ConcreteRenderMode = Field(
        default="vector_svg",
        description="最佳分层出片模式：vector_svg(纯表格/卡片/时间轴/清单→100%原生PPT形状) | hybrid_layered(既有表格/卡片又需2.5D/3D立体架构插画→原生表格+透明RGBA插画层) | raster_editable(高光影氛围封面/写实照片海报)",
    )
    layer_summary: str = Field(
        default="",
        description="本页主动分层结构说明，如'原生标题层 + 左侧2.5D透明厂区插画层 + 右侧3列原生表格层 + 底部4张原生卡片层'",
    )
    illustration_placement: IllustrationPlacement = Field(
        default="none",
        description="当 recommended_mode 为 hybrid_layered 时透明插画槽位：left | right | top | center_hero；否则为 none",
    )
    transparent_asset_prompt: str = Field(
        default="",
        description="当 recommended_mode 为 hybrid_layered 时，用于生成透明背景 RGBA 2.5D/3D 插画主体的英文视觉描述（严禁含文字与背景框）",
    )
    native_components: list[str] = Field(
        default_factory=list,
        description="本页包含的原生 PPT 可编辑矢量组件清单，如 ['五列痛点对照表', 'B1-B5编号卡片组', '红线指标横幅']",
    )


class OutlineResponseSchema(BaseModel):
    slides: list[OutlineSlideSchema]


class TextSplitSlideSchema(BaseModel):
    level: int = Field(
        default=2,
        description="0=总封面，1=章节过渡首页，2=目录页或普通正文页",
    )
    title: str = Field(description="页面标题")
    content: str = Field(description="100%忠于原文的上屏正文内容，保留Markdown与表格，剥离编辑元提示语")
    suggestions: str = Field(
        default="",
        description="提取原文中的配图/排版建议；若原文无显式建议，可根据内容结构补充简洁版式建议（禁写具体颜色）",
    )
    recommended_mode: ConcreteRenderMode = Field(
        default="vector_svg",
        description="主动识别最佳分层模式：vector_svg(表格/卡片/矩阵/目录/清单→100%原生矢量形状) | hybrid_layered(立体架构图/剖面示意图+表格/卡片→原生表格卡片+透明RGBA插画层) | raster_editable(实景压暗封面/写实摄影海报页)",
    )
    layer_summary: str = Field(
        default="",
        description="本页分层拆解摘要，如'100%原生矢量层：顶部标题栏 + P1-P5五列痛点卡片表 + B1-B5短板卡片组'",
    )
    illustration_placement: IllustrationPlacement = Field(
        default="none",
        description="hybrid_layered 模式下透明插画位置：left | right | top | center_hero；否则 none",
    )
    transparent_asset_prompt: str = Field(
        default="",
        description="hybrid_layered 模式下透明背景 RGBA 2.5D/3D 插画主体的英文提示词（无字、无底板框）",
    )
    native_components: list[str] = Field(
        default_factory=list,
        description="本页原生可编辑 PPT 组件标签列表，如 ['原生数据表', '编号胶囊徽章', '警示高亮框']",
    )


class TextSplitResponseSchema(BaseModel):
    slides: list[TextSplitSlideSchema]


class DetectedVisualAssetSchema(BaseModel):
    type: str = Field(
        description="photo | document_screenshot | scientific_diagram | brand_logo | product | map"
    )
    label: str = Field(description="素材简短名称（10字以内）")
    associated_text: str = Field(default="", description="与该素材相邻的关键词")
    bounding_box: list[int] = Field(
        description="严格贴合素材内边缘的 [ymin, xmin, ymax, xmax]，归一化 0~1000"
    )
    is_generic_decorative_icon: bool = Field(
        default=False,
        description="如果是通用PPT装饰图标/勋章/灯泡/齿轮/剪贴画则设为 true",
    )
    has_brand_name_or_unique_emblem: bool = Field(
        default=True,
        description="当 type 为 brand_logo 时是否具有唯一品牌/校徽识别特征",
    )


class SlideOptimizeMergedSchema(BaseModel):
    assets: list[DetectedVisualAssetSchema] = Field(default_factory=list)
    extracted_text: str = Field(
        description="仅提取PPT页面自身排版文案，绝对禁止提取上述assets配图内部的文字"
    )


class AssetPlacementSchema(BaseModel):
    index: int
    bounding_box: list[int] = Field(
        description="[ymin, xmin, ymax, xmax] 归一化 0~1000"
    )


class PhotoPlacementResponseSchema(BaseModel):
    placements: list[AssetPlacementSchema] = Field(default_factory=list)


class StyleRegionSchema(BaseModel):
    role: str = Field(description="封面页|目录页|章节过渡页|正文页|结束页")
    x: int
    y: int
    width: int
    height: int
    confidence: float = 0.9


class StyleRegionsResponseSchema(BaseModel):
    background_tone: Literal["dark", "light", "mixed"] = "light"
    regions: list[StyleRegionSchema] = Field(default_factory=list)


class ColorPaletteResponseSchema(BaseModel):
    main: str = Field(description="#RRGGBB theme color")
    secondary: str = Field(description="#RRGGBB background canvas color")
    accent: str = Field(description="#RRGGBB accent highlight color")


class OCRTextElementSchema(BaseModel):
    id: str
    original_text: str
    bounding_box: list[int] = Field(
        description="Tight [ymin, xmin, ymax, xmax] normalized 0~1000"
    )
    visual_center: list[int] = Field(
        default_factory=list, description="[x, y] normalized 0~1000"
    )
    font_color: str = Field(default="#1E293B", description="#RRGGBB")
    font_size: float = Field(default=18.0, description="Estimated PPT pt size")
    font_weight: Literal["normal", "bold"] = "normal"
    text_align: Literal["left", "center", "right"] = "left"
    is_multi_line: bool = False
    is_vertical: bool = False
    is_artistic: bool = Field(
        default=False,
        description="True ONLY for 3D extruded, brushstroke artistic, heavily rotated, or giant stylized hero typography that should stay as pixels rather than plain editable text",
    )
    container_info: Optional[ContainerInfo] = None


class OCRStructuredResponseSchema(BaseModel):
    items: list[OCRTextElementSchema] = Field(default_factory=list)
