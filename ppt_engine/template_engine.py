"""Deterministic Hybrid Template Engine (v1 MVP).

Turns structured `TemplateSlideSpec` JSON into:
  1. 100% native, editable PowerPoint slides via `python-pptx` (zero text-erasure residue,
     sub-second export, crisp vector cards/tables/nodes/textboxes).
  2. Live preview specs consumed directly by the React `TemplateSlideRenderer` component
     so users can edit titles, KPIs, bullets, and tables in-browser at 0 Token cost.

Supports 8 core business layouts across light & dark themes and 16:9 / 4:3 canvases:
  - cover_hero
  - toc_grid
  - section_divider
  - kpi_cards_3
  - comparison_table
  - process_timeline
  - split_media_text
  - closing_cta
"""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
from pydantic import BaseModel, Field

from .diagram_svg import (
    DIAGRAM_CATALOG,
    DiagramKind,
    DiagramNode,
    DiagramSpec,
    infer_diagram_spec,
    populate_diagram_spec,
    render_diagram_svg,
)
from .export_pptx import slide_dimensions_inches
from .notes_exporter import inject_speaker_notes_to_pptx
from .schemas import ColorPalette, DeckOptions, SlideCard
from .svg_to_pptx import add_svg_as_native_pptx_shapes

logger = logging.getLogger(__name__)

LayoutId = Literal[
    "cover_hero",
    "toc_grid",
    "section_divider",
    "kpi_cards_3",
    "comparison_table",
    "process_timeline",
    "architecture_stack",
    "smart_diagram",
    "screenshot_showcase",
    "split_media_text",
    "closing_cta",
]

MIN_BODY_PT = 11.0
MIN_TITLE_PT = 18.0
MIN_COVER_TITLE_PT = 26.0

LAYOUT_CATALOG: list[dict[str, str]] = [
    {"id": "cover_hero", "name": "封面页", "desc": "大气主标题 + 副标题 + 可选无字氛围底图"},
    {"id": "toc_grid", "name": "目录页", "desc": "双栏编号卡片（适合 4~6 个章节）"},
    {"id": "section_divider", "name": "章节过渡页", "desc": "醒目章节编号 + 章节标题 + 导语"},
    {"id": "kpi_cards_3", "name": "KPI 指标卡", "desc": "2~4 张核心数据卡片（大数字 + 标签 + 说明）"},
    {"id": "comparison_table", "name": "原生对比表", "desc": "真·原生 PPT 表格 + 底部结论条"},
    {"id": "process_timeline", "name": "流程时间轴", "desc": "3~5 步横向节点连线 + 要点说明"},
    {"id": "architecture_stack", "name": "多层总体架构图", "desc": "3~6 层水平技术架构栈 + 模块积木 + 右侧纵贯保障柱"},
    {"id": "smart_diagram", "name": "咨询关系图表", "desc": "8 类参数化矢量商务图（飞轮闭环/中心辐射/四象限/金字塔/漏斗/燕尾流/维恩/逻辑树）"},
    {"id": "screenshot_showcase", "name": "真实截图样机页", "desc": "浏览器/指挥大屏样机框无损直嵌真实截图 + 右侧亮点标注"},
    {"id": "split_media_text", "name": "图文分栏页", "desc": "左图右文/左文右图（无图自动折叠为全宽卡片）"},
    {"id": "closing_cta", "name": "结束致谢页", "desc": "行动建议/请批事项 + 致谢收尾"},
]


# ---------------------------------------------------------------------------
# Strict Pydantic Contract: TemplateSlideSpec
# ---------------------------------------------------------------------------


class TemplateHeader(BaseModel):
    kicker: str = ""
    title: str = "未命名标题"
    subtitle: str = ""


class TemplateCardItem(BaseModel):
    metric: str = ""
    label: str = ""
    detail: str = ""


class TemplateTableData(BaseModel):
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class TemplateStepItem(BaseModel):
    step: str = ""
    title: str = ""
    detail: str = ""


class TemplateIllustrationSlot(BaseModel):
    enabled: bool = False
    prompt: str = ""
    placement: Literal["left", "right"] = "right"
    asset_path: Optional[str] = None
    asset_url: Optional[str] = None


class TemplateArchLayer(BaseModel):
    badge: str = ""
    name: str = ""
    modules: list[str] = Field(default_factory=list)


class TemplateScreenshotItem(BaseModel):
    caption: str = ""
    asset_path: Optional[str] = None
    asset_url: Optional[str] = None


class TemplateSlots(BaseModel):
    cards: list[TemplateCardItem] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table: TemplateTableData = Field(default_factory=TemplateTableData)
    steps: list[TemplateStepItem] = Field(default_factory=list)
    layers: list[TemplateArchLayer] = Field(default_factory=list)
    side_pillars: list[str] = Field(default_factory=list)
    diagram: Optional[DiagramSpec] = None
    screenshots: list[TemplateScreenshotItem] = Field(default_factory=list)
    illustration: TemplateIllustrationSlot = Field(default_factory=TemplateIllustrationSlot)
    meta_line: str = ""
    section_num: str = "01"
    callout: str = ""


class TemplateSlideSpec(BaseModel):
    layout_id: LayoutId = "kpi_cards_3"
    theme_id: str = "default"
    header: TemplateHeader = Field(default_factory=TemplateHeader)
    slots: TemplateSlots = Field(default_factory=TemplateSlots)
    footer_note: str = ""
    speaker_notes: str = ""


# ---------------------------------------------------------------------------
# Theme & Color Utilities
# ---------------------------------------------------------------------------


def _normalize_hex(raw: Optional[str], fallback: str = "#1E3A8A") -> str:
    s = (raw or "").strip().lstrip("#")
    if len(s) == 3 and all(c in "0123456789abcdefABCDEF" for c in s):
        s = "".join(c * 2 for c in s)
    if len(s) >= 6 and all(c in "0123456789abcdefABCDEF" for c in s[:6]):
        return f"#{s[:6].upper()}"
    return fallback.upper()


def _hex_to_rgb_tuple(hex_color: str) -> tuple[int, int, int]:
    c = _normalize_hex(hex_color, "#1E3A8A").lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _rgb(hex_color: str) -> RGBColor:
    r, g, b = _hex_to_rgb_tuple(hex_color)
    return RGBColor(r, g, b)


def _luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb_tuple(hex_color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _mix_hex(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _hex_to_rgb_tuple(c1)
    r2, g2, b2 = _hex_to_rgb_tuple(c2)
    t = max(0.0, min(1.0, t))
    r = int(round(r1 + (r2 - r1) * t))
    g = int(round(g1 + (g2 - g1) * t))
    b = int(round(b1 + (b2 - b1) * t))
    return f"#{r:02X}{g:02X}{b:02X}"


def resolve_theme_tokens(palette: Optional[ColorPalette] = None) -> dict[str, Any]:
    """Compute consistent light/dark design tokens from a project's 3-color palette."""
    main = _normalize_hex(palette.main if palette else "#1E3A8A", "#1E3A8A")
    bg = _normalize_hex(palette.secondary if palette else "#FFFFFF", "#FFFFFF")
    accent = _normalize_hex(palette.accent if palette else "#0EA5E9", "#0EA5E9")
    dark = _luminance(bg) < 0.38

    if dark:
        card = _mix_hex(bg, "#FFFFFF", 0.07)
        card_alt = _mix_hex(bg, "#FFFFFF", 0.11)
        border = _mix_hex(bg, "#FFFFFF", 0.16)
        ink = "#F8FAFC"
        muted = "#CBD5E1"
        subtle_main = _mix_hex(bg, main, 0.24)
        cover_bg = _mix_hex(bg, main, 0.18)
    else:
        card = "#F8FAFC"
        card_alt = _mix_hex(main, "#FFFFFF", 0.92)
        border = "#E2E8F0"
        ink = "#0F172A"
        muted = "#475569"
        subtle_main = _mix_hex(main, "#FFFFFF", 0.89)
        cover_bg = _mix_hex(main, "#0F172A", 0.25)

    on_main = "#FFFFFF" if _luminance(main) < 0.62 else "#0F172A"
    on_cover = "#FFFFFF" if _luminance(cover_bg) < 0.62 else "#0F172A"
    return {
        "dark": dark,
        "main": main,
        "accent": accent,
        "bg": bg,
        "card": card,
        "card_alt": card_alt,
        "border": border,
        "ink": ink,
        "muted": muted,
        "subtle_main": subtle_main,
        "on_main": on_main,
        "cover_bg": cover_bg,
        "on_cover": on_cover,
    }


# ---------------------------------------------------------------------------
# Text Fitting & Audit Helpers
# ---------------------------------------------------------------------------


def _visual_len(text: str) -> float:
    total = 0.0
    for ch in text or "":
        if ord(ch) > 127:
            total += 1.0
        elif ch == " ":
            total += 0.35
        else:
            total += 0.56
    return total


def _estimate_lines(text: str, box_w_in: float, font_pt: float) -> int:
    # Approximate em width in inches: font_pt / 72.0
    em_in = max(0.05, font_pt / 72.0)
    chars_per_line = max(4.0, (box_w_in - 0.12) / em_in)
    lines = 0
    for para in (text or "").splitlines() or [""]:
        vw = _visual_len(para)
        lines += max(1, int((vw + chars_per_line - 1e-6) // chars_per_line))
    return max(1, lines)


def _fit_font_pt(
    text: str,
    *,
    box_w_in: float,
    box_h_in: float,
    base_pt: float,
    min_pt: float = MIN_BODY_PT,
    line_height: float = 1.28,
) -> float:
    pt = float(base_pt)
    while pt > min_pt:
        est_lines = _estimate_lines(text, box_w_in, pt)
        needed_h = est_lines * (pt / 72.0) * line_height
        if needed_h <= box_h_in * 0.96:
            return round(pt, 1)
        pt -= 1.0
    return round(max(min_pt, pt), 1)


def _contrast_ratio(hex_a: str, hex_b: str) -> float:
    la = _luminance(hex_a)
    lb = _luminance(hex_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def audit_template_spec(
    spec: TemplateSlideSpec,
    palette: Optional[ColorPalette] = None,
) -> list[str]:
    """Return deterministic warnings about layout overflow, table density, missing media, and contrast."""
    warnings: list[str] = []
    title_text = spec.header.title.strip()
    if len(title_text) > 36:
        warnings.append(f"标题超过 36 字（当前 {len(title_text)} 字），建议精简为一句结论型标题。")
    if spec.layout_id == "kpi_cards_3" and len(spec.slots.cards) > 4:
        warnings.append(f"KPI 卡片超过 4 张（当前 {len(spec.slots.cards)} 张），建议精简或切换宽松版式。")
    if spec.layout_id == "process_timeline" and len(spec.slots.steps) > 5:
        warnings.append(f"流程步骤超过 5 步（当前 {len(spec.slots.steps)} 步），建议合并关键阶段或切换要点列表。")
    if spec.layout_id == "toc_grid" and len(spec.slots.steps) > 6:
        warnings.append(f"目录项超过 6 项（当前 {len(spec.slots.steps)} 项），建议合并章节。")
    if spec.layout_id == "comparison_table":
        if not spec.slots.table.headers:
            warnings.append("对比表缺少表头字段。")
        elif len(spec.slots.table.headers) > 6:
            warnings.append(f"表格列数超过 6 列（当前 {len(spec.slots.table.headers)} 列），窄屏可能显得拥挤。")
        if len(spec.slots.table.rows) > 7:
            warnings.append(f"表格行数超过 7 行（当前 {len(spec.slots.table.rows)} 行），建议拆分为两页。")
    if spec.layout_id == "architecture_stack":
        if len(spec.slots.layers) > 6:
            warnings.append(f"架构层数超过 6 层（当前 {len(spec.slots.layers)} 层），建议合并相邻技术层级。")
        crowded_layers = [ly.name for ly in spec.slots.layers if len(ly.modules) > 6]
        if crowded_layers:
            warnings.append(f"架构层（{', '.join(crowded_layers[:2])}）模块数超过 6 个，建议精简核心子模块。")
    if spec.layout_id == "screenshot_showcase" and len(spec.slots.screenshots) > 4:
        warnings.append(f"单页截图超过 4 张（当前 {len(spec.slots.screenshots)} 张），将仅展示前 4 张。")
    if spec.layout_id == "smart_diagram":
        diag = spec.slots.diagram
        if diag and len(diag.nodes) > 6:
            warnings.append(f"关系图表节点超过 6 个（当前 {len(diag.nodes)} 个），将仅渲染前 6 个核心节点。")
    if spec.slots.illustration.enabled:
        ap = spec.slots.illustration.asset_path
        if not ap or not Path(ap).is_file():
            warnings.append("插画槽位已启用但素材文件缺失，导出时将自动折叠为全宽排版。")
    if palette is not None:
        tokens = resolve_theme_tokens(palette)
        ratio = _contrast_ratio(tokens["main"], tokens["bg"])
        if ratio < 2.2:
            warnings.append(f"主题主色与背景对比度偏低（{ratio:.2f}:1），建议调整配色提高可读性。")
    total_chars = (
        sum(len(b) for b in spec.slots.bullets)
        + sum(len(c.metric) + len(c.label) + len(c.detail) for c in spec.slots.cards)
        + sum(len(s.title) + len(s.detail) for s in spec.slots.steps)
    )
    if total_chars > 360:
        warnings.append(f"本页文本密度较高（{total_chars} 字），已启用自动缩字号。")
    return warnings


def _ensure_diagram_spec(spec: TemplateSlideSpec) -> DiagramSpec:
    """Ensure `spec.slots.diagram` has valid nodes, hydrating from bullets/cards/steps/layers when switched."""
    existing = spec.slots.diagram
    kind: DiagramKind = existing.kind if existing is not None else "cycle_loop"
    if existing is not None and existing.nodes:
        return existing

    source_lines: list[str] = list(spec.slots.bullets)
    if not source_lines and spec.slots.cards:
        source_lines = [
            f"{c.label or c.metric}：{c.detail}".strip(" ：")
            for c in spec.slots.cards
            if (c.metric or c.label or c.detail)
        ]
    if not source_lines and spec.slots.steps:
        source_lines = [
            f"{s.title}：{s.detail}".strip(" ：")
            for s in spec.slots.steps
            if (s.title or s.detail)
        ]
    if not source_lines and spec.slots.layers:
        source_lines = [
            f"{ly.name}：{' + '.join(ly.modules)}".strip(" ：")
            for ly in spec.slots.layers
            if ly.name
        ]
    populated = populate_diagram_spec(kind, spec.header.title, source_lines)
    if existing is not None and existing.center_title:
        populated.center_title = existing.center_title
    if existing is not None and existing.center_subtitle:
        populated.center_subtitle = existing.center_subtitle
    return populated


def auto_fix_slide_overflow(
    spec: TemplateSlideSpec,
    palette: Optional[ColorPalette] = None,
) -> dict[str, Any]:
    """Deterministic, 0-Token QA auto-fix loop: audit -> repair -> re-audit.

    Safe & idempotent: never deletes user table rows; instead widens crowded layouts,
    collapses missing illustration slots, moves overflowing title tail into subtitle,
    and flags pages that genuinely need splitting into two slides.
    """
    before_warnings = audit_template_spec(spec, palette=palette)
    fixed = spec.model_copy(deep=True)
    actions: list[str] = []
    split_suggested = False

    # 1. Disable broken/missing illustration slot so layout widens cleanly
    if fixed.slots.illustration.enabled:
        ap = fixed.slots.illustration.asset_path
        if not ap or not Path(ap).is_file():
            fixed.slots.illustration.enabled = False
            fixed.slots.illustration.asset_path = None
            fixed.slots.illustration.asset_url = None
            actions.append("已自动折叠缺失的插画槽位，切换为全宽排版")

    # 2. Switch overcrowded KPI cards (>4) -> full-width split_media_text bullets
    if fixed.layout_id == "kpi_cards_3" and len(fixed.slots.cards) > 4:
        bullets = [
            f"{c.metric} {c.label}：{c.detail}".strip(" ：")
            for c in fixed.slots.cards
            if (c.metric or c.label or c.detail)
        ]
        fixed.layout_id = "split_media_text"
        fixed.slots.bullets = bullets
        fixed.slots.illustration.enabled = False
        actions.append(f"KPI 卡片达 {len(fixed.slots.cards)} 张，已自动切换为宽松全宽要点版式")
        if len(bullets) > 6:
            split_suggested = True

    # 3. Switch overcrowded timeline steps (>5) -> full-width split_media_text bullets
    if fixed.layout_id == "process_timeline" and len(fixed.slots.steps) > 5:
        bullets = [
            f"{s.step or f'{i + 1:02d}'} {s.title}：{s.detail}".strip(" ：")
            for i, s in enumerate(fixed.slots.steps)
        ]
        fixed.layout_id = "split_media_text"
        fixed.slots.bullets = bullets
        fixed.slots.illustration.enabled = False
        actions.append(f"流程节点达 {len(fixed.slots.steps)} 步，已自动切换为宽松全宽要点版式")
        if len(bullets) > 6:
            split_suggested = True

    # 4. Overlong title (>36 chars): split trailing clause into subtitle cleanly (no content lost)
    title_text = fixed.header.title.strip()
    if len(title_text) > 36:
        split_at = -1
        for sep in ("——", "：", ":", "，", "；", "｜", "|", " "):
            idx = title_text.find(sep, 16, 36)
            if idx != -1:
                split_at = idx
                sep_len = len(sep)
                break
        if split_at != -1:
            head = title_text[:split_at].strip()
            tail = title_text[split_at + sep_len :].strip()
            if head and tail:
                fixed.header.title = head
                fixed.header.subtitle = f"{tail}；{fixed.header.subtitle}".strip("； ") if fixed.header.subtitle else tail
                actions.append("标题超过 36 字，已将后半句无损下移至副标题")

    # 5. Table density check: never drop data, flag split_suggested so user decides
    if fixed.layout_id == "comparison_table":
        if not fixed.slots.table.headers and fixed.slots.table.rows:
            n_cols = max(len(r) for r in fixed.slots.table.rows)
            fixed.slots.table.headers = [f"列 {i + 1}" for i in range(n_cols)]
            actions.append("对比表缺少表头，已自动补齐默认列标题")
        if len(fixed.slots.table.rows) > 7 or len(fixed.slots.table.headers) > 6:
            split_suggested = True
            actions.append("表格行列较多，已启用紧凑字号（>=11pt），建议拆分为两页")

    # 6. Check high text density & architecture layer hygiene
    if fixed.layout_id == "architecture_stack":
        if not fixed.slots.layers and fixed.slots.bullets:
            fixed.slots.layers = _bullets_to_arch_layers(fixed.slots.bullets)
            actions.append("架构页缺少分层定义，已从要点自动构建分层积木")
        if len(fixed.slots.layers) > 6:
            split_suggested = True
    if fixed.layout_id == "smart_diagram":
        if fixed.slots.diagram is None or not fixed.slots.diagram.nodes:
            fixed.slots.diagram = _ensure_diagram_spec(fixed)
            actions.append("关系图表缺少节点数据，已从本页要点自动填充结构化节点")
        elif len(fixed.slots.diagram.nodes) > 6:
            fixed.slots.diagram.nodes = fixed.slots.diagram.nodes[:6]
            actions.append("关系图表节点超过 6 个，已自动收敛至前 6 个关键节点")
    if fixed.layout_id == "toc_grid" and len(fixed.slots.steps) > 6:
        split_suggested = True

    after_warnings = audit_template_spec(fixed, palette=palette)
    if any("文本密度较高" in w for w in after_warnings):
        split_suggested = True

    return {
        "spec": fixed,
        "before_warnings": before_warnings,
        "after_warnings": after_warnings,
        "actions_applied": actions,
        "split_suggested": split_suggested,
        "fixed": len(actions) > 0,
    }


# ---------------------------------------------------------------------------
# Deterministic Inference from Existing SlideCard
# ---------------------------------------------------------------------------

_MD_SEP_ROW_RE = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•·]+|\d+[.)、])\s*")
_METRIC_RE = re.compile(r"([+\-<>≤≥~]?\s*\d+(?:\.\d+)?\s*(?:%|倍|万|亿|元|s|ms|分钟|小时|天|个月|年|路|类|项|GB|TB|kW|吨|x|X))")


def _parse_markdown_table(content: str) -> Optional[TemplateTableData]:
    lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip().startswith("|") and ln.strip().endswith("|")]
    if len(lines) < 2:
        return None
    raw_rows = [[c.strip().replace("**", "") for c in ln.strip("|").split("|")] for ln in lines]
    data_rows = [r for i, r in enumerate(raw_rows) if not (i == 1 and all(re.match(r"^[:\-\s]+$", cell or "-") for cell in r))]
    if len(data_rows) < 2:
        return None
    headers = data_rows[0]
    n_cols = len(headers)
    if n_cols == 0:
        return None
    rows = [(r + [""] * max(0, n_cols - len(r)))[:n_cols] for r in data_rows[1:]]
    return TemplateTableData(headers=headers, rows=rows)


def _clean_bullets(content: str) -> list[str]:
    out: list[str] = []
    for ln in (content or "").splitlines():
        s = ln.strip()
        if not s or (s.startswith("|") and s.endswith("|")) or _MD_SEP_ROW_RE.match(s):
            continue
        cleaned = _BULLET_PREFIX_RE.sub("", s).replace("**", "").strip()
        if cleaned:
            out.append(cleaned)
    return out


def _extract_cards_from_bullets(bullets: list[str]) -> list[TemplateCardItem]:
    cards: list[TemplateCardItem] = []
    for idx, b in enumerate(bullets[:4]):
        parts = re.split(r"[：:]\s*", b, maxsplit=1)
        m = _METRIC_RE.search(b)
        if m:
            metric = m.group(1).strip()
            label = parts[0].strip() if len(parts) > 1 and len(parts[0].strip()) <= 14 else f"核心指标 {idx + 1}"
            detail = parts[1].strip() if len(parts) > 1 else b
        elif len(parts) > 1:
            metric = f"0{idx + 1}"
            label = parts[0].strip()[:14]
            detail = parts[1].strip()
        else:
            metric = f"0{idx + 1}"
            label = b[:12]
            detail = b
        cards.append(TemplateCardItem(metric=metric, label=label, detail=detail))
    return cards


def _bullets_to_arch_layers(bullets: list[str]) -> list[TemplateArchLayer]:
    layers: list[TemplateArchLayer] = []
    for idx, b in enumerate(bullets[:6]):
        parts = re.split(r"[：:|｜]\s*", b, maxsplit=1)
        if len(parts) > 1:
            raw_name = parts[0].strip()
            raw_mods = parts[1].strip()
        else:
            raw_name = f"第 {idx + 1} 层"
            raw_mods = b.strip()
        mods = [
            m.strip()
            for m in re.split(r"\s*(?:\+|、|，|,|/|；|;|·)\s*", raw_mods)
            if m.strip()
        ]
        if not mods and raw_mods:
            mods = [raw_mods[:24]]
        layers.append(
            TemplateArchLayer(
                badge=f"L{len(bullets[:6]) - idx}",
                name=raw_name[:14],
                modules=mods[:6],
            )
        )
    return layers


def _try_infer_architecture_stack(
    title: str,
    custom_prompt: str,
    bullets: list[str],
    table: Optional[TemplateTableData],
) -> Optional[tuple[list[TemplateArchLayer], list[str], str]]:
    """Detect multi-layer system/technical architecture slides and extract structured layers."""
    combined_hdr = f"{title}\n{custom_prompt}"
    has_arch_title = bool(
        re.search(r"总体架构|技术架构|系统架构|分层架构|平台架构|功能架构|[三四五六]层(?:协同|架构|体系)|云边端", combined_hdr)
    )
    layer_line_hits = sum(
        1
        for b in bullets
        if re.match(r"^(?:L\d+\s*)?[\u4e00-\u9fa5A-Za-z0-9\-]{1,10}层\s*[：:|｜]", b)
    )

    # Case A: Markdown table explicitly listing architecture layers (`层级 | 组成模块`)
    if table is not None and has_arch_title and table.headers:
        first_hdr = table.headers[0]
        if re.search(r"层|架构|level|layer", first_hdr, re.I) and 3 <= len(table.rows) <= 6:
            layers: list[TemplateArchLayer] = []
            for ri, row in enumerate(table.rows):
                lname = (row[0] if row else "").strip() or f"层级 {ri + 1}"
                rest = " + ".join(c.strip() for c in row[1:] if c.strip())
                mods = [
                    m.strip()
                    for m in re.split(r"\s*(?:\+|、|，|,|；|;)\s*", rest)
                    if m.strip()
                ]
                layers.append(
                    TemplateArchLayer(
                        badge=f"L{len(table.rows) - ri}",
                        name=lname[:14],
                        modules=(mods or [rest[:28] or lname])[:6],
                    )
                )
            callout = bullets[0] if bullets else ""
            return layers, [], callout

    if table is not None:
        return None

    # Case B: Bullet list describing >=3 architecture layers
    if layer_line_hits >= 3 or (has_arch_title and len(bullets) >= 3):
        pillar_lines: list[str] = []
        core_bullets: list[str] = []
        callout = ""
        for b in bullets:
            if re.match(r"^(?:纵贯|贯穿|侧边保障|保障体系)\s*[：:]", b):
                raw_p = re.split(r"[：:]\s*", b, maxsplit=1)[1]
                pillar_lines.extend(x.strip()[:16] for x in re.split(r"[、，,+＋/；;]", raw_p) if x.strip())
            elif re.match(r"^(?:总结|贯通|闭环|核心逻辑|说明)\s*[：:]", b) and len(core_bullets) >= 3:
                callout = b
            else:
                core_bullets.append(b)
        if len(core_bullets) >= 3:
            return _bullets_to_arch_layers(core_bullets), pillar_lines[:2], callout
    return None


def infer_template_spec_from_slide(
    slide: SlideCard,
    *,
    page_index: int = 0,
    theme_id: str = "default",
) -> TemplateSlideSpec:
    """Deterministically map any `SlideCard` to the best-fitting `TemplateSlideSpec` (0 LLM calls)."""
    role = (slide.page_role or "").strip()
    title = (slide.title or "").replace("**", "").strip() or f"第 {page_index + 1} 页"
    content = (slide.content or "").strip()
    bullets = _clean_bullets(content)
    table = _parse_markdown_table(content)

    # Pick illustration / screenshots if slide already has local assets, hybrid RGBA cutout, or explicit prompt
    valid_user_assets: list[str] = [
        ap for ap in (slide.asset_paths or []) if ap and Path(ap).exists()
    ]
    valid_extracted_assets: list[tuple[str, str]] = [
        (ea.cropped_path, ea.label or ea.type_label)
        for ea in (slide.extracted_assets or [])
        if ea.enabled and ea.cropped_path and Path(ea.cropped_path).exists()
    ]
    asset_path: Optional[str] = (
        valid_user_assets[0]
        if valid_user_assets
        else (valid_extracted_assets[0][0] if valid_extracted_assets else None)
    )
    if asset_path is None and isinstance(slide.hybrid_spec, dict):
        for illus in slide.hybrid_spec.get("illustrations") or []:
            hp = illus.get("image_path") if isinstance(illus, dict) else None
            if hp and Path(str(hp)).exists():
                asset_path = str(hp)
                break
    trans_prompt = (slide.layer_plan.transparent_asset_prompt if slide.layer_plan else "") or ""

    if role == "封面页":
        sub = bullets[0] if bullets else ""
        meta_line = " ｜ ".join(bullets[1:3]) if len(bullets) > 1 else ""
        return TemplateSlideSpec(
            layout_id="cover_hero",
            theme_id=theme_id,
            header=TemplateHeader(kicker="", title=title, subtitle=sub),
            slots=TemplateSlots(
                meta_line=meta_line,
                illustration=TemplateIllustrationSlot(
                    enabled=bool(asset_path),
                    asset_path=asset_path,
                    prompt=trans_prompt,
                ),
            ),
            speaker_notes=slide.speaker_notes or "",
        )

    if role == "目录页":
        toc_items = [
            TemplateStepItem(step=f"{i + 1:02d}", title=b, detail="")
            for i, b in enumerate(bullets[:6])
        ]
        return TemplateSlideSpec(
            layout_id="toc_grid",
            theme_id=theme_id,
            header=TemplateHeader(kicker="CONTENTS", title=title or "目录", subtitle=""),
            slots=TemplateSlots(steps=toc_items),
            speaker_notes=slide.speaker_notes or "",
        )

    if role == "章节过渡页":
        m_num = re.search(r"([0-9]{1,2}|[一二三四五六七八九十])", title)
        sec_num = m_num.group(1) if m_num else f"{page_index + 1:02d}"
        if sec_num.isdigit():
            sec_num = f"{int(sec_num):02d}"
        return TemplateSlideSpec(
            layout_id="section_divider",
            theme_id=theme_id,
            header=TemplateHeader(kicker="CHAPTER", title=title, subtitle=bullets[0] if bullets else ""),
            slots=TemplateSlots(section_num=sec_num),
            speaker_notes=slide.speaker_notes or "",
        )

    if role == "结束页":
        return TemplateSlideSpec(
            layout_id="closing_cta",
            theme_id=theme_id,
            header=TemplateHeader(kicker="NEXT STEPS", title=title, subtitle=bullets[0] if len(bullets) == 1 else ""),
            slots=TemplateSlots(bullets=bullets[:4]),
            footer_note="感谢聆听 · 敬请指正",
            speaker_notes=slide.speaker_notes or "",
        )

    # Solution Layout A: Multi-Layer System Architecture Stack (before generic table/bullets when no 2.5D cutout file)
    if not valid_user_assets and not valid_extracted_assets:
        arch_hit = _try_infer_architecture_stack(title, slide.custom_prompt or "", bullets, table)
        if arch_hit is not None:
            arch_layers, arch_pillars, arch_callout = arch_hit
            return TemplateSlideSpec(
                layout_id="architecture_stack",
                theme_id=theme_id,
                header=TemplateHeader(kicker="ARCHITECTURE", title=title, subtitle=""),
                slots=TemplateSlots(
                    layers=arch_layers,
                    side_pillars=arch_pillars,
                    callout=arch_callout,
                ),
                speaker_notes=slide.speaker_notes or "",
            )

    if table is not None:
        callout = bullets[0] if bullets else ""
        return TemplateSlideSpec(
            layout_id="comparison_table",
            theme_id=theme_id,
            header=TemplateHeader(kicker="对比分析", title=title, subtitle=""),
            slots=TemplateSlots(table=table, callout=callout),
            speaker_notes=slide.speaker_notes or "",
        )

    # Solution Layout B: Real UI / Dashboard Screenshot Showcase Mockup
    is_ui_showcase_intent = bool(
        re.search(
            r"界面展示|平台展示|系统截图|界面截图|大屏展示|监控平台|软件界面|看板展示|工作台展示|样机|UI\s*展示|dashboard",
            f"{title}\n{slide.custom_prompt or ''}",
            re.I,
        )
    )
    if len(valid_user_assets) >= 2 or (is_ui_showcase_intent and (valid_user_assets or valid_extracted_assets or not trans_prompt)):
        sc_items: list[TemplateScreenshotItem] = [
            TemplateScreenshotItem(caption=f"系统画面 {i + 1}", asset_path=ap)
            for i, ap in enumerate(valid_user_assets[:4])
        ]
        if not sc_items and valid_extracted_assets:
            sc_items = [
                TemplateScreenshotItem(caption=lbl[:18], asset_path=cp)
                for cp, lbl in valid_extracted_assets[:4]
            ]
        return TemplateSlideSpec(
            layout_id="screenshot_showcase",
            theme_id=theme_id,
            header=TemplateHeader(kicker="SYSTEM SHOWCASE", title=title, subtitle=""),
            slots=TemplateSlots(
                screenshots=sc_items,
                bullets=bullets[:4] or ["核心业务实时可视化与闭环追踪"],
            ),
            speaker_notes=slide.speaker_notes or "",
        )

    if asset_path or (slide.layer_plan and slide.layer_plan.recommended_mode == "hybrid_layered"):
        return TemplateSlideSpec(
            layout_id="split_media_text",
            theme_id=theme_id,
            header=TemplateHeader(kicker="方案解读", title=title, subtitle=""),
            slots=TemplateSlots(
                bullets=bullets[:5] or ([content] if content else []),
                illustration=TemplateIllustrationSlot(
                    enabled=bool(asset_path or trans_prompt),
                    prompt=trans_prompt,
                    placement="left" if (slide.layer_plan and slide.layer_plan.illustration_placement == "left") else "right",
                    asset_path=asset_path,
                ),
            ),
            speaker_notes=slide.speaker_notes or "",
        )

    # Solution Layout C: Parametric Consulting & Architecture Relationship Diagrams (8 vector families)
    diag_hit = infer_diagram_spec(title, slide.custom_prompt or "", bullets)
    if diag_hit is not None:
        diag_meta = next((d for d in DIAGRAM_CATALOG if d["id"] == diag_hit.kind), None)
        kicker_lbl = f"{diag_meta['badge']}模型" if diag_meta else "核心机制"
        return TemplateSlideSpec(
            layout_id="smart_diagram",
            theme_id=theme_id,
            header=TemplateHeader(kicker=kicker_lbl, title=title, subtitle=""),
            slots=TemplateSlots(
                diagram=diag_hit,
                bullets=bullets[:6],
            ),
            speaker_notes=slide.speaker_notes or "",
        )

    if re.search(r"流程|步骤|路径|路线|阶段|里程碑|时间轴|roadmap|timeline", title, re.I) and len(bullets) >= 3:
        steps: list[TemplateStepItem] = []
        for i, b in enumerate(bullets[:5]):
            parts = re.split(r"[：:]\s*", b, maxsplit=1)
            steps.append(
                TemplateStepItem(
                    step=f"{i + 1:02d}",
                    title=parts[0].strip()[:18],
                    detail=parts[1].strip() if len(parts) > 1 else "",
                )
            )
        return TemplateSlideSpec(
            layout_id="process_timeline",
            theme_id=theme_id,
            header=TemplateHeader(kicker="实施路径", title=title, subtitle=""),
            slots=TemplateSlots(steps=steps),
            speaker_notes=slide.speaker_notes or "",
        )

    metric_hits = sum(1 for b in bullets if _METRIC_RE.search(b))
    if 2 <= len(bullets) <= 4 and metric_hits >= 1:
        return TemplateSlideSpec(
            layout_id="kpi_cards_3",
            theme_id=theme_id,
            header=TemplateHeader(kicker="核心要点", title=title, subtitle=""),
            slots=TemplateSlots(cards=_extract_cards_from_bullets(bullets)),
            speaker_notes=slide.speaker_notes or "",
        )

    return TemplateSlideSpec(
        layout_id="split_media_text",
        theme_id=theme_id,
        header=TemplateHeader(kicker="核心观点", title=title, subtitle=""),
        slots=TemplateSlots(
            bullets=bullets[:6] or ([content] if content else []),
            illustration=TemplateIllustrationSlot(enabled=False),
        ),
        speaker_notes=slide.speaker_notes or "",
    )


# ---------------------------------------------------------------------------
# python-pptx Drawing Helpers
# ---------------------------------------------------------------------------


def _set_bg(slide: Any, hex_color: str) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = _rgb(hex_color)


def _add_rect(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill_hex: Optional[str] = None,
    border_hex: Optional[str] = None,
    border_pt: float = 0.75,
    rounded: bool = False,
    radius: float = 0.08,
) -> Any:
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    sh = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded:
        try:
            sh.adjustments[0] = radius
        except Exception:
            pass
    if fill_hex:
        sh.fill.solid()
        sh.fill.fore_color.rgb = _rgb(fill_hex)
    else:
        sh.fill.background()
    if border_hex:
        sh.line.color.rgb = _rgb(border_hex)
        sh.line.width = Pt(border_pt)
    else:
        sh.line.fill.background()
    return sh


def _add_text(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    *,
    font_face: str,
    size_pt: float,
    color_hex: str,
    bold: bool = False,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
    auto_shrink_min: Optional[float] = None,
    line_spacing: float = 1.25,
) -> Any:
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.03)
    tf.margin_right = Inches(0.03)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)

    final_pt = size_pt
    if auto_shrink_min is not None:
        final_pt = _fit_font_pt(text, box_w_in=w, box_h_in=h, base_pt=size_pt, min_pt=auto_shrink_min, line_height=line_spacing)

    lines = (text or "").splitlines() or [""]
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        p.space_after = Pt(4 if len(lines) > 1 else 0)
        run = p.add_run()
        run.text = line
        run.font.name = font_face
        run.font.size = Pt(final_pt)
        run.font.bold = bold
        run.font.color.rgb = _rgb(color_hex)
    return tb


def _try_load_valid_image(path_str: Optional[str]) -> Optional[tuple[bytes, int, int]]:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file():
        return None
    try:
        raw = p.read_bytes()
        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            if w <= 0 or h <= 0:
                return None
            return raw, w, h
    except Exception as exc:
        logger.warning("Template illustration unavailable (%s): %s", p, exc)
        return None


def _place_image_contain(slide: Any, raw: bytes, img_w: int, img_h: int, x: float, y: float, w: float, h: float) -> Any:
    scale = min(w / img_w, h / img_h)
    dw = img_w * scale
    dh = img_h * scale
    ox = x + (w - dw) / 2.0
    oy = y + (h - dh) / 2.0
    return slide.shapes.add_picture(io.BytesIO(raw), Inches(ox), Inches(oy), width=Inches(dw), height=Inches(dh))


def _render_standard_header(
    slide: Any,
    spec: TemplateSlideSpec,
    tokens: dict[str, Any],
    *,
    font_face: str,
    w_in: float,
    margin_x: float,
) -> float:
    content_w = w_in - 2 * margin_x
    top = 0.52
    # Accent pill bar + kicker
    _add_rect(slide, margin_x, top, 0.42, 0.06, fill_hex=tokens["accent"], rounded=True, radius=0.5)
    if spec.header.kicker:
        _add_text(
            slide,
            margin_x + 0.54,
            top - 0.11,
            4.5,
            0.28,
            spec.header.kicker.upper(),
            font_face=font_face,
            size_pt=11,
            color_hex=tokens["accent"],
            bold=True,
        )
    title_y = top + 0.22
    title_h = 0.72
    _add_text(
        slide,
        margin_x,
        title_y,
        content_w,
        title_h,
        spec.header.title,
        font_face=font_face,
        size_pt=26,
        color_hex=tokens["ink"],
        bold=True,
        valign=MSO_ANCHOR.MIDDLE,
        auto_shrink_min=MIN_TITLE_PT,
        line_spacing=1.18,
    )
    cursor_y = title_y + title_h
    if spec.header.subtitle:
        _add_text(
            slide,
            margin_x,
            cursor_y,
            content_w,
            0.38,
            spec.header.subtitle,
            font_face=font_face,
            size_pt=13,
            color_hex=tokens["muted"],
            auto_shrink_min=MIN_BODY_PT,
        )
        cursor_y += 0.44
    else:
        cursor_y += 0.14
    _add_rect(slide, margin_x, cursor_y, content_w, 0.015, fill_hex=tokens["border"])
    return cursor_y + 0.24


def _render_footer(
    slide: Any,
    text: str,
    tokens: dict[str, Any],
    *,
    font_face: str,
    w_in: float,
    h_in: float,
    margin_x: float,
    page_num: Optional[int] = None,
) -> None:
    if text:
        _add_text(
            slide,
            margin_x,
            h_in - 0.46,
            w_in - 2 * margin_x - 0.9,
            0.30,
            text,
            font_face=font_face,
            size_pt=11,
            color_hex=tokens["muted"],
            auto_shrink_min=MIN_BODY_PT,
        )
    if page_num is not None:
        _add_text(
            slide,
            w_in - margin_x - 0.7,
            h_in - 0.46,
            0.7,
            0.30,
            f"{page_num:02d}",
            font_face=font_face,
            size_pt=11,
            color_hex=tokens["muted"],
            bold=True,
            align=PP_ALIGN.RIGHT,
        )


# ---------------------------------------------------------------------------
# Per-Layout Renderers
# ---------------------------------------------------------------------------


def render_template_slide_to_pptx(
    slide_obj: Any,
    spec: TemplateSlideSpec,
    *,
    palette: Optional[ColorPalette] = None,
    font_face: str = "微软雅黑",
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    page_num: Optional[int] = None,
    preserve_master_bg: bool = False,
) -> dict[str, Any]:
    """Render a single `TemplateSlideSpec` into native PowerPoint shapes."""
    tokens = resolve_theme_tokens(palette)
    margin_x = 0.72 if slide_w_in >= 11.5 else 0.56
    content_w = slide_w_in - 2 * margin_x
    layout = spec.layout_id
    stats: dict[str, Any] = {"layout_id": layout, "has_illustration": False}

    # 1. Cover Hero
    if layout == "cover_hero":
        _set_bg(slide_obj, tokens["cover_bg"])
        # Decorative subtle side panel
        _add_rect(slide_obj, 0, 0, 0.22, slide_h_in, fill_hex=tokens["accent"])
        img_info = _try_load_valid_image(spec.slots.illustration.asset_path) if spec.slots.illustration.enabled else None
        text_w = content_w * (0.62 if img_info else 0.88)
        _add_rect(slide_obj, margin_x + 0.15, slide_h_in * 0.28, 0.9, 0.08, fill_hex=tokens["accent"], rounded=True, radius=0.5)
        _add_text(
            slide_obj,
            margin_x + 0.15,
            slide_h_in * 0.32,
            text_w,
            slide_h_in * 0.30,
            spec.header.title,
            font_face=font_face,
            size_pt=40 if slide_w_in >= 11.5 else 34,
            color_hex=tokens["on_cover"],
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
            auto_shrink_min=MIN_COVER_TITLE_PT,
            line_spacing=1.18,
        )
        if spec.header.subtitle:
            _add_text(
                slide_obj,
                margin_x + 0.15,
                slide_h_in * 0.64,
                text_w,
                0.75,
                spec.header.subtitle,
                font_face=font_face,
                size_pt=18,
                color_hex=_mix_hex(tokens["on_cover"], tokens["cover_bg"], 0.22),
                auto_shrink_min=13.0,
            )
        if spec.slots.meta_line:
            _add_text(
                slide_obj,
                margin_x + 0.15,
                slide_h_in * 0.82,
                text_w,
                0.42,
                spec.slots.meta_line,
                font_face=font_face,
                size_pt=13,
                color_hex=_mix_hex(tokens["on_cover"], tokens["cover_bg"], 0.34),
            )
        if img_info:
            _place_image_contain(
                slide_obj, img_info[0], img_info[1], img_info[2],
                margin_x + content_w * 0.65, slide_h_in * 0.18, content_w * 0.34, slide_h_in * 0.64,
            )
            stats["has_illustration"] = True
        return stats

    # 2. Section Divider
    if layout == "section_divider":
        _set_bg(slide_obj, tokens["cover_bg"])
        _add_rect(slide_obj, slide_w_in - 0.18, 0, 0.18, slide_h_in, fill_hex=tokens["accent"])
        _add_text(
            slide_obj,
            margin_x + 0.2,
            slide_h_in * 0.24,
            3.2,
            1.2,
            spec.slots.section_num or "01",
            font_face=font_face,
            size_pt=64,
            color_hex=tokens["accent"],
            bold=True,
        )
        _add_text(
            slide_obj,
            margin_x + 0.2,
            slide_h_in * 0.44,
            content_w * 0.85,
            1.2,
            spec.header.title,
            font_face=font_face,
            size_pt=36,
            color_hex=tokens["on_cover"],
            bold=True,
            auto_shrink_min=MIN_COVER_TITLE_PT,
        )
        if spec.header.subtitle:
            _add_text(
                slide_obj,
                margin_x + 0.2,
                slide_h_in * 0.64,
                content_w * 0.78,
                0.7,
                spec.header.subtitle,
                font_face=font_face,
                size_pt=16,
                color_hex=_mix_hex(tokens["on_cover"], tokens["cover_bg"], 0.24),
                auto_shrink_min=12.0,
            )
        return stats

    # Standard light/dark canvas for body layouts (skip when inheriting corporate .pptx Slide Master background!)
    if not preserve_master_bg:
        _set_bg(slide_obj, tokens["bg"])

    # 3. TOC Grid
    if layout == "toc_grid":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        items = spec.slots.steps[:6] or [
            TemplateStepItem(step=f"{i + 1:02d}", title=b) for i, b in enumerate(spec.slots.bullets[:6])
        ]
        n = max(1, len(items))
        cols = 2
        rows = (n + 1) // 2
        gap_x, gap_y = 0.34, 0.28
        card_w = (content_w - gap_x) / cols
        avail_h = slide_h_in - body_y - 0.72
        card_h = min(1.38, max(0.76, (avail_h - gap_y * (rows - 1)) / max(1, rows)))
        for idx, item in enumerate(items):
            r, c = divmod(idx, cols)
            cx = margin_x + c * (card_w + gap_x)
            cy = body_y + r * (card_h + gap_y)
            _add_rect(slide_obj, cx, cy, card_w, card_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.08)
            _add_rect(slide_obj, cx + 0.22, cy + (card_h - 0.56) / 2.0, 0.64, 0.56, fill_hex=tokens["main"], rounded=True, radius=0.2)
            _add_text(
                slide_obj, cx + 0.22, cy + (card_h - 0.56) / 2.0, 0.64, 0.56,
                item.step or f"{idx + 1:02d}",
                font_face=font_face, size_pt=17, color_hex=tokens["on_main"], bold=True,
                align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE,
            )
            _add_text(
                slide_obj, cx + 1.02, cy + 0.14, card_w - 1.24, card_h - 0.28,
                item.title,
                font_face=font_face, size_pt=17, color_hex=tokens["ink"], bold=True,
                valign=MSO_ANCHOR.MIDDLE, auto_shrink_min=12.0,
            )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 4. KPI Cards (2~4 equal columns)
    if layout == "kpi_cards_3":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        cards = spec.slots.cards[:4] or _extract_cards_from_bullets(spec.slots.bullets[:4])
        if not cards:
            cards = [TemplateCardItem(metric="01", label="核心要点", detail="请编辑本页指标卡片内容")]
        n = len(cards)
        gap = 0.28
        card_w = (content_w - gap * (n - 1)) / n
        card_h = min(3.75, max(2.2, slide_h_in - body_y - (1.28 if spec.slots.callout else 0.85)))
        for idx, card in enumerate(cards):
            cx = margin_x + idx * (card_w + gap)
            _add_rect(slide_obj, cx, body_y + 0.12, card_w, card_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.06)
            _add_rect(slide_obj, cx, body_y + 0.12, card_w, 0.10, fill_hex=tokens["main"] if idx % 2 == 0 else tokens["accent"])
            _add_text(
                slide_obj, cx + 0.26, body_y + 0.42, card_w - 0.52, 0.95,
                card.metric or f"0{idx + 1}",
                font_face=font_face, size_pt=38 if n <= 3 else 32, color_hex=tokens["main"], bold=True,
                valign=MSO_ANCHOR.MIDDLE, auto_shrink_min=20.0,
            )
            _add_text(
                slide_obj, cx + 0.26, body_y + 1.42, card_w - 0.52, 0.48,
                card.label,
                font_face=font_face, size_pt=16, color_hex=tokens["ink"], bold=True,
                auto_shrink_min=12.0,
            )
            if card.detail:
                _add_text(
                    slide_obj, cx + 0.26, body_y + 1.98, card_w - 0.52, card_h - 2.02,
                    card.detail,
                    font_face=font_face, size_pt=13, color_hex=tokens["muted"],
                    auto_shrink_min=MIN_BODY_PT, line_spacing=1.32,
                )
        if spec.slots.callout:
            cy = body_y + card_h + 0.30
            _add_rect(slide_obj, margin_x, cy, content_w, 0.58, fill_hex=tokens["subtle_main"], rounded=True, radius=0.14)
            _add_text(
                slide_obj, margin_x + 0.24, cy, content_w - 0.48, 0.58,
                spec.slots.callout,
                font_face=font_face, size_pt=12.5, color_hex=tokens["ink"], bold=True,
                valign=MSO_ANCHOR.MIDDLE, auto_shrink_min=MIN_BODY_PT,
            )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 5. Native Comparison Table
    if layout == "comparison_table":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        headers = spec.slots.table.headers or ["维度", "现状", "目标"]
        rows = spec.slots.table.rows[:8]
        n_cols = len(headers)
        n_rows = len(rows) + 1
        has_callout = bool(spec.slots.callout)
        avail_h = slide_h_in - body_y - (1.35 if has_callout else 0.78)
        table_h = max(1.2, min(avail_h, 0.62 + 0.56 * len(rows) if rows else 0.9))

        gf = slide_obj.shapes.add_table(n_rows, n_cols, Inches(margin_x), Inches(body_y + 0.08), Inches(content_w), Inches(table_h))
        tbl = gf.table
        col_w = content_w / n_cols
        for ci in range(n_cols):
            tbl.columns[ci].width = Inches(col_w)

        hdr_h = min(0.68, table_h * (1.0 if not rows else 0.32))
        tbl.rows[0].height = Inches(hdr_h)
        if rows:
            rh = max(0.32, (table_h - hdr_h) / len(rows))
            for ri in range(1, n_rows):
                tbl.rows[ri].height = Inches(rh)

        body_pt = max(MIN_BODY_PT, 12.5 if len(rows) <= 5 and n_cols <= 4 else 11.0)
        for ci, h_txt in enumerate(headers):
            cell = tbl.cell(0, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(tokens["main"])
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text_frame.word_wrap = True
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT
            r = p.add_run()
            r.text = str(h_txt)
            r.font.name = font_face
            r.font.size = Pt(body_pt + 0.5)
            r.font.bold = True
            r.font.color.rgb = _rgb(tokens["on_main"])

        for ri, r_vals in enumerate(rows, start=1):
            row_fill = tokens["card"] if ri % 2 == 1 else tokens["card_alt"]
            for ci in range(n_cols):
                val = str(r_vals[ci]) if ci < len(r_vals) else ""
                cell = tbl.cell(ri, ci)
                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb(row_fill)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.text_frame.word_wrap = True
                p = cell.text_frame.paragraphs[0]
                p.alignment = PP_ALIGN.LEFT
                r = p.add_run()
                r.text = val
                r.font.name = font_face
                r.font.size = Pt(body_pt)
                r.font.bold = ci == 0
                r.font.color.rgb = _rgb(tokens["ink"] if ci == 0 else tokens["muted"])

        if has_callout:
            cy = body_y + table_h + 0.28
            _add_rect(slide_obj, margin_x, cy, content_w, 0.58, fill_hex=tokens["subtle_main"], rounded=True, radius=0.14)
            _add_text(
                slide_obj, margin_x + 0.24, cy, content_w - 0.48, 0.58,
                spec.slots.callout,
                font_face=font_face, size_pt=12.5, color_hex=tokens["ink"], bold=True,
                valign=MSO_ANCHOR.MIDDLE, auto_shrink_min=MIN_BODY_PT,
            )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 6. Process Timeline (3~5 horizontal steps)
    if layout == "process_timeline":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        steps = spec.slots.steps[:5] or [
            TemplateStepItem(step=f"{i + 1:02d}", title=b[:16], detail=b) for i, b in enumerate(spec.slots.bullets[:5])
        ]
        if not steps:
            steps = [TemplateStepItem(step="01", title="步骤一", detail="请编辑流程内容")]
        n = len(steps)
        gap = 0.24
        step_w = (content_w - gap * (n - 1)) / n
        node_y = body_y + 0.55
        node_d = 0.68
        # Horizontal connector line behind nodes
        if n > 1:
            _add_rect(
                slide_obj,
                margin_x + step_w / 2.0,
                node_y + node_d / 2.0 - 0.03,
                content_w - step_w,
                0.06,
                fill_hex=tokens["border"],
            )
        card_top = node_y + node_d + 0.34
        card_h = min(3.1, max(1.8, slide_h_in - card_top - 0.72))
        for idx, st in enumerate(steps):
            sx = margin_x + idx * (step_w + gap)
            circle = slide_obj.shapes.add_shape(
                MSO_SHAPE.OVAL,
                Inches(sx + (step_w - node_d) / 2.0),
                Inches(node_y),
                Inches(node_d),
                Inches(node_d),
            )
            circle.fill.solid()
            circle.fill.fore_color.rgb = _rgb(tokens["main"] if idx % 2 == 0 else tokens["accent"])
            circle.line.fill.background()
            _add_text(
                slide_obj, sx + (step_w - node_d) / 2.0, node_y, node_d, node_d,
                st.step or f"{idx + 1:02d}",
                font_face=font_face, size_pt=16, color_hex=tokens["on_main"], bold=True,
                align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE,
            )
            _add_rect(slide_obj, sx, card_top, step_w, card_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.07)
            _add_text(
                slide_obj, sx + 0.2, card_top + 0.24, step_w - 0.4, 0.56,
                st.title,
                font_face=font_face, size_pt=15, color_hex=tokens["ink"], bold=True,
                align=PP_ALIGN.CENTER, auto_shrink_min=12.0,
            )
            if st.detail:
                _add_text(
                    slide_obj, sx + 0.2, card_top + 0.88, step_w - 0.4, card_h - 1.06,
                    st.detail,
                    font_face=font_face, size_pt=12.5, color_hex=tokens["muted"],
                    auto_shrink_min=MIN_BODY_PT, line_spacing=1.32,
                )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 7. Closing CTA
    if layout == "closing_cta":
        _set_bg(slide_obj, tokens["cover_bg"])
        _add_rect(slide_obj, 0, slide_h_in - 0.22, slide_w_in, 0.22, fill_hex=tokens["accent"])
        _add_text(
            slide_obj, margin_x, 1.05, content_w, 0.95,
            spec.header.title,
            font_face=font_face, size_pt=38, color_hex=tokens["on_cover"], bold=True,
            align=PP_ALIGN.CENTER, auto_shrink_min=MIN_COVER_TITLE_PT,
        )
        items = spec.slots.bullets[:3]
        if items:
            n = len(items)
            gap = 0.32
            cw = (content_w - gap * (n - 1)) / n
            cy = 2.65
            ch = 2.55
            for idx, txt in enumerate(items):
                cx = margin_x + idx * (cw + gap)
                _add_rect(
                    slide_obj, cx, cy, cw, ch,
                    fill_hex=_mix_hex(tokens["cover_bg"], "#FFFFFF", 0.09),
                    border_hex=_mix_hex(tokens["cover_bg"], "#FFFFFF", 0.20),
                    rounded=True, radius=0.07,
                )
                _add_text(
                    slide_obj, cx + 0.26, cy + 0.28, cw - 0.52, 0.5,
                    f"0{idx + 1}",
                    font_face=font_face, size_pt=20, color_hex=tokens["accent"], bold=True,
                )
                _add_text(
                    slide_obj, cx + 0.26, cy + 0.85, cw - 0.52, ch - 1.08,
                    txt,
                    font_face=font_face, size_pt=14, color_hex=tokens["on_cover"],
                    auto_shrink_min=MIN_BODY_PT, line_spacing=1.35,
                )
        if spec.footer_note or spec.header.subtitle:
            _add_text(
                slide_obj, margin_x, slide_h_in - 1.05, content_w, 0.48,
                spec.footer_note or spec.header.subtitle,
                font_face=font_face, size_pt=14,
                color_hex=_mix_hex(tokens["on_cover"], tokens["cover_bg"], 0.28),
                align=PP_ALIGN.CENTER,
            )
        return stats

    # 8. Multi-Layer System Architecture Stack (3~6 horizontal bands + module chips + optional side pillars)
    if layout == "architecture_stack":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        layers = spec.slots.layers[:6] or _bullets_to_arch_layers(spec.slots.bullets or ["核心业务层：应用模块 A + 应用模块 B"])
        pillars = [p.strip() for p in spec.slots.side_pillars[:2] if p.strip()]
        has_callout = bool(spec.slots.callout.strip())
        callout_reserve = 0.68 if has_callout else 0.0
        avail_h = max(2.2, slide_h_in - body_y - 0.78 - callout_reserve)

        pillar_w = 0.82
        pillar_gap = 0.16
        pillars_total_w = len(pillars) * (pillar_w + pillar_gap) if pillars else 0.0
        stack_w = content_w - pillars_total_w

        n_ly = max(1, len(layers))
        row_gap = 0.12 if n_ly <= 5 else 0.09
        row_h = max(0.54, (avail_h - row_gap * (n_ly - 1)) / n_ly)
        label_w = min(2.35, stack_w * 0.22)

        for li, ly in enumerate(layers):
            ry = body_y + 0.06 + li * (row_h + row_gap)
            hdr_fill = tokens["main"] if li % 2 == 0 else _mix_hex(tokens["main"], tokens["accent"], 0.45)
            _add_rect(slide_obj, margin_x, ry, label_w, row_h, fill_hex=hdr_fill, rounded=True, radius=0.10)
            lbl_txt = f"{ly.badge}  {ly.name}".strip() if ly.badge else (ly.name or f"层级 {li + 1}")
            _add_text(
                slide_obj,
                margin_x + 0.12,
                ry + 0.04,
                label_w - 0.24,
                row_h - 0.08,
                lbl_txt,
                font_face=font_face,
                size_pt=13.5,
                color_hex=tokens["on_main"],
                bold=True,
                align=PP_ALIGN.CENTER,
                valign=MSO_ANCHOR.MIDDLE,
                auto_shrink_min=MIN_BODY_PT,
            )

            band_x = margin_x + label_w + 0.14
            band_w = stack_w - label_w - 0.14
            _add_rect(
                slide_obj,
                band_x,
                ry,
                band_w,
                row_h,
                fill_hex=tokens["card"],
                border_hex=tokens["border"],
                rounded=True,
                radius=0.06,
            )

            mods = [m for m in ly.modules[:6] if m.strip()] or [ly.name or "核心模块"]
            n_m = len(mods)
            m_pad = 0.12
            m_gap = 0.12
            mod_w = max(0.8, (band_w - 2 * m_pad - m_gap * (n_m - 1)) / n_m)
            mod_h = max(0.34, row_h - 0.18)
            mod_fill = "#FFFFFF" if not tokens["dark"] else tokens["card_alt"]
            for mi, mod_txt in enumerate(mods):
                mx = band_x + m_pad + mi * (mod_w + m_gap)
                my = ry + (row_h - mod_h) / 2.0
                _add_rect(
                    slide_obj,
                    mx,
                    my,
                    mod_w,
                    mod_h,
                    fill_hex=mod_fill,
                    border_hex=tokens["border"],
                    rounded=True,
                    radius=0.10,
                )
                _add_text(
                    slide_obj,
                    mx + 0.08,
                    my + 0.03,
                    mod_w - 0.16,
                    mod_h - 0.06,
                    mod_txt,
                    font_face=font_face,
                    size_pt=12.0,
                    color_hex=tokens["ink"],
                    bold=True,
                    align=PP_ALIGN.CENTER,
                    valign=MSO_ANCHOR.MIDDLE,
                    auto_shrink_min=MIN_BODY_PT,
                )

        # Optional right-hand vertical governance/security pillars
        stack_total_h = n_ly * row_h + (n_ly - 1) * row_gap
        for pi, p_txt in enumerate(pillars):
            px = margin_x + stack_w + pillar_gap + pi * (pillar_w + pillar_gap)
            py = body_y + 0.06
            _add_rect(
                slide_obj,
                px,
                py,
                pillar_w,
                stack_total_h,
                fill_hex=tokens["subtle_main"],
                border_hex=tokens["accent"],
                rounded=True,
                radius=0.08,
            )
            stacked_chars = "\n".join(list(p_txt[:10])) if len(p_txt) <= 10 else p_txt
            _add_text(
                slide_obj,
                px + 0.08,
                py + 0.14,
                pillar_w - 0.16,
                stack_total_h - 0.28,
                stacked_chars,
                font_face=font_face,
                size_pt=12.0,
                color_hex=tokens["main"] if not tokens["dark"] else tokens["ink"],
                bold=True,
                align=PP_ALIGN.CENTER,
                valign=MSO_ANCHOR.MIDDLE,
                auto_shrink_min=MIN_BODY_PT,
                line_spacing=1.1,
            )

        if has_callout:
            cy = body_y + 0.06 + stack_total_h + 0.16
            _add_rect(slide_obj, margin_x, cy, content_w, 0.50, fill_hex=tokens["subtle_main"], rounded=True, radius=0.14)
            _add_text(
                slide_obj,
                margin_x + 0.22,
                cy,
                content_w - 0.44,
                0.50,
                spec.slots.callout,
                font_face=font_face,
                size_pt=12.0,
                color_hex=tokens["ink"],
                bold=True,
                valign=MSO_ANCHOR.MIDDLE,
                auto_shrink_min=MIN_BODY_PT,
            )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 9. Real System / Dashboard Screenshot Showcase Mockup Frame + Highlight Callouts
    if layout == "screenshot_showcase":
        body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
        avail_h = max(2.4, slide_h_in - body_y - 0.80)
        gap = 0.36
        frame_w = content_w * 0.61
        notes_w = content_w - frame_w - gap
        frame_x = margin_x
        frame_y = body_y + 0.08
        notes_x = frame_x + frame_w + gap

        # Sleek dark command-screen / browser window chrome
        _add_rect(slide_obj, frame_x, frame_y, frame_w, avail_h, fill_hex="#0F172A", border_hex="#334155", border_pt=1.0, rounded=True, radius=0.04)
        bar_h = 0.34
        _add_rect(slide_obj, frame_x, frame_y, frame_w, bar_h, fill_hex="#1E293B", rounded=False)
        for di, dot_hex in enumerate(("#EF4444", "#F59E0B", "#10B981")):
            dot = slide_obj.shapes.add_shape(
                MSO_SHAPE.OVAL,
                Inches(frame_x + 0.16 + di * 0.18),
                Inches(frame_y + 0.11),
                Inches(0.11),
                Inches(0.11),
            )
            dot.fill.solid()
            dot.fill.fore_color.rgb = _rgb(dot_hex)
            dot.line.fill.background()
        _add_text(
            slide_obj,
            frame_x + 0.78,
            frame_y + 0.03,
            frame_w - 1.0,
            bar_h - 0.06,
            spec.header.kicker or "LIVE SYSTEM INTERFACE",
            font_face=font_face,
            size_pt=11.0,
            color_hex="#94A3B8",
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
        )

        vp_x = frame_x + 0.14
        vp_y = frame_y + bar_h + 0.12
        vp_w = frame_w - 0.28
        vp_h = avail_h - bar_h - 0.24

        loaded_shots: list[tuple[bytes, int, int, str]] = []
        for sc in spec.slots.screenshots[:4]:
            info = _try_load_valid_image(sc.asset_path)
            if info:
                loaded_shots.append((info[0], info[1], info[2], sc.caption))
        if not loaded_shots and spec.slots.illustration.enabled:
            info = _try_load_valid_image(spec.slots.illustration.asset_path)
            if info:
                loaded_shots.append((info[0], info[1], info[2], ""))

        if loaded_shots:
            stats["has_illustration"] = True
            if len(loaded_shots) == 1:
                raw, iw, ih, _ = loaded_shots[0]
                _place_image_contain(slide_obj, raw, iw, ih, vp_x, vp_y, vp_w, vp_h)
            else:
                cols = 2
                rows = 1 if len(loaded_shots) == 2 else 2
                cell_gap = 0.12
                cw = (vp_w - cell_gap * (cols - 1)) / cols
                ch = (vp_h - cell_gap * (rows - 1)) / rows
                for si, (raw, iw, ih, _) in enumerate(loaded_shots[:4]):
                    ci = si % cols
                    ri = si // cols
                    cx = vp_x + ci * (cw + cell_gap)
                    cy = vp_y + ri * (ch + cell_gap)
                    _add_rect(slide_obj, cx, cy, cw, ch, fill_hex="#1E293B", rounded=True, radius=0.05)
                    _place_image_contain(slide_obj, raw, iw, ih, cx + 0.05, cy + 0.05, cw - 0.10, ch - 0.10)
        else:
            _add_rect(slide_obj, vp_x, vp_y, vp_w, vp_h, fill_hex="#1E293B", border_hex="#334155", rounded=True, radius=0.04)
            _add_text(
                slide_obj,
                vp_x + 0.3,
                vp_y + 0.3,
                vp_w - 0.6,
                vp_h - 0.6,
                "真实系统界面 / 监控大屏样机槽位\n（上传截图后 100% 原分辨率无损直嵌）",
                font_face=font_face,
                size_pt=13.0,
                color_hex="#94A3B8",
                bold=True,
                align=PP_ALIGN.CENTER,
                valign=MSO_ANCHOR.MIDDLE,
            )

        highlights = spec.slots.bullets[:4] or [
            f"{c.label}：{c.detail}".strip("：") for c in spec.slots.cards[:4]
        ] or ["请补充本界面对应的业务亮点与操作价值"]
        nh = len(highlights)
        h_gap = 0.16
        card_h = min(1.22, max(0.62, (avail_h - h_gap * (nh - 1)) / nh))
        for hi, h_txt in enumerate(highlights):
            hy = frame_y + hi * (card_h + h_gap)
            _add_rect(slide_obj, notes_x, hy, notes_w, card_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.08)
            _add_rect(slide_obj, notes_x, hy + 0.14, 0.08, card_h - 0.28, fill_hex=tokens["accent"] if hi == 0 else tokens["main"])
            _add_text(
                slide_obj,
                notes_x + 0.24,
                hy + 0.06,
                notes_w - 0.38,
                card_h - 0.12,
                h_txt,
                font_face=font_face,
                size_pt=13.5,
                color_hex=tokens["ink"],
                valign=MSO_ANCHOR.MIDDLE,
                auto_shrink_min=MIN_BODY_PT,
                line_spacing=1.25,
            )
        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 10. Parametric Consulting Relationship Diagram (SVG -> 100% Native Editable PowerPoint Vector Shapes)
    if spec.layout_id == "smart_diagram":
        body_y = _render_standard_header(
            slide_obj,
            spec,
            tokens,
            font_face=font_face,
            w_in=slide_w_in,
            margin_x=margin_x,
        )
        avail_h = slide_h_in - body_y - 0.78
        has_callout = bool(spec.slots.callout.strip())
        diag_h_in = max(2.8, avail_h - (0.56 if has_callout else 0.06))
        diag_spec = _ensure_diagram_spec(spec)

        sx = 1920.0 / slide_w_in
        sy = 1080.0 / slide_h_in
        svg_str = render_diagram_svg(
            diag_spec,
            palette=palette,
            viewport=(
                margin_x * sx,
                (body_y + 0.04) * sy,
                content_w * sx,
                diag_h_in * sy,
            ),
            full_slide_viewbox=True,
            slide_vb_size=(1920.0, 1080.0),
        )
        svg_stats = add_svg_as_native_pptx_shapes(
            slide_obj,
            svg_str,
            slide_w_in=slide_w_in,
            slide_h_in=slide_h_in,
            font_face=font_face,
        )
        stats["diagram_shapes"] = svg_stats.get("shapes", 0) + svg_stats.get("lines", 0) + svg_stats.get("textboxes", 0)

        if has_callout:
            cy = body_y + diag_h_in + 0.14
            _add_rect(slide_obj, margin_x, cy, content_w, 0.42, fill_hex=tokens["subtle_main"], rounded=True, radius=0.06)
            _add_text(
                slide_obj,
                margin_x + 0.22,
                cy + 0.03,
                content_w - 0.44,
                0.36,
                spec.slots.callout,
                font_face=font_face,
                size_pt=12.5,
                color_hex=tokens["ink"],
                bold=True,
                valign=MSO_ANCHOR.MIDDLE,
                auto_shrink_min=MIN_BODY_PT,
            )

        _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
        return stats

    # 11. Split Media + Text (gracefully collapses to full-width cards when no image!)
    body_y = _render_standard_header(slide_obj, spec, tokens, font_face=font_face, w_in=slide_w_in, margin_x=margin_x)
    img_info = _try_load_valid_image(spec.slots.illustration.asset_path) if spec.slots.illustration.enabled else None
    avail_h = slide_h_in - body_y - 0.78
    bullets = spec.slots.bullets[:6]
    if not bullets and spec.slots.cards:
        bullets = [f"{c.label}：{c.detail}".strip("：") for c in spec.slots.cards[:6]]

    if img_info:
        gap = 0.42
        media_w = content_w * 0.44
        text_w = content_w - media_w - gap
        if spec.slots.illustration.placement == "left":
            media_x, text_x = margin_x, margin_x + media_w + gap
        else:
            text_x, media_x = margin_x, margin_x + text_w + gap
        _add_rect(slide_obj, media_x, body_y + 0.08, media_w, avail_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.05)
        _place_image_contain(slide_obj, img_info[0], img_info[1], img_info[2], media_x + 0.16, body_y + 0.24, media_w - 0.32, avail_h - 0.32)
        stats["has_illustration"] = True
    else:
        text_x, text_w = margin_x, content_w

    n_b = max(1, len(bullets))
    b_gap = 0.18
    row_h = min(1.12, max(0.56, (avail_h - b_gap * (n_b - 1)) / n_b))
    for i, b in enumerate(bullets or ["请编辑本页要点内容"]):
        by = body_y + 0.08 + i * (row_h + b_gap)
        _add_rect(slide_obj, text_x, by, text_w, row_h, fill_hex=tokens["card"], border_hex=tokens["border"], rounded=True, radius=0.08)
        _add_rect(slide_obj, text_x, by + 0.14, 0.08, row_h - 0.28, fill_hex=tokens["main"] if i % 2 == 0 else tokens["accent"])
        _add_text(
            slide_obj, text_x + 0.28, by + 0.06, text_w - 0.46, row_h - 0.12,
            b,
            font_face=font_face, size_pt=14.5, color_hex=tokens["ink"],
            valign=MSO_ANCHOR.MIDDLE, auto_shrink_min=MIN_BODY_PT, line_spacing=1.25,
        )
    _render_footer(slide_obj, spec.footer_note, tokens, font_face=font_face, w_in=slide_w_in, h_in=slide_h_in, margin_x=margin_x, page_num=page_num)
    return stats


def _prepare_presentation_canvas(
    options: DeckOptions,
    *,
    title: str,
    master_pptx_path: Optional[str] = None,
) -> tuple[Any, Any, float, float, bool]:
    """Create a fresh Presentation OR load a corporate `.pptx` master template cleanly."""
    if master_pptx_path:
        mp = Path(master_pptx_path)
        if mp.is_file():
            try:
                prs = Presentation(str(mp))
                # Strip any sample/demo slides bundled in the corporate template while preserving Slide Masters
                sld_id_lst = prs.slides._sldIdLst
                for sld_id in list(sld_id_lst):
                    r_id = sld_id.rId
                    sld_id_lst.remove(sld_id)
                    prs.part.drop_rel(r_id)
                w_in = float(prs.slide_width.inches) if prs.slide_width else 13.333
                h_in = float(prs.slide_height.inches) if prs.slide_height else 7.5
                best_layout = min(
                    prs.slide_layouts,
                    key=lambda ly: (
                        len(ly.placeholders),
                        0 if ("blank" in (ly.name or "").lower() or "空白" in (ly.name or "")) else 1,
                    ),
                )
                prs.core_properties.title = title
                return prs, best_layout, w_in, h_in, True
            except Exception as exc:
                logger.warning("Corporate master PPTX fallback to default blank (%s): %s", mp, exc)

    w_in, h_in = slide_dimensions_inches(options.aspect_ratio)
    prs = Presentation()
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title
    return prs, prs.slide_layouts[6], w_in, h_in, False


def export_template_deck_pptx(
    slides: Sequence[SlideCard],
    output_path: Path,
    *,
    options: DeckOptions,
    title: str = "Gemini PPT Studio",
    font_face: Optional[str] = None,
    specs_override: Optional[dict[str, TemplateSlideSpec]] = None,
    master_pptx_path: Optional[str] = None,
) -> Path:
    """Export an entire deck using the deterministic Hybrid Template Engine (100% native PPTX)."""
    face = font_face or ("Arial" if options.language == "en" else "微软雅黑")
    palette = options.color_palette
    prs, target_layout, w_in, h_in, using_master = _prepare_presentation_canvas(
        options, title=title, master_pptx_path=master_pptx_path
    )

    notes_list: list[str] = []
    for idx, slide in enumerate(slides):
        slide_obj = prs.slides.add_slide(target_layout)
        if using_master:
            # Remove empty layout placeholder boxes ("Click to add title") while keeping Master artwork/header/footer
            for ph in list(slide_obj.placeholders):
                el = ph._element
                if el.getparent() is not None:
                    el.getparent().remove(el)
        # Preserve already-generated 2.5D Hybrid RGBA slides natively when user hasn't overridden template_spec!
        if (
            not (specs_override and slide.id in specs_override)
            and not slide.template_spec
            and isinstance(slide.hybrid_spec, dict)
            and slide.hybrid_spec
        ):
            from .hybrid_composer import add_hybrid_slide_to_pptx

            add_hybrid_slide_to_pptx(
                slide_obj,
                slide.hybrid_spec,
                palette=palette,
                slide_w_in=w_in,
                slide_h_in=h_in,
                font_face=face,
            )
            notes_list.append(slide.speaker_notes or "")
            continue

        if specs_override and slide.id in specs_override:
            spec = specs_override[slide.id]
        elif slide.template_spec:
            spec = TemplateSlideSpec.model_validate(slide.template_spec)
        else:
            spec = infer_template_spec_from_slide(slide, page_index=idx)

        render_template_slide_to_pptx(
            slide_obj,
            spec,
            palette=palette,
            font_face=face,
            slide_w_in=w_in,
            slide_h_in=h_in,
            page_num=None if spec.layout_id in ("cover_hero", "section_divider", "closing_cta") else idx + 1,
            preserve_master_bg=using_master,
        )
        notes_list.append(spec.speaker_notes or slide.speaker_notes or "")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    if any(n.strip() for n in notes_list):
        inject_speaker_notes_to_pptx(output_path, notes_list)
    return output_path
