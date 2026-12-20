"""
Hybrid Native PPTX + True-Transparent RGBA Illustration Composer (`hybrid_layered` mode).

Combines:
  1. Gemini 4 Hydrogen structured slide layout engineering (`HybridSlideBlueprintSchema`)
  2. 100% Native PowerPoint `<a:tbl>` Tables, Rounded Cards, Fused Pill Badges & Callout Bars
  3. Nano Banana 3 `background="transparent"` 2K True-RGBA Cutout Illustrations (e.g. 2.5D
     isometric factory cutaways, hardware diagrams, 3D hero visuals) inserted as independent,
     freely draggable/resizable transparent layers in PowerPoint!
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from lxml import etree as LET
from PIL import Image, ImageDraw, ImageFont
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt
from pydantic import BaseModel, Field

from .gemini_client import GeminiService
from .image_ops import clean_and_trim_rgba_cutout, make_palette_swatch_png
from .schemas import ColorPalette, DeckOptions


# ---------------------------------------------------------------------------
# Structured Hybrid Layout Blueprint Schema (0..1000 Normalized Canvas)
# ---------------------------------------------------------------------------


class HybridIllustrationCalloutSchema(BaseModel):
    label: str = Field(description="Concise callout badge text (<= 16 chars), e.g. '空中层：无人值守机场 + 无人机'")
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 placing the native callout pill cleanly near the illustration")


class HybridIllustrationSlotSchema(BaseModel):
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 reserved for the transparent RGBA illustration")
    transparent_prompt: str = Field(
        description=(
            "Detailed English visual generation prompt for Nano Banana 3 `background='transparent'`. "
            "Describe a crisp 2.5D isometric / 3D technical / conceptual illustration isolated on a pure transparent background, "
            "strictly forbidding any text labels, background rectangles, frames, or floor plates."
        )
    )
    caption: str = Field(default="", description="Optional short Chinese caption below or above the illustration")
    callouts: list[HybridIllustrationCalloutSchema] = Field(default_factory=list)


class HybridTableSpecSchema(BaseModel):
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 for this native PowerPoint table")
    section_title: str = Field(default="", description="Optional section heading immediately above the table")
    headers: list[str] = Field(description="Column header titles (2..6 columns)")
    rows: list[list[str]] = Field(description="Table data rows; every row must match len(headers)")


class HybridCardSpecSchema(BaseModel):
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 for this native rounded card")
    badge: str = Field(default="", description="Optional short badge code/pill in card header, e.g. '01', 'B1', '证据不足转人工'")
    title: str = Field(description="Card heading")
    bullets: list[str] = Field(default_factory=list, description="Concise bullet points or body lines inside the card")
    variant: Literal["default", "primary", "warning"] = Field(
        default="default",
        description="'default' light neutral card, 'primary' main-color emphasized card, or 'warning' high-alert red/amber card",
    )


class HybridFooterBarSchema(BaseModel):
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 near bottom (e.g. [905, 36, 955, 964])")
    text: str = Field(description="Concise bottom takeaway / SLA redline / numbering discipline note")
    variant: Literal["info", "warning"] = "info"


class HybridSlideBlueprintSchema(BaseModel):
    header_tag: str = Field(default="", description="Optional short project/section tag pill at top-right (<= 18 chars)")
    title: str = Field(description="Main slide title (concise action title)")
    subtitle: str = Field(default="", description="One-line executive summary subtitle under main title")
    illustrations: list[HybridIllustrationSlotSchema] = Field(
        default_factory=list,
        description="1 (or at most 2) dedicated visual slots for Nano Banana 3 transparent RGBA illustrations",
    )
    tables: list[HybridTableSpecSchema] = Field(default_factory=list, description="0..2 native PowerPoint tables")
    cards: list[HybridCardSpecSchema] = Field(default_factory=list, description="0..6 native modular rounded cards")
    footer_bar: Optional[HybridFooterBarSchema] = None


# ---------------------------------------------------------------------------
# Prompt Builder for Hybrid Layout Engineering
# ---------------------------------------------------------------------------


def build_hybrid_layout_prompt(
    *,
    title: str,
    content: str,
    custom_prompt: str,
    deck_title: str,
    palette: ColorPalette,
    transparent_hint: str = "",
) -> str:
    hint_line = f"\n预设透明插画构想：{transparent_hint}" if transparent_hint.strip() else ""
    design_line = f"\n用户版式/配图要求：{custom_prompt.strip()}" if custom_prompt.strip() else ""
    return f"""你是顶级商业发布会（Keynote / 咨询公司高管汇报）的「视觉优先·少字提炼型」PPT 架构师。
**核心原则：绝对禁止把整页做成密密麻麻的 Word 文档或纯文字表格！必须做到“大图主视觉 + 大字指标锚点 + 精炼短语”。**

请将下方素材提炼并规划为严格不重叠的 `0..1000` 归一化栅格布局（16:9 宽屏）：

【黄金版面与控字铁律（严禁任何组件 `box` 重叠！）】
1. **顶部标题带（`y: 0..140`）**：自动渲染主标题、副标题与标签，下方所有组件的 `ymin` 必须 `>= 158`；左右边距 `xmin >= 34`、`xmax <= 966`、`ymax <= 955`，组件间保留 `18~24` 间距。
2. **主视觉插画占 C 位（`illustrations[0]` 必须占画布 `40%~48%` 面积！）**：
   - 推荐将主插画放在左半栏 `[165, 34, 720, 470]` 或右半栏（如果表格在左），让 2.5D/3D 透明插画足够大、细节震撼，而不是缩在角落的小图标！
   - `transparent_prompt` 用英文描述**色彩明快、细节丰富的 2.5D 等轴测 / 3D 科技工业主视觉**，色调呼应 `{palette.main}` 与 `{palette.accent}`；**严禁生成文字、边框或矩形底板**。
   - 紧贴插画旁可配 `2~4` 个短小精悍的 `callouts` 胶囊（每个 `<= 12` 字，如 `空中：无人机巡航`、`地面：防爆机器人`）。
3. **狠心提炼文字（控字数、去长句！）**：
   - `tables` 最多 `1` 张，且只保留最核心的 `3~4` 行 × `3` 列；**每个单元格严格控制在 `6~18` 字短语**，严禁把整段长文塞进单元格！
   - `cards` 建议 `2~4` 张（不要超过 4 张，避免满屏小字块），每张卡片最多 `2~3` 条 `bullets`，**每条 `bullet <= 18` 字**，优先用「关键词：核心数字/结论」格式！
   - 若某张卡片是关键结论/红线指标，设 `variant: "warning"` 或 `"primary"` 形成强视觉对比。
4. **保真与去噪**：保留关键数字、专有名词与核心逻辑，100% 剔除 `**主标题**：`、`⚠️ 纪律`、`评审会问` 等不上屏元提示。

所属汇报项目：{deck_title}
本页标题：{title.strip()}
本页素材（请提炼浓缩为视觉化 PPT 要点，不要照搬长段落）：
{content.strip()}{design_line}{hint_line}"""


# ---------------------------------------------------------------------------
# Color & Aspect Helpers
# ---------------------------------------------------------------------------


def _hex_rgb(hex_color: str, fallback: tuple[int, int, int] = (30, 58, 138)) -> tuple[int, int, int]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            return fallback
    return fallback


def _rgb_color(hex_color: str) -> RGBColor:
    r, g, b = _hex_rgb(hex_color)
    return RGBColor(r, g, b)


def _tint_hex(hex_color: str, white_weight: float = 0.90) -> str:
    r, g, b = _hex_rgb(hex_color)
    nr = int(round(r * (1.0 - white_weight) + 255 * white_weight))
    ng = int(round(g * (1.0 - white_weight) + 255 * white_weight))
    nb = int(round(b * (1.0 - white_weight) + 255 * white_weight))
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def _is_dark_canvas(hex_color: str) -> bool:
    r, g, b = _hex_rgb(hex_color, (248, 250, 252))
    return (0.299 * r + 0.587 * g + 0.114 * b) < 110


def _safe_box(raw_box: Any, default: list[int]) -> list[int]:
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) < 4:
        return list(default)
    vals: list[int] = []
    for i in range(4):
        try:
            vals.append(max(0, min(1000, int(round(float(raw_box[i]))))))
        except (TypeError, ValueError):
            vals.append(default[i])
    y1, x1, y2, x2 = vals
    if y1 > y2:
        y1, y2 = y2, y1
    if x1 > x2:
        x1, x2 = x2, x1
    if y2 == y1:
        y2 = min(1000, y1 + 10)
    if x2 == x1:
        x2 = min(1000, x1 + 10)
    return [y1, x1, y2, x2]


def _pick_slot_aspect(box: list[int], slide_w_in: float = 13.333, slide_h_in: float = 7.5) -> str:
    y1, x1, y2, x2 = _safe_box(box, [200, 40, 620, 460])
    w_phys = max(1.0, (x2 - x1) / 1000.0 * slide_w_in)
    h_phys = max(1.0, (y2 - y1) / 1000.0 * slide_h_in)
    ratio = w_phys / h_phys
    candidates = [("16:9", 16 / 9), ("4:3", 4 / 3), ("1:1", 1.0), ("3:4", 3 / 4)]
    return min(candidates, key=lambda item: abs(math.log(ratio / item[1])))[0]


# ---------------------------------------------------------------------------
# Step 1+2 Orchestrator: Generate Blueprint + RGBA Assets + Preview PNG
# ---------------------------------------------------------------------------


def generate_hybrid_layered_slide(
    *,
    gemini: GeminiService,
    title: str,
    content: str,
    custom_prompt: str,
    deck_title: str,
    options: DeckOptions,
    save_asset_fn: Callable[[str, bytes], Path],
    transparent_hint: str = "",
) -> tuple[dict[str, Any], bytes]:
    """
    Generate a complete `hybrid_layered` slide:
      1. Structured `HybridSlideBlueprintSchema` via Gemini 4 Hydrogen
      2. 2K True-Transparent RGBA PNG cutouts via Nano Banana 3 (`background='transparent'`)
      3. High-DPI `1920x1080` composite PNG preview for Web Studio display
    Returns `(hybrid_spec_dict, preview_png_bytes)`.
    """
    palette = options.color_palette or ColorPalette()
    effective_custom_prompt = custom_prompt
    if options.prompt_skill_id:
        from .skill_registry import get_prompt_skill

        active_skill = get_prompt_skill(options.prompt_skill_id)
        if active_skill and active_skill.visual_rules:
            effective_custom_prompt = (
                f"{custom_prompt.strip()}\n\n[专项 Skill 版式规范：{active_skill.title}]\n{active_skill.visual_rules}"
            ).strip()
    layout_prompt = build_hybrid_layout_prompt(
        title=title,
        content=content,
        custom_prompt=effective_custom_prompt,
        deck_title=deck_title,
        palette=palette,
        transparent_hint=transparent_hint,
    )
    blueprint = gemini.generate_structured(
        layout_prompt,
        HybridSlideBlueprintSchema,
        temperature=0.15,
        thinking_level="medium",
    )

    swatch_png = make_palette_swatch_png(palette)
    spec_dict = blueprint.model_dump()
    spec_dict["palette"] = palette.model_dump()

    from .export_pptx import slide_dimensions_inches as _sdi

    deck_w_in, deck_h_in = _sdi(options.aspect_ratio)
    for idx, illus in enumerate(spec_dict.get("illustrations", [])):
        box = _safe_box(illus.get("box"), [200, 40, 620, 460])
        slot_aspect = _pick_slot_aspect(box, slide_w_in=deck_w_in, slide_h_in=deck_h_in)
        strict_rgba_prompt = (
            f"{illus['transparent_prompt'].strip()}\n"
            "CRITICAL OUTPUT RULES: Render ONLY the isolated 3D/2.5D subject on a 100% pure transparent alpha background. "
            "Strictly NO text, NO letters, NO numbers, NO background card, NO rectangular frame, NO border."
        )
        raw_rgba = gemini.generate_transparent_image(
            strict_rgba_prompt,
            labeled_images=[("[Color Harmony Swatch — harmonize object accents to Main & Accent]", swatch_png)],
            aspect_ratio=slot_aspect,
            image_size=options.image_size,
            thinking_level=options.thinking_level,
        )
        cleaned_rgba = clean_and_trim_rgba_cutout(raw_rgba, alpha_threshold=16)
        saved_path = save_asset_fn(f"rgba_slot{idx + 1}", cleaned_rgba)
        illus["rgba_path"] = str(saved_path)
        illus["aspect_ratio"] = slot_aspect

    preview_png = render_hybrid_preview_png(spec_dict, palette=palette)
    return spec_dict, preview_png


# ---------------------------------------------------------------------------
# Step 3: Build 100% Native PPTX Slide (Native Table + Native Cards + RGBA Cutout)
# ---------------------------------------------------------------------------


def _set_cell_border_xml(cell, border_hex: str = "CBD5E1", width_emu: int = 9525) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for side in ("lnL", "lnR", "lnT", "lnB"):
        for old in tc_pr.findall(qn(f"a:{side}")):
            tc_pr.remove(old)
        ln = LET.SubElement(tc_pr, qn(f"a:{side}"))
        ln.set("w", str(width_emu))
        ln.set("cap", "flat")
        ln.set("cmpd", "sng")
        ln.set("algn", "ctr")
        sf = LET.SubElement(ln, qn("a:solidFill"))
        clr = LET.SubElement(sf, qn("a:srgbClr"))
        clr.set("val", border_hex.lstrip("#").upper())


def add_hybrid_slide_to_pptx(
    slide,
    hybrid_spec: dict[str, Any],
    *,
    palette: Optional[ColorPalette] = None,
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    font_face: str = "微软雅黑",
) -> dict[str, int]:
    """Assemble a 100% native PowerPoint slide from `hybrid_spec` + independent RGBA transparent pictures."""
    pal_data = hybrid_spec.get("palette") or {}
    pal = palette or ColorPalette(**pal_data) if pal_data else (palette or ColorPalette())

    dark = _is_dark_canvas(pal.secondary)
    bg_hex = pal.secondary
    main_hex = pal.main
    accent_hex = pal.accent
    ink_hex = "#F8FAFC" if dark else "#0F172A"
    body_hex = "#CBD5E1" if dark else "#334155"
    muted_hex = "#94A3B8" if dark else "#64748B"
    card_bg_hex = "#1E293B" if dark else "#FFFFFF"
    card_alt_hex = "#172033" if dark else "#F8FAFC"
    border_hex = "#334155" if dark else "#CBD5E1"
    tint_main_hex = "#1E3A8A" if dark else _tint_hex(main_hex, 0.91)

    def _x(v: float) -> float:
        return max(0.0, min(slide_w_in, v / 1000.0 * slide_w_in))

    def _y(v: float) -> float:
        return max(0.0, min(slide_h_in, v / 1000.0 * slide_h_in))

    # 1. Native Slide Background + Rich Header Banner (subtle contrast & depth)
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb_color(bg_hex)

    # Subtle tinted top header canvas so the slide doesn't look like a plain white Word doc
    hdr_bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(slide_w_in), Inches(_y(144)))
    hdr_bg.fill.solid()
    hdr_bg.fill.fore_color.rgb = _rgb_color("#0F172A" if dark else _tint_hex(main_hex, 0.94))
    hdr_bg.line.fill.background()

    top_bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(slide_w_in), Inches(0.065))
    top_bar.fill.solid()
    top_bar.fill.fore_color.rgb = _rgb_color(main_hex)
    top_bar.line.fill.background()

    # Accent corner dot on top-right for visual rhythm
    accent_bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(slide_w_in * 0.78), Inches(0), Inches(slide_w_in * 0.22), Inches(0.065)
    )
    accent_bar.fill.solid()
    accent_bar.fill.fore_color.rgb = _rgb_color(accent_hex)
    accent_bar.line.fill.background()

    # 2. Native Header Block (Accent Pillar + Title + Subtitle + Optional Tag Pill)
    pillar = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(_x(36)), Inches(_y(40)), Inches(0.065), Inches(_y(92)))
    pillar.adjustments[0] = 0.5
    pillar.fill.solid()
    pillar.fill.fore_color.rgb = _rgb_color(main_hex)
    pillar.line.fill.background()

    header_tag = (hybrid_spec.get("header_tag") or "").strip()
    title_max_x = 765 if header_tag else 960
    tb_title = slide.shapes.add_textbox(Inches(_x(50)), Inches(_y(36)), Inches(_x(title_max_x - 50)), Inches(0.46))
    tf_t = tb_title.text_frame
    tf_t.margin_left = tf_t.margin_right = tf_t.margin_top = tf_t.margin_bottom = 0
    tf_t.word_wrap = True
    p_t = tf_t.paragraphs[0]
    r_t = p_t.add_run()
    r_t.text = (hybrid_spec.get("title") or "").strip()
    r_t.font.name = font_face
    r_t.font.size = Pt(20)
    r_t.font.bold = True
    r_t.font.color.rgb = _rgb_color("#FFFFFF" if dark else main_hex)

    subtitle = (hybrid_spec.get("subtitle") or "").strip()
    if subtitle:
        tb_sub = slide.shapes.add_textbox(Inches(_x(50)), Inches(_y(98)), Inches(_x(910)), Inches(0.30))
        tf_s = tb_sub.text_frame
        tf_s.margin_left = tf_s.margin_right = tf_s.margin_top = tf_s.margin_bottom = 0
        tf_s.word_wrap = True
        r_s = tf_s.paragraphs[0].add_run()
        r_s.text = subtitle
        r_s.font.name = font_face
        r_s.font.size = Pt(10.5)
        r_s.font.color.rgb = _rgb_color(muted_hex)

    if header_tag:
        pill = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(_x(775)), Inches(_y(44)), Inches(_x(189)), Inches(0.32))
        pill.adjustments[0] = 0.5
        pill.fill.solid()
        pill.fill.fore_color.rgb = _rgb_color(tint_main_hex)
        pill.line.color.rgb = _rgb_color(main_hex)
        pill.line.width = Pt(0.75)
        tf_p = pill.text_frame
        tf_p.margin_left = tf_p.margin_right = tf_p.margin_top = tf_p.margin_bottom = 0
        tf_p.vertical_anchor = MSO_ANCHOR.MIDDLE
        pp = tf_p.paragraphs[0]
        pp.alignment = PP_ALIGN.CENTER
        rp = pp.add_run()
        rp.text = header_tag[:22]
        rp.font.name = font_face
        rp.font.size = Pt(8.5)
        rp.font.bold = True
        rp.font.color.rgb = _rgb_color("#FFFFFF" if dark else main_hex)

    div_bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(_x(36)), Inches(_y(146)), Inches(_x(928)), Inches(0.014))
    div_bar.fill.solid()
    div_bar.fill.fore_color.rgb = _rgb_color(border_hex)
    div_bar.line.fill.background()

    counts = {"rgba_layers": 0, "native_tables": 0, "native_cards": 0}

    # 3. True-Transparent RGBA Illustration Layers + Native Callout Pills
    for illus in hybrid_spec.get("illustrations", []):
        y1, x1, y2, x2 = _safe_box(illus.get("box"), [170, 36, 610, 460])
        slot_x, slot_y = _x(x1), _y(y1)
        slot_w, slot_h = max(0.8, _x(x2 - x1)), max(0.8, _y(y2 - y1))

        # Subtle soft container backdrop behind transparent illustration so it anchors cleanly on grid
        backdrop = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE, Inches(slot_x), Inches(slot_y), Inches(slot_w), Inches(slot_h)
        )
        backdrop.adjustments[0] = 0.03
        backdrop.fill.solid()
        backdrop.fill.fore_color.rgb = _rgb_color(card_alt_hex)
        backdrop.line.color.rgb = _rgb_color(border_hex)
        backdrop.line.width = Pt(0.75)

        rgba_path = illus.get("rgba_path")
        if rgba_path and Path(rgba_path).exists():
            with Image.open(rgba_path) as im:
                iw, ih = max(1, im.width), max(1, im.height)
            pad_in = 0.12
            avail_w = max(0.4, slot_w - 2 * pad_in)
            avail_h = max(0.4, slot_h - 2 * pad_in - (0.24 if illus.get("caption") else 0.0))
            scale = min(avail_w / (iw / 144.0), avail_h / (ih / 144.0))
            pic_w = (iw / 144.0) * scale
            pic_h = (ih / 144.0) * scale
            if pic_w < avail_w * 0.72 and pic_h < avail_h * 0.72:
                grow = min(avail_w / pic_w, avail_h / pic_h) * 0.92
                pic_w *= grow
                pic_h *= grow
            px = slot_x + (slot_w - pic_w) / 2.0
            py = slot_y + pad_in + (avail_h - pic_h) / 2.0
            slide.shapes.add_picture(str(rgba_path), Inches(px), Inches(py), width=Inches(pic_w), height=Inches(pic_h))
            counts["rgba_layers"] += 1

        cap = (illus.get("caption") or "").strip()
        if cap:
            tb_c = slide.shapes.add_textbox(
                Inches(slot_x + 0.1), Inches(slot_y + slot_h - 0.28), Inches(max(0.5, slot_w - 0.2)), Inches(0.24)
            )
            tf_c = tb_c.text_frame
            tf_c.margin_left = tf_c.margin_right = tf_c.margin_top = tf_c.margin_bottom = 0
            pc = tf_c.paragraphs[0]
            pc.alignment = PP_ALIGN.CENTER
            rc = pc.add_run()
            rc.text = cap
            rc.font.name = font_face
            rc.font.size = Pt(8.5)
            rc.font.bold = True
            rc.font.color.rgb = _rgb_color(muted_hex)

        for co in illus.get("callouts") or []:
            cbox = co.get("box") or []
            lbl = (co.get("label") or "").strip()
            if len(cbox) == 4 and lbl:
                cy1, cx1, cy2, cx2 = [max(0, min(1000, int(v))) for v in cbox]
                cp = slide.shapes.add_shape(
                    MSO_SHAPE.ROUNDED_RECTANGLE,
                    Inches(_x(cx1)),
                    Inches(_y(cy1)),
                    Inches(max(0.75, _x(cx2 - cx1))),
                    Inches(max(0.24, _y(cy2 - cy1))),
                )
                cp.adjustments[0] = 0.45
                cp.fill.solid()
                cp.fill.fore_color.rgb = _rgb_color(card_bg_hex)
                cp.line.color.rgb = _rgb_color(main_hex)
                cp.line.width = Pt(1.0)
                tf_co = cp.text_frame
                tf_co.margin_left = tf_co.margin_right = Inches(0.06)
                tf_co.margin_top = tf_co.margin_bottom = 0
                tf_co.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf_co.word_wrap = True
                pco = tf_co.paragraphs[0]
                pco.alignment = PP_ALIGN.CENTER
                rco = pco.add_run()
                rco.text = lbl
                rco.font.name = font_face
                rco.font.size = Pt(8.0)
                rco.font.bold = True
                rco.font.color.rgb = _rgb_color(ink_hex)

    # 4. 100% Native PowerPoint `<a:tbl>` Tables
    for tbl_spec in hybrid_spec.get("tables", []):
        raw_headers = tbl_spec.get("headers") or []
        headers: list[str] = [str(h).strip() for h in raw_headers]
        rows: list[list[str]] = tbl_spec.get("rows") or []
        if not headers:
            continue
        y1, x1, y2, x2 = _safe_box(tbl_spec.get("box"), [175, 490, 610, 964])
        tx, ty = _x(x1), _y(y1)
        tw, th = max(1.5, _x(x2 - x1)), max(0.8, _y(y2 - y1))

        sec_title = (tbl_spec.get("section_title") or "").strip()
        if sec_title:
            tb_st = slide.shapes.add_textbox(Inches(tx), Inches(ty), Inches(tw), Inches(0.26))
            tf_st = tb_st.text_frame
            tf_st.margin_left = tf_st.margin_right = tf_st.margin_top = tf_st.margin_bottom = 0
            rst = tf_st.paragraphs[0].add_run()
            rst.text = sec_title
            rst.font.name = font_face
            rst.font.size = Pt(10.5)
            rst.font.bold = True
            rst.font.color.rgb = _rgb_color("#FFFFFF" if dark else main_hex)
            ty += 0.28
            th = max(0.6, th - 0.28)

        n_cols = len(headers)
        n_rows = 1 + len(rows)
        graphic_frame = slide.shapes.add_table(n_rows, n_cols, Inches(tx), Inches(ty), Inches(tw), Inches(th))
        table = graphic_frame.table

        # Proportional column widths estimated by max character count per column
        col_weights: list[float] = []
        for c_i in range(n_cols):
            max_len = max(
                [len(headers[c_i])]
                + [len(str(r[c_i])) if c_i < len(r) else 2 for r in rows]
            )
            col_weights.append(max(4.5, min(42.0, float(max_len) ** 0.80)))
        total_wt = sum(col_weights) or 1.0
        for c_i in range(n_cols):
            table.columns[c_i].width = Inches(tw * (col_weights[c_i] / total_wt))

        total_chars = sum(len(str(cell_v)) for r in rows for cell_v in r)
        cell_fs = 7.5 if total_chars > 220 else (8.0 if (n_rows >= 5 or n_cols >= 5 or total_chars > 140) else 9.0)

        for c_i, h_text in enumerate(headers):
            cell = table.cell(0, c_i)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb_color(main_hex)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.04)
            _set_cell_border_xml(cell, border_hex=border_hex)
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if c_i == 0 else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = h_text
            run.font.name = font_face
            run.font.size = Pt(cell_fs + 0.5)
            run.font.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)

        for r_i, r_vals in enumerate(rows, start=1):
            row_bg = card_bg_hex if r_i % 2 == 1 else card_alt_hex
            for c_i in range(n_cols):
                val = str(r_vals[c_i]).strip() if c_i < len(r_vals) else ""
                cell = table.cell(r_i, c_i)
                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb_color(row_bg)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = cell.margin_right = Inches(0.06)
                cell.margin_top = cell.margin_bottom = Inches(0.035)
                _set_cell_border_xml(cell, border_hex=border_hex)
                p = cell.text_frame.paragraphs[0]
                p.alignment = PP_ALIGN.CENTER if c_i == 0 and len(val) <= 6 else PP_ALIGN.LEFT
                run = p.add_run()
                run.text = val
                run.font.name = font_face
                run.font.size = Pt(cell_fs)
                run.font.bold = c_i == 0
                run.font.color.rgb = _rgb_color(main_hex if (c_i == 0 and not dark) else body_hex)

        counts["native_tables"] += 1

    # 5. 100% Native PowerPoint Modular Cards
    for card_spec in hybrid_spec.get("cards", []):
        box = card_spec.get("box") or []
        if len(box) < 4:
            continue
        y1, x1, y2, x2 = [max(0, min(1000, int(v))) for v in box[:4]]
        cx, cy = _x(x1), _y(y1)
        cw, ch = max(1.0, _x(x2 - x1)), max(0.55, _y(y2 - y1))
        variant = card_spec.get("variant", "default")

        if variant == "warning":
            c_fill = "#2C1618" if dark else "#FEF2F2"
            c_border = "#DC2626"
            c_accent = "#DC2626"
            c_title_col = "#FCA5A5" if dark else "#991B1B"
        elif variant == "primary":
            c_fill = tint_main_hex
            c_border = main_hex
            c_accent = accent_hex
            c_title_col = "#FFFFFF" if dark else main_hex
        else:
            c_fill = card_bg_hex
            c_border = border_hex
            c_accent = main_hex
            c_title_col = ink_hex

        card_shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(cx), Inches(cy), Inches(cw), Inches(ch))
        card_shp.adjustments[0] = 0.045
        card_shp.fill.solid()
        card_shp.fill.fore_color.rgb = _rgb_color(c_fill)
        card_shp.line.color.rgb = _rgb_color(c_border)
        card_shp.line.width = Pt(1.25 if variant != "default" else 0.85)

        # Top accent bar on card
        cap_bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(cx + 0.08), Inches(cy), Inches(max(0.2, cw - 0.16)), Inches(0.04)
        )
        cap_bar.fill.solid()
        cap_bar.fill.fore_color.rgb = _rgb_color(c_accent)
        cap_bar.line.fill.background()

        badge_txt = (card_spec.get("badge") or "").strip()
        title_x = cx + 0.12
        if badge_txt:
            bw_in = min(cw * 0.48, max(0.36, len(badge_txt) * 0.13 + 0.16))
            b_shp = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE, Inches(cx + 0.11), Inches(cy + 0.10), Inches(bw_in), Inches(0.24)
            )
            b_shp.adjustments[0] = 0.35
            b_shp.fill.solid()
            b_shp.fill.fore_color.rgb = _rgb_color(c_accent)
            b_shp.line.fill.background()
            tf_b = b_shp.text_frame
            tf_b.margin_left = tf_b.margin_right = tf_b.margin_top = tf_b.margin_bottom = 0
            tf_b.word_wrap = False
            tf_b.vertical_anchor = MSO_ANCHOR.MIDDLE
            pb = tf_b.paragraphs[0]
            pb.alignment = PP_ALIGN.CENTER
            rb = pb.add_run()
            rb.text = badge_txt[:14]
            rb.font.name = font_face
            rb.font.size = Pt(8.0)
            rb.font.bold = True
            rb.font.color.rgb = RGBColor(255, 255, 255)
            title_x = cx + 0.16 + bw_in

        ctitle = (card_spec.get("title") or "").strip()
        if ctitle:
            tb_ct = slide.shapes.add_textbox(
                Inches(title_x),
                Inches(cy + 0.09),
                Inches(max(0.4, cx + cw - title_x - 0.10)),
                Inches(0.28),
            )
            tf_ct = tb_ct.text_frame
            tf_ct.margin_left = tf_ct.margin_right = tf_ct.margin_top = tf_ct.margin_bottom = 0
            tf_ct.word_wrap = True
            tf_ct.vertical_anchor = MSO_ANCHOR.MIDDLE
            rct = tf_ct.paragraphs[0].add_run()
            rct.text = ctitle
            rct.font.name = font_face
            rct.font.size = Pt(10.0)
            rct.font.bold = True
            rct.font.color.rgb = _rgb_color(c_title_col)

        bullets = [str(b).strip() for b in (card_spec.get("bullets") or []) if str(b).strip()]
        if bullets:
            body_top = cy + 0.40
            body_h = max(0.22, ch - 0.46)
            tb_cb = slide.shapes.add_textbox(
                Inches(cx + 0.12), Inches(body_top), Inches(max(0.5, cw - 0.24)), Inches(body_h)
            )
            tf_cb = tb_cb.text_frame
            tf_cb.margin_left = tf_cb.margin_right = tf_cb.margin_top = tf_cb.margin_bottom = 0
            tf_cb.word_wrap = True
            tf_cb.vertical_anchor = MSO_ANCHOR.TOP
            b_fs = 8.5 if len(bullets) >= 3 or sum(len(x) for x in bullets) > 65 else 9.0
            for b_idx, b_line in enumerate(bullets):
                p = tf_cb.paragraphs[0] if b_idx == 0 else tf_cb.add_paragraph()
                p.space_after = Pt(2.5)
                p.line_spacing = 1.18
                rb = p.add_run()
                prefix = "• " if len(bullets) > 1 and not b_line.startswith(("•", "-", "·")) else ""
                rb.text = f"{prefix}{b_line}"
                rb.font.name = font_face
                rb.font.size = Pt(b_fs)
                rb.font.color.rgb = _rgb_color(body_hex)

        counts["native_cards"] += 1

    # 6. Optional Native Footer Bar
    fbar = hybrid_spec.get("footer_bar")
    if isinstance(fbar, dict) and (fbar.get("text") or "").strip():
        fy1, fx1, fy2, fx2 = _safe_box(fbar.get("box"), [908, 36, 956, 964])
        is_warn = fbar.get("variant") == "warning"
        f_shp = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(_x(fx1)),
            Inches(_y(fy1)),
            Inches(max(2.0, _x(fx2 - fx1))),
            Inches(max(0.28, _y(fy2 - fy1))),
        )
        f_shp.adjustments[0] = 0.25
        f_shp.fill.solid()
        f_shp.fill.fore_color.rgb = _rgb_color("#FEF2F2" if is_warn and not dark else tint_main_hex)
        f_shp.line.color.rgb = _rgb_color("#DC2626" if is_warn else main_hex)
        f_shp.line.width = Pt(0.85)
        tf_f = f_shp.text_frame
        tf_f.margin_left = tf_f.margin_right = Inches(0.14)
        tf_f.margin_top = tf_f.margin_bottom = 0
        tf_f.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf_f.word_wrap = True
        rf = tf_f.paragraphs[0].add_run()
        rf.text = fbar["text"].strip()
        rf.font.name = font_face
        rf.font.size = Pt(8.5)
        rf.font.bold = True
        rf.font.color.rgb = _rgb_color("#991B1B" if is_warn and not dark else ink_hex)

    return counts


# ---------------------------------------------------------------------------
# High-DPI 1920x1080 Composite PNG Preview Renderer for Web Studio UI
# ---------------------------------------------------------------------------


def _load_cjk_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size_px)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text_px(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.splitlines() or [text]:
        cur = ""
        for ch in para:
            test = cur + ch
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) > max_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur = test
        if cur:
            lines.append(cur)
    return lines or [""]


def render_hybrid_preview_png(
    hybrid_spec: dict[str, Any],
    *,
    palette: Optional[ColorPalette] = None,
    width: int = 1920,
    height: int = 1080,
) -> bytes:
    """Render a crisp 1920x1080 PNG preview of the assembled hybrid slide for Web Studio thumbnails."""
    pal_data = hybrid_spec.get("palette") or {}
    pal = palette or (ColorPalette(**pal_data) if pal_data else ColorPalette())
    dark = _is_dark_canvas(pal.secondary)

    bg_rgb = _hex_rgb(pal.secondary, (248, 250, 252))
    main_rgb = _hex_rgb(pal.main, (30, 58, 138))
    accent_rgb = _hex_rgb(pal.accent, (234, 88, 12))
    ink_rgb = (248, 250, 252) if dark else (15, 23, 42)
    body_rgb = (203, 213, 225) if dark else (51, 65, 85)
    muted_rgb = (148, 163, 184) if dark else (100, 116, 139)
    card_rgb = (30, 41, 59) if dark else (255, 255, 255)
    alt_rgb = (23, 32, 51) if dark else (248, 250, 252)
    border_rgb = (51, 65, 85) if dark else (203, 213, 225)
    tint_rgb = _hex_rgb(_tint_hex(pal.main, 0.90)) if not dark else (30, 58, 138)

    canvas = Image.new("RGBA", (width, height), (*bg_rgb, 255))
    dr = ImageDraw.Draw(canvas)

    def _px(v: float) -> int:
        return int(round(v / 1000.0 * width))

    def _py(v: float) -> int:
        return int(round(v / 1000.0 * height))

    # Header
    dr.rectangle([0, 0, width, _py(144)], fill=(15, 23, 42) if dark else _hex_rgb(_tint_hex(pal.main, 0.94)))
    dr.rectangle([0, 0, width, 10], fill=main_rgb)
    dr.rectangle([int(width * 0.78), 0, width, 10], fill=accent_rgb)
    dr.rounded_rectangle([_px(36), _py(36), _px(42), _py(126)], radius=4, fill=main_rgb)
    f_title = _load_cjk_font(40)
    f_sub = _load_cjk_font(21)
    f_sec = _load_cjk_font(21)
    f_card_t = _load_cjk_font(20)
    f_body = _load_cjk_font(17)
    f_small = _load_cjk_font(16)

    dr.text((_px(50), _py(38)), (hybrid_spec.get("title") or "")[:42], font=f_title, fill=(255, 255, 255) if dark else main_rgb)
    if hybrid_spec.get("subtitle"):
        dr.text((_px(50), _py(98)), hybrid_spec["subtitle"][:68], font=f_sub, fill=muted_rgb)
    if hybrid_spec.get("header_tag"):
        dr.rounded_rectangle([_px(775), _py(44), _px(964), _py(88)], radius=20, fill=tint_rgb, outline=main_rgb, width=2)
        dr.text((_px(792), _py(54)), hybrid_spec["header_tag"][:18], font=f_small, fill=(255, 255, 255) if dark else main_rgb)
    dr.line([_px(36), _py(146), _px(964), _py(146)], fill=border_rgb, width=2)

    # Illustrations (RGBA Alpha Composite!)
    for illus in hybrid_spec.get("illustrations", []):
        y1, x1, y2, x2 = _safe_box(illus.get("box"), [170, 36, 610, 460])
        sx1, sy1, sx2, sy2 = _px(x1), _py(y1), _px(x2), _py(y2)
        if sx2 <= sx1 + 4 or sy2 <= sy1 + 4:
            continue
        dr.rounded_rectangle([sx1, sy1, sx2, sy2], radius=14, fill=alt_rgb, outline=border_rgb, width=2)
        rgba_p = illus.get("rgba_path")
        if rgba_p and Path(rgba_p).exists():
            with Image.open(rgba_p) as raw_im:
                cut = raw_im.convert("RGBA")
            avail_w = max(40, sx2 - sx1 - 32)
            avail_h = max(40, sy2 - sy1 - (56 if illus.get("caption") else 32))
            sc = min(avail_w / max(1, cut.width), avail_h / max(1, cut.height))
            nw, nh = max(1, int(cut.width * sc)), max(1, int(cut.height * sc))
            cut_r = cut.resize((nw, nh), Image.Resampling.LANCZOS)
            ox = sx1 + (sx2 - sx1 - nw) // 2
            oy = sy1 + 16 + (avail_h - nh) // 2
            canvas.alpha_composite(cut_r, (ox, oy))
        if illus.get("caption"):
            dr.text((sx1 + 20, sy2 - 32), illus["caption"][:36], font=f_small, fill=muted_rgb)
        for co in illus.get("callouts") or []:
            cbox = co.get("box") or []
            if len(cbox) >= 4 and co.get("label"):
                cy1, cx1, cy2, cx2 = _safe_box(cbox, [200, 100, 250, 260])
                rx1, ry1, rx2, ry2 = _px(cx1), _py(cy1), _px(cx2), _py(cy2)
                if rx2 <= rx1 + 4 or ry2 <= ry1 + 4:
                    continue
                dr.rounded_rectangle([rx1, ry1, rx2, ry2], radius=12, fill=card_rgb, outline=main_rgb, width=2)
                lbl_s = str(co["label"]).strip()
                f_co = _load_cjk_font(14) if len(lbl_s) > 18 else f_small
                dr.text((rx1 + 12, ry1 + 8), lbl_s[:30], font=f_co, fill=ink_rgb)

    # Tables (proportional column widths + dynamic row heights)
    for tbl in hybrid_spec.get("tables", []):
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        if not headers:
            continue
        y1, x1, y2, x2 = _safe_box(tbl.get("box"), [175, 490, 610, 964])
        tx1, ty1, tx2, ty2 = _px(x1), _py(y1), _px(x2), _py(y2)
        if tbl.get("section_title"):
            dr.text((tx1, ty1), tbl["section_title"][:42], font=f_sec, fill=(255, 255, 255) if dark else main_rgb)
            ty1 += 34
        if tx2 <= tx1 + 20 or ty2 <= ty1 + 20:
            continue
        n_cols = len(headers)
        t_width = max(120, tx2 - tx1)
        col_wts = []
        for c_i in range(n_cols):
            m_len = max([len(str(headers[c_i]))] + [len(str(r[c_i])) if c_i < len(r) else 2 for r in rows])
            col_wts.append(max(4.5, min(42.0, float(m_len) ** 0.80)))
        wt_sum = sum(col_wts) or 1.0
        col_ws = [int(round(t_width * w / wt_sum)) for w in col_wts]
        col_ws[-1] = max(40, t_width - sum(col_ws[:-1]))
        col_xs = [tx1 + sum(col_ws[:i]) for i in range(n_cols)]

        total_chars = sum(len(str(v)) for r in rows for v in r)
        f_cell = _load_cjk_font(13) if total_chars > 200 else (_load_cjk_font(14) if total_chars > 130 else f_small)
        line_h = 17 if total_chars > 200 else 19
        hdr_h = min(38, max(18, (ty2 - ty1) // 2)) if rows else min(38, max(18, ty2 - ty1))
        dr.rectangle([tx1, ty1, tx2, ty1 + hdr_h], fill=main_rgb)
        for c_i, h_str in enumerate(headers):
            dr.text((col_xs[c_i] + 10, ty1 + max(2, (hdr_h - 18) // 2)), str(h_str)[:20], font=f_small, fill=(255, 255, 255))

        avail_rows_h = max(0, ty2 - (ty1 + hdr_h))
        if rows and avail_rows_h > 4:
            # Wrap all cells first so row heights distribute proportionally to line counts
            wrapped_rows: list[list[list[str]]] = []
            row_line_counts: list[int] = []
            for r_vals in rows:
                r_wrapped: list[list[str]] = []
                max_lines = 1
                for c_i in range(n_cols):
                    val = str(r_vals[c_i]).strip() if c_i < len(r_vals) else ""
                    w_lines = _wrap_text_px(dr, val, f_cell, max(36, col_ws[c_i] - 18))[:5]
                    r_wrapped.append(w_lines)
                    max_lines = max(max_lines, len(w_lines))
                wrapped_rows.append(r_wrapped)
                row_line_counts.append(max(1, max_lines))

            lc_sum = sum(row_line_counts) or 1
            ry_cursor = ty1 + hdr_h
            for r_idx, r_wrapped in enumerate(wrapped_rows):
                if ry_cursor >= ty2:
                    break
                rh_px = (ty2 - ry_cursor) if r_idx == len(wrapped_rows) - 1 else max(16, int(round(avail_rows_h * row_line_counts[r_idx] / lc_sum)))
                ry_bot = max(ry_cursor + 1, min(ty2, ry_cursor + rh_px))
                dr.rectangle([tx1, ry_cursor, tx2, ry_bot], fill=card_rgb if r_idx % 2 == 0 else alt_rgb, outline=border_rgb, width=1)
                for c_i in range(1, n_cols):
                    dr.line([col_xs[c_i], ty1, col_xs[c_i], ry_bot], fill=border_rgb, width=1)
                for c_i, w_lines in enumerate(r_wrapped):
                    max_fit = max(1, (ry_bot - ry_cursor - 10) // line_h)
                    c_fill_txt = main_rgb if (c_i == 0 and not dark) else body_rgb
                    for l_i, ln_s in enumerate(w_lines[:max_fit]):
                        dr.text((col_xs[c_i] + 10, ry_cursor + 6 + l_i * line_h), ln_s, font=f_cell, fill=c_fill_txt)
                ry_cursor = ry_bot

    # Cards
    for card in hybrid_spec.get("cards", []):
        box = card.get("box") or []
        if len(box) < 4:
            continue
        y1, x1, y2, x2 = _safe_box(box, [635, 36, 895, 330])
        cx1, cy1, cx2, cy2 = _px(x1), _py(y1), _px(x2), _py(y2)
        if cx2 <= cx1 + 8 or cy2 <= cy1 + 8:
            continue
        var = card.get("variant", "default")
        c_bg = ((69, 10, 10) if dark else (254, 242, 242)) if var == "warning" else (tint_rgb if var == "primary" else card_rgb)
        c_bd = (220, 38, 38) if var == "warning" else (main_rgb if var == "primary" else border_rgb)
        c_ac = (220, 38, 38) if var == "warning" else (accent_rgb if var == "primary" else main_rgb)
        dr.rounded_rectangle([cx1, cy1, cx2, cy2], radius=14, fill=c_bg, outline=c_bd, width=2)
        if cx2 - cx1 > 28:
            dr.rectangle([cx1 + 12, cy1, cx2 - 12, min(cy2, cy1 + 5)], fill=c_ac)

        tx_cursor = cx1 + 18
        badge = (card.get("badge") or "").strip()
        if badge and cx2 - cx1 > 48:
            bw = max(12, min(cx2 - cx1 - 24, max(48, len(badge) * 18 + 20)))
            dr.rounded_rectangle([cx1 + 16, cy1 + 14, cx1 + 16 + bw, min(cy2, cy1 + 44)], radius=8, fill=c_ac)
            dr.text((cx1 + 26, cy1 + 19), badge[:12], font=f_small, fill=(255, 255, 255))
            tx_cursor = cx1 + 26 + bw
        if card.get("title"):
            dr.text((tx_cursor, cy1 + 17), card["title"][:22], font=f_card_t, fill=ink_rgb)

        by_cursor = cy1 + 56
        for b_str in (card.get("bullets") or [])[:4]:
            for w_ln in _wrap_text_px(dr, f"• {b_str}", f_body, max(60, cx2 - cx1 - 36))[:2]:
                if by_cursor + 22 > cy2 - 8:
                    break
                dr.text((cx1 + 18, by_cursor), w_ln, font=f_body, fill=body_rgb)
                by_cursor += 23

    fbar = hybrid_spec.get("footer_bar")
    if isinstance(fbar, dict) and fbar.get("text"):
        fy1, fx1, fy2, fx2 = _safe_box(fbar.get("box"), [908, 36, 956, 964])
        is_warn = fbar.get("variant") == "warning"
        fb_fill = ((69, 10, 10) if dark else (254, 242, 242)) if is_warn else tint_rgb
        fb_outline = (220, 38, 38) if is_warn else main_rgb
        dr.rounded_rectangle([_px(fx1), _py(fy1), _px(fx2), _py(fy2)], radius=10, fill=fb_fill, outline=fb_outline, width=2)
        dr.text((_px(fx1) + 20, _py(fy1) + 10), fbar["text"][:76], font=f_body, fill=ink_rgb)

    out_buf = io.BytesIO()
    canvas.convert("RGB").save(out_buf, format="PNG")
    return out_buf.getvalue()
