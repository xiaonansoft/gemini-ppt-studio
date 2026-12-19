"""Native-Restyle Editable PPTX pipeline (GitHub best-practice style).

Philosophy (aligned with open-source `ppt-master` / `pptx-basics` consensus):
  "A file that cannot be edited element-by-element in PowerPoint is not a PPT."

This module turns a deck's *text* content (title + body + layout hint) into a
**100% native PowerPoint deck** (real DrawingML AutoShapes, rounded cards,
connectors/arrows and editable TextBoxes) instead of baking pages into images
and then faking editability via OCR + text-erasure patches.

Pipeline:
  1. For every page, build a strict SVG-engineering prompt from the page text
     (never from a raster screenshot), ask the LLM for a clean 1920x1080 SVG.
  2. Validate (XML parse) + pre-process the SVG to guard against known
     SVG->PPTX compiler quirks (inline multi-color <tspan> runs that look like
     multi-line paragraphs). Invalid output is never cached; provider is retried.
  3. Compile the SVG into native OOXML shapes using `svg_to_pptx`
     (shapes / connectors / freeforms / native textboxes — zero bitmap).
     If generation/compilation fails, degrade to a native "title + bullets" page.
  4. Place the deck's *master/brand background* (optional) as a single clean
     bottom picture (brand lines / corner marks / logo), never text.
  5. Post-process: speaker notes.
  6. Return an audit report (slide count, textbox count, overflow, missing notes,
     tiny fonts, fallback pages).
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.util import Inches, Pt

from .export_pptx import slide_dimensions_inches
from .notes_exporter import inject_speaker_notes_to_pptx
from .schemas import DeckOptions, PageRole, SlideCard  # noqa: F401  (PageRole kept for API compat)
from .security import parse_safe_xml, sanitize_svg
from .svg_to_pptx import add_svg_as_native_pptx_shapes

logger = logging.getLogger(__name__)

PROMPT_VERSION = "v3"

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

# ---------------------------------------------------------------------------
# Layout guide table (common consulting layouts -> layout hint for the LLM)
# ---------------------------------------------------------------------------

LAYOUT_HINT_MAP: dict[str, str] = {
    "cover-hero": "封面：大标题 2 行 + 总纲横条 + 底部 4 个等宽价值卡，主标题大而醒目，留白多。",
    "split-kpi-flow": "左侧一张 KPI 卡（大数字+标签），右侧流程/结构卡片区。",
    "split-baseline-grid4": "左侧基线说明，右侧 2x2 四个痛点卡片。",
    "four-pillar-kpi": "四个并列支柱卡片（编号/标题/要点/指标）。",
    "process-flow-5": "横向 5 个节点流程，节点圆角块 + 箭头连线。",
    "hero-ui-split": "左侧 3 张纵向感知卡，右侧大屏式判读卡。",
    "layered-architecture-3": "自下而上三层（或多层）架构横条，每层一个宽带，箭头向上。",
    "tree-and-network": "树+网结构：中心节点向左右分支连线。",
    "governance-pipeline-recipe": "四阶段横向流水线（步骤条）。",
    "model-stack-calibration": "模型堆栈：机理规则→专精小模型→行业大模型三层。",
    "knowledge-skills-security": "知识技能 + 安全防护双栏布局。",
    "hub-four-terminals": "中心中枢 + 四席终端 2x2 卡片。",
    "value-table-formula": "价值清单表格 + 公式/说明。",
    "three-pillars-roadmap": "三阶段时间轴路线图。",
    "validation-matrix-gantt": "验证矩阵 + 甘特/时间表。",
    "three-steps-closing": "结束页：3 步推进 + 结语，留白大。",
}

DEFAULT_LAYOUT_TAG = "split-kpi-flow"
DEFAULT_LAYOUT_HINT = "左右均衡布局；每页一个清晰视觉焦点，卡片圆角统一，字号层级分明。"

# Keyword -> layout tag. Order matters (first match wins). Title is checked before content.
_LAYOUT_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("路线图", "路线", "roadmap", "三阶段", "分阶段"), "three-pillars-roadmap"),
    (("甘特", "里程碑", "验证矩阵", "排期", "时间表", "gantt"), "validation-matrix-gantt"),
    (("架构", "分层", "层级", "技术栈", "architecture"), "layered-architecture-3"),
    (("模型", "大模型", "小模型", "校准", "机理"), "model-stack-calibration"),
    (("治理", "流水线", "pipeline", "配方"), "governance-pipeline-recipe"),
    (("流程", "步骤", "环节", "工序", "process", "flow"), "process-flow-5"),
    (("知识", "技能", "安全", "防护"), "knowledge-skills-security"),
    (("中枢", "终端", "坐席", "席位", "hub"), "hub-four-terminals"),
    (("树", "网络", "图谱", "拓扑", "network"), "tree-and-network"),
    (("价值", "收益", "公式", "roi", "效益", "测算"), "value-table-formula"),
    (("痛点", "现状", "基线", "挑战", "问题"), "split-baseline-grid4"),
    (("支柱", "四大", "能力", "pillar"), "four-pillar-kpi"),
    (("感知", "大屏", "界面", "驾驶舱", "ui", "看板"), "hero-ui-split"),
    (("kpi", "指标", "成效"), "split-kpi-flow"),
]

# ---------------------------------------------------------------------------
# Coordinate spec (single source of truth for prompt + fallback layout)
# ---------------------------------------------------------------------------

NATIVE_SPEC: dict[str, Any] = {
    "canvas_w": 1920,
    "canvas_h": 1080,
    "canvas_fill": "#FFFFFF",
    "x_min": 72,
    "x_max": 1848,
    "title_font_px": 42,
    "subtitle_font_px": 22,
    "title_block_h": 70,  # title baseline -> first body element gap
    "with_bg": {"title_y": 232, "content_top": 190, "content_bottom": 880},
    "no_bg": {"title_y": 110, "content_top": 130, "content_bottom": 1000},
}


def _spec_for(has_brand_background: bool) -> dict[str, int]:
    base = NATIVE_SPEC["with_bg"] if has_brand_background else NATIVE_SPEC["no_bg"]
    title_y = int(base["title_y"])
    body_top = max(int(base["content_top"]), title_y + int(NATIVE_SPEC["title_block_h"]))
    return {
        "title_y": title_y,
        "subtitle_y": title_y + 40,
        "content_top": int(base["content_top"]),
        "content_bottom": int(base["content_bottom"]),
        "body_top": body_top,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clean_markdown(text: str) -> str:
    return (text or "").replace("**", "").replace("`", "").strip()


def _is_dark_hex(hex_color: str) -> bool:
    c = (hex_color or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) < 6:
        return False
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return False
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return lum < 0.35


def _resolve_palette(options: DeckOptions) -> dict[str, str]:
    cp = getattr(options, "color_palette", None)
    main = getattr(cp, "main", None) or "#0060B0"
    accent = getattr(cp, "accent", None) or "#B86B28"
    secondary = getattr(cp, "secondary", None) or NATIVE_SPEC["canvas_fill"]
    if _is_dark_hex(secondary):
        return {
            "main": main,
            "accent": accent,
            "deep": main,
            "pale": "#1E293B",
            "card": "#162032",
            "text": "#F8FAFC",
            "muted": "#CBD5E1",
            "canvas": secondary,
        }
    return {
        "main": main,
        "accent": accent,
        "deep": "#0B2D5C",
        "pale": "#F0F6FC",
        "card": "#F5F7FA",
        "text": "#1F2937",
        "muted": "#64748B",
        "canvas": secondary if secondary.startswith("#") else NATIVE_SPEC["canvas_fill"],
    }


def _role_str(page_role: Any) -> str:
    if page_role is None:
        return ""
    return str(getattr(page_role, "value", page_role) or "")


def _slide_text(slide: Any, attr: str) -> str:
    return str(getattr(slide, attr, "") or "")


def infer_layout_tag(slide: Any) -> str:
    """Infer a LAYOUT_HINT_MAP key from title/content/page_role keywords.

    NOTE: `layer_plan.recommended_mode` is a rendering mode, not a layout, and is
    intentionally ignored here.
    """
    role = _role_str(getattr(slide, "page_role", None))
    if "封面" in role or role.lower() == "cover":
        return "cover-hero"
    if "结束" in role or role.lower() in ("closing", "end"):
        return "three-steps-closing"

    title = _slide_text(slide, "title").lower()
    content = _slide_text(slide, "content").lower()
    for haystack in (title, content):
        if not haystack:
            continue
        for keywords, tag in _LAYOUT_KEYWORDS:
            if any(k in haystack for k in keywords):
                return tag
    return DEFAULT_LAYOUT_TAG


def native_cache_key(
    slide: Any,
    options: DeckOptions,
    has_brand_bg: bool,
    layout: str,
    aspect: Any,
) -> str:
    """Content-addressed cache key for a native SVG (sha256, 16 hex chars)."""
    payload = {
        "title": _slide_text(slide, "title"),
        "content": _slide_text(slide, "content"),
        "layout": layout or "",
        "palette": _resolve_palette(options),
        "has_brand_bg": bool(has_brand_bg),
        "aspect": str(getattr(aspect, "value", aspect)),
        "language": str(getattr(getattr(options, "language", ""), "value", getattr(options, "language", ""))),
        "prompt_version": PROMPT_VERSION,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Prompt engineering
# ---------------------------------------------------------------------------


def build_native_svg_prompt(
    *,
    title: str,
    content: str,
    page_role: Optional[str],
    layout: str,
    options: DeckOptions,
    style_hint: str = "",
    has_brand_background: bool = False,
) -> str:
    """Assemble a strict SVG-engineering prompt for a single native page."""
    pal = _resolve_palette(options)
    layout_key = (layout or "").strip()
    role = _role_str(page_role)
    if not layout_key:
        if "封面" in role:
            layout_key = "cover-hero"
        elif "结束" in role:
            layout_key = "three-steps-closing"
    guide = LAYOUT_HINT_MAP.get(layout_key, DEFAULT_LAYOUT_HINT)

    W, H = NATIVE_SPEC["canvas_w"], NATIVE_SPEC["canvas_h"]
    x_min, x_max = NATIVE_SPEC["x_min"], NATIVE_SPEC["x_max"]
    canvas = pal["canvas"]
    sp = _spec_for(has_brand_background)

    if has_brand_background:
        bg_rule = (
            f"画布 {W}x{H}，最终底色为 {canvas}（由企业母版底图提供）。"
            "这张 SVG 会叠加在母版底图之上：绝对不要画整页背景矩形；"
            "不要画顶部蓝线、右上角装饰块、左下角口号、右下角 Logo（这些都在底图里）。"
            f"所有元素必须位于 y∈[{sp['content_top']},{sp['content_bottom']}] 内"
            "（上方留给母版顶线，下方留给口号与 Logo）。"
        )
    else:
        bg_rule = (
            f"画布 {W}x{H}，第一个元素必须是 "
            f"<rect x=\"0\" y=\"0\" width=\"{W}\" height=\"{H}\" fill=\"{canvas}\"/>。"
            f"除底色外所有元素必须位于 y∈[{sp['title_y'] - NATIVE_SPEC['title_font_px']},"
            f"{sp['content_bottom']}] 内。"
        )

    rules = [
        bg_rule,
        f"水平安全区：所有元素 x∈[{x_min},{x_max}]。",
        (
            f"标题：x={x_min}，基线 y={sp['title_y']}，字号 {NATIVE_SPEC['title_font_px']}px 粗体 `{pal['deep']}`。"
            f"如有结论副标题：基线 y={sp['subtitle_y']}，{NATIVE_SPEC['subtitle_font_px']}px `{pal['muted']}`。"
        ),
        f"正文/卡片区：y∈[{sp['body_top']},{sp['content_bottom']}]，不得与标题区重叠。",
        (
            f"配色：主色 `{pal['main']}`，深蓝 `{pal['deep']}`，极浅蓝 `{pal['pale']}`，卡片底 `{pal['card']}`，"
            f"强调 `{pal['accent']}`（少量），正文 `{pal['text']}`，次要 `{pal['muted']}`，画布固定 `{canvas}`。"
            "整体白底蓝主色，克制专业，无发光、无花哨渐变。"
        ),
        f"版式：{guide}",
        (
            "所有文字放进 `<text>`/`<tspan>`，`font-family=\"Microsoft YaHei, 微软雅黑, sans-serif\"`，不要斜体。"
            "**禁止在同一行用多个不同颜色的 `<tspan>` 做彩色混排**（会导致 PPT 编译错位）；"
            "如需强调某几个字，可给它单独一个 `<text>` 或用 font-weight 加粗。"
        ),
        "严禁文字重叠、溢出卡片、乱码；不得出现 markdown 符号（`#`、`**`、`` ` ``、`-`）。",
        "不要复杂 path 插画/emoji；尽量用 rect/line/circle/简单几何与箭头。",
        "只基于下方“页面正文”内容，不要编造新的数字或事实。",
        "不要画页码。",
    ]
    rules_text = "\n".join(f"{i}. {r}" for i, r in enumerate(rules, start=1))

    content_rule = _clean_markdown(content)
    style_block = f"\n【品牌/视觉补充】\n{style_hint.strip()}\n" if style_hint and style_hint.strip() else ""

    return f"""你是资深 PPT 视觉设计师 + SVG 工程师。请只输出一个完整 <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">...</svg>，不要 markdown 围栏、不要解释。

【硬性规格】
{rules_text}

【页面标题】
{(title or '').strip()}

【页面正文】
{content_rule}
{style_block}"""


# ---------------------------------------------------------------------------
# SVG pre-flight normalisation & validation
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _parse_style(style: Optional[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for decl in (style or "").split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k:
                out[k] = v
    return out


def _fill_of(el: ET.Element) -> Optional[str]:
    style = _parse_style(el.get("style"))
    return style.get("fill") or el.get("fill")


def _non_fill_signature(el: ET.Element) -> tuple:
    attrs = {
        _local(k): v for k, v in el.attrib.items() if _local(k) not in ("fill", "style")
    }
    style = {k: v for k, v in _parse_style(el.get("style")).items() if k != "fill"}
    merged = {**attrs, **{f"style:{k}": v for k, v in style.items()}}
    return tuple(sorted(merged.items()))


_COORD_ATTRS = ("x", "y", "dy", "dx", "rotate")


def _try_flatten_text(text_el: ET.Element) -> None:
    tspans = [c for c in list(text_el) if _local(c.tag) == "tspan"]
    if not tspans or len(tspans) != len(list(text_el)):
        return
    if any(_local(k) in _COORD_ATTRS for t in tspans for k in t.attrib):
        return
    if any(len(list(t)) for t in tspans):  # nested runs -> leave untouched
        return
    signatures = {_non_fill_signature(t) for t in tspans}
    if len(signatures) != 1:
        # font-weight / font-size / other differences -> keep runs
        return
    common = next(iter(signatures))
    if common:
        # tspans share non-fill styling (e.g. all bold). Only hoist if there is
        # no plain parent text that would be restyled.
        outside = (text_el.text or "") + "".join(t.tail or "" for t in tspans)
        if outside.strip():
            return
        for k, v in common:
            if k.startswith("style:"):
                style = _parse_style(text_el.get("style"))
                style[k[len("style:"):]] = v
                text_el.set("style", ";".join(f"{sk}:{sv}" for sk, sv in style.items()))
            else:
                text_el.set(k, v)

    merged = "".join(text_el.itertext())
    if _fill_of(text_el) is None:
        first_fill = next((f for f in (_fill_of(t) for t in tspans) if f), None)
        if first_fill:
            text_el.set("fill", first_fill)
    for t in tspans:
        text_el.remove(t)
    text_el.text = merged


def normalize_svg_for_pptx(svg_text: str) -> str:
    """Flatten inline `<tspan>` runs that differ only in `fill` (which the PPTX
    compiler treats as multi-line paragraphs). Runs carrying font-weight /
    font-size differences are preserved. Returns cleaned SVG XML text."""
    if not svg_text or "<svg" not in svg_text.lower():
        return svg_text
    try:
        root = parse_safe_xml(sanitize_svg(svg_text.strip()))
    except (ET.ParseError, ValueError) as exc:
        logger.warning("normalize_svg_for_pptx: SVG parse failed: %s", exc)
        return svg_text

    def _walk(el: ET.Element) -> None:
        for child in list(el):
            if _local(child.tag) == "text":
                _try_flatten_text(child)
            else:
                _walk(child)

    _walk(root)
    return ET.tostring(root, encoding="unicode")


_FENCE_RE = re.compile(r"```(?:svg|xml)?", re.I)


def _extract_svg(raw: str) -> Optional[str]:
    if not raw:
        return None
    text = _FENCE_RE.sub("", raw)
    lower = text.lower()
    start = lower.find("<svg")
    end = lower.rfind("</svg>")
    if start < 0 or end < 0 or end <= start:
        return None
    return text[start:end + len("</svg>")].strip()


def validate_svg(raw: Optional[str]) -> Optional[str]:
    """Extract, sanitise, parse and normalise an SVG. Returns normalised SVG or None if invalid."""
    extracted = _extract_svg(raw or "")
    if not extracted:
        return None
    try:
        cleaned = sanitize_svg(extracted)
        root = parse_safe_xml(cleaned)
    except (ET.ParseError, ValueError) as exc:
        logger.warning("invalid SVG (parse/safety error): %s", exc)
        return None
    if _local(root.tag) != "svg":
        logger.warning("invalid SVG: root element is <%s>", _local(root.tag))
        return None
    normalized = normalize_svg_for_pptx(cleaned)
    try:
        parse_safe_xml(normalized)
    except (ET.ParseError, ValueError) as exc:
        logger.warning("normalised SVG failed to re-parse: %s", exc)
        return None
    return normalized


# ---------------------------------------------------------------------------
# Audit / read-back validation
# ---------------------------------------------------------------------------

TINY_FONT_PT = 8.0


@dataclass
class PptxAudit:
    slide_count: int = 0
    native_shape_total: int = 0
    textbox_total: int = 0
    picture_total: int = 0
    notes_present: int = 0
    notes_expected: int = 0
    out_of_bounds_shapes: list[str] = field(default_factory=list)
    tiny_font_warnings: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def ok(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok(),
            "slide_count": self.slide_count,
            "native_shape_total": self.native_shape_total,
            "textbox_total": self.textbox_total,
            "picture_total": self.picture_total,
            "notes_present": self.notes_present,
            "notes_expected": self.notes_expected,
            "out_of_bounds_shapes": self.out_of_bounds_shapes[:12],
            "tiny_font_warnings": self.tiny_font_warnings[:12],
            "warnings": self.warnings,
            "issues": self.issues,
        }


def _shape_type(sh: Any) -> Any:
    try:
        return sh.shape_type
    except Exception:
        return None


def _iter_leaf_shapes(shapes: Any) -> Iterator[Any]:
    """Yield all non-group shapes, recursing into GroupShape.shapes."""
    for sh in shapes:
        if _shape_type(sh) == MSO_SHAPE_TYPE.GROUP:
            try:
                yield from _iter_leaf_shapes(sh.shapes)
            except Exception as exc:
                logger.debug("cannot iterate group shape %s: %s", getattr(sh, "name", "?"), exc)
            continue
        yield sh


def _slide_has_notes(slide: Any) -> bool:
    try:
        if slide.has_notes_slide:
            return bool((slide.notes_slide.notes_text_frame.text or "").strip())
    except Exception as exc:
        logger.debug("notes read failed: %s", exc)
    return False


def audit_native_pptx(
    pptx_path: Path,
    *,
    expected_slides: Optional[int] = None,
    expected_notes: Optional[int] = None,
    min_textboxes_per_slide: int = 3,
    poster_slides: Optional[Sequence[int]] = None,
    background_slides: Optional[Sequence[int]] = None,
) -> PptxAudit:
    """Read a generated PPTX back and verify it is truly native & structurally sound.

    `background_slides` lists 1-based slide indices carrying an intentional
    full-bleed brand background picture (not counted as "full page image").
    """
    audit = PptxAudit()
    try:
        prs = Presentation(str(pptx_path))
    except Exception as exc:
        audit.issues.append(f"无法打开 PPTX：{exc}")
        return audit

    audit.slide_count = len(prs.slides)
    if expected_slides is not None and audit.slide_count != expected_slides:
        audit.issues.append(f"页数不符：期望 {expected_slides}，实际 {audit.slide_count}")

    slide_w = prs.slide_width
    slide_h = prs.slide_height
    tolerance = Inches(0.05)

    poster_set = {int(x) for x in (poster_slides or [])}
    bg_set = {int(x) for x in (background_slides or [])}

    for idx, slide in enumerate(prs.slides, start=1):
        pic_full = 0
        pics = 0
        textboxes = 0
        shapes = 0

        # top-level bounds + full-bleed picture detection (slide coordinate space)
        for sh in slide.shapes:
            try:
                if sh.left is None or sh.top is None:
                    continue
                is_full = (
                    abs(sh.left) <= tolerance
                    and abs(sh.top) <= tolerance
                    and abs(sh.width - slide_w) <= tolerance
                    and abs(sh.height - slide_h) <= tolerance
                )
                if is_full and _shape_type(sh) == MSO_SHAPE_TYPE.PICTURE:
                    pic_full += 1
                if (
                    sh.left < -tolerance * 4
                    or sh.top < -tolerance * 4
                    or sh.left + sh.width > slide_w + tolerance * 4
                    or sh.top + sh.height > slide_h + tolerance * 4
                ):
                    audit.out_of_bounds_shapes.append(f"P{idx}:{getattr(sh, 'name', 'shape')}")
            except Exception as exc:
                logger.debug("bounds check failed on P%s: %s", idx, exc)

        # recursive counting (groups included)
        for sh in _iter_leaf_shapes(slide.shapes):
            if _shape_type(sh) == MSO_SHAPE_TYPE.PICTURE:
                pics += 1
            else:
                shapes += 1
            try:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    textboxes += 1
                    for para in sh.text_frame.paragraphs:
                        for run in para.runs:
                            size = run.font.size
                            if size is not None and size.pt < TINY_FONT_PT and run.text.strip():
                                audit.tiny_font_warnings.append(
                                    f"P{idx}:{getattr(sh, 'name', 'shape')} {size.pt:.1f}pt「{run.text.strip()[:12]}」"
                                )
            except Exception as exc:
                logger.debug("text inspect failed on P%s: %s", idx, exc)

        audit.native_shape_total += shapes
        audit.textbox_total += textboxes
        audit.picture_total += pics

        if _slide_has_notes(slide):
            audit.notes_present += 1

        if idx in poster_set:
            # Poster page (e.g. cover) is intentionally a full-bleed image
            continue
        if textboxes < min_textboxes_per_slide and shapes < 3:
            audit.issues.append(f"第 {idx} 页可编辑元素过少（文本框 {textboxes}，形状 {shapes}）")
        effective_full = pic_full - (1 if idx in bg_set else 0)
        if effective_full >= 1 and textboxes <= 2:
            audit.issues.append(f"第 {idx} 页更像整页图片（文本框仅 {textboxes} 个）")

    if audit.out_of_bounds_shapes:
        audit.warnings.append(f"{len(audit.out_of_bounds_shapes)} 个形状超出页面边界")
    if audit.tiny_font_warnings:
        audit.warnings.append(f"{len(audit.tiny_font_warnings)} 处字号小于 {TINY_FONT_PT:g}pt")

    audit.notes_expected = int(expected_notes or 0)
    if expected_notes and audit.notes_present < expected_notes:
        audit.issues.append(f"演讲备注缺失：期望 {expected_notes}，实际 {audit.notes_present}")
    return audit


# ---------------------------------------------------------------------------
# Slide assembly
# ---------------------------------------------------------------------------


@dataclass
class NativeRestyleResult:
    pptx_path: Path
    audit: PptxAudit
    page_stats: list[dict[str, Any]] = field(default_factory=list)
    poster_pages: list[str] = field(default_factory=list)
    svg_paths: list[str] = field(default_factory=list)
    fallback_pages: list[str] = field(default_factory=list)


def _read_bytes(src: bytes | Path) -> bytes:
    return src if isinstance(src, bytes) else Path(src).read_bytes()


def _place_picture(slide: Any, src: bytes | Path, slide_w_in: float, slide_h_in: float) -> Any:
    """Place a full-bleed picture at (0,0) covering the slide."""
    return slide.shapes.add_picture(
        io.BytesIO(_read_bytes(src)), 0, 0, width=Inches(slide_w_in), height=Inches(slide_h_in)
    )


def _rgb(hex_color: str) -> RGBColor:
    c = (hex_color or "").strip().lstrip("#").upper()
    if len(c) == 3 and all(ch in "0123456789ABCDEF" for ch in c):
        c = "".join(ch * 2 for ch in c)
    if len(c) >= 6 and all(ch in "0123456789ABCDEF" for ch in c[:6]):
        return RGBColor.from_string(c[:6])
    return RGBColor(0x1F, 0x29, 0x37)


_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•·>#]+|\d+[.)、])\s*")


def _extract_bullets(content: str, limit: int = 8) -> list[str]:
    bullets: list[str] = []
    for line in _clean_markdown(content).splitlines():
        text = _BULLET_PREFIX_RE.sub("", line).strip()
        if text:
            bullets.append(text)
        if len(bullets) >= limit:
            break
    return bullets


def fallback_native_slide(
    slide: Any,
    *,
    title: str = "",
    content: str = "",
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    font_face: str = "微软雅黑",
    palette: Optional[dict[str, str]] = None,
    has_brand_bg: bool = False,
) -> dict[str, Any]:
    """Degraded but fully native page: light rounded plate + title + bullet textboxes."""
    pal = palette or {
        "deep": "#0B2D5C", "pale": "#F0F6FC", "text": "#1F2937", "main": "#0060B0",
    }
    sp = _spec_for(has_brand_bg)
    W, H = NATIVE_SPEC["canvas_w"], NATIVE_SPEC["canvas_h"]
    sx = slide_w_in / W
    sy = slide_h_in / H
    x0 = NATIVE_SPEC["x_min"] * sx
    width = (NATIVE_SPEC["x_max"] - NATIVE_SPEC["x_min"]) * sx

    title_h_px = NATIVE_SPEC["title_font_px"] * 1.6
    title_top_px = sp["title_y"] - NATIVE_SPEC["title_font_px"]
    body_top_px = sp["body_top"]
    body_bottom_px = sp["content_bottom"]

    # light plate
    plate = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(x0), Inches(body_top_px * sy),
        Inches(width), Inches((body_bottom_px - body_top_px) * sy),
    )
    plate.fill.solid()
    plate.fill.fore_color.rgb = _rgb(pal.get("pale", "#F0F6FC"))
    plate.line.fill.background()
    plate.name = "fallback_plate"

    # title
    tb = slide.shapes.add_textbox(
        Inches(x0), Inches(title_top_px * sy), Inches(width), Inches(title_h_px * sy)
    )
    tb.name = "fallback_title"
    tf = tb.text_frame
    tf.word_wrap = True
    run = tf.paragraphs[0].add_run()
    run.text = _clean_markdown(title) or " "
    run.font.size = Pt(30)
    run.font.bold = True
    run.font.name = font_face
    run.font.color.rgb = _rgb(pal.get("deep", "#0B2D5C"))

    # bullets
    bullets = _extract_bullets(content)
    pad = 32
    body = slide.shapes.add_textbox(
        Inches(x0 + pad * sx), Inches((body_top_px + pad) * sy),
        Inches(width - 2 * pad * sx), Inches((body_bottom_px - body_top_px - 2 * pad) * sy),
    )
    body.name = "fallback_bullets"
    bf = body.text_frame
    bf.word_wrap = True
    for i, text in enumerate(bullets or [" "]):
        para = bf.paragraphs[0] if i == 0 else bf.add_paragraph()
        para.space_after = Pt(8)
        r = para.add_run()
        r.text = f"• {text}" if bullets else text
        r.font.size = Pt(18)
        r.font.name = font_face
        r.font.color.rgb = _rgb(pal.get("text", "#1F2937"))

    return {"mode": "fallback", "fallback": True, "bullets": len(bullets)}


def compile_native_slide(
    slide,
    *,
    svg_text: Optional[str],
    brand_background: Optional[bytes | Path] = None,
    poster_picture: Optional[bytes | Path] = None,
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    font_face: str = "微软雅黑",
    fallback_title: Optional[str] = None,
    fallback_content: str = "",
    palette: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Assemble a single native slide: optional clean master background + native SVG shapes,
    or (for poster pages) a full-bleed picture. If `fallback_title` is given and the SVG is
    missing or fails to compile, a native title+bullets page is produced instead."""
    info: dict[str, Any] = {"mode": "native"}
    if poster_picture is not None:
        _place_picture(slide, poster_picture, slide_w_in, slide_h_in)
        info["mode"] = "poster"
        return info

    if brand_background is not None:
        _place_picture(slide, brand_background, slide_w_in, slide_h_in)
        info["has_brand_bg"] = True

    compiled = False
    if svg_text:
        sp_tree = slide.shapes._spTree
        # Hold strong references to the existing lxml element objects so
        # identity comparison stays accurate even when proxies are recreated.
        before_els = set(sp_tree)
        try:
            result = add_svg_as_native_pptx_shapes(
                slide, svg_text, slide_w_in=slide_w_in, slide_h_in=slide_h_in, font_face=font_face
            )
            if isinstance(result, dict):
                info.update(result)
            compiled = True
        except Exception as exc:
            logger.warning("SVG -> PPTX compile failed: %s", exc)
            # roll back partially added shapes
            for el in list(sp_tree):
                if el not in before_els:
                    sp_tree.remove(el)
            info["compile_error"] = str(exc)

    if not compiled and fallback_title is not None:
        info.update(
            fallback_native_slide(
                slide,
                title=fallback_title,
                content=fallback_content,
                slide_w_in=slide_w_in,
                slide_h_in=slide_h_in,
                font_face=font_face,
                palette=palette,
                has_brand_bg=brand_background is not None,
            )
        )
    return info


# ---------------------------------------------------------------------------
# Native SVG cache / generation
# ---------------------------------------------------------------------------


def _set_slide_attr(slide: Any, name: str, value: Any) -> None:
    try:
        setattr(slide, name, value)
    except Exception as exc:
        logger.warning("cannot write %s on slide %s: %s", name, getattr(slide, "id", "?"), exc)


def _safe_id(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "page"))


def _load_cached_svg(slide: Any, key: str, disk_path: Path) -> Optional[tuple[str, Path]]:
    candidates: list[Path] = []
    if getattr(slide, "native_svg_key", None) == key and getattr(slide, "native_svg_path", None):
        candidates.append(Path(slide.native_svg_path))
    candidates.append(disk_path)
    for p in candidates:
        if not p.exists():
            continue
        try:
            svg = validate_svg(p.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("cannot read cached SVG %s: %s", p, exc)
            continue
        if svg:
            return svg, p
        logger.warning("cached SVG %s is invalid, regenerating", p)
    return None


def _provider_extra_params(provider: Callable[..., Any]) -> set[str]:
    try:
        params = inspect.signature(provider).parameters
    except (TypeError, ValueError):
        return set()
    wanted = {"layout", "has_brand_background"}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return wanted
    return {n for n in wanted if n in params}


def _generate_valid_svg(
    provider: Callable[..., Optional[str]],
    slide: Any,
    idx: int,
    *,
    layout: str,
    has_brand_background: bool,
    retries: int,
) -> Optional[str]:
    extra = _provider_extra_params(provider)
    kwargs: dict[str, Any] = {}
    if "layout" in extra:
        kwargs["layout"] = layout
    if "has_brand_background" in extra:
        kwargs["has_brand_background"] = has_brand_background

    attempts = 1 + max(0, min(2, int(retries)))
    for attempt in range(1, attempts + 1):
        try:
            raw = provider(slide, idx, **kwargs)
        except Exception as exc:
            logger.warning(
                "native SVG generation failed for slide %s (attempt %d/%d): %s",
                getattr(slide, "id", "?"), attempt, attempts, exc,
            )
            continue
        svg = validate_svg(raw)
        if svg:
            return svg
        logger.warning(
            "native SVG invalid for slide %s (attempt %d/%d)", getattr(slide, "id", "?"), attempt, attempts
        )
    return None


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def export_native_restyle_pptx(
    slides: Sequence[SlideCard],
    output_path: Path,
    *,
    options: DeckOptions,
    title: str = "Gemini PPT Studio",
    font_face: Optional[str] = None,
    svg_provider: Optional[Callable[..., Optional[str]]] = None,
    brand_background: Optional[bytes | Path] = None,
    poster_page_ids: Optional[Sequence[str]] = None,
    poster_image_provider: Optional[Callable[[SlideCard], Optional[bytes]]] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    layout_resolver: Optional[Callable[[SlideCard], Optional[str]]] = None,
    layout_overrides: Optional[dict[str, str]] = None,
    svg_retries: int = 2,
    cache_dir: Optional[Path] = None,
) -> NativeRestyleResult:
    """Build a 100% native editable deck from page text + SVG shapes.

    The native SVG is cached per page under a content hash (`native_cache_key`) in
    `slide.native_svg_key` / `slide.native_svg_path`. On cache miss,
    `svg_provider(slide, index[, layout=..., has_brand_background=...]) -> svg_text`
    is called (retried on invalid output). Pages whose SVG cannot be produced are
    degraded to a native title+bullets layout and flagged `fallback: True`.
    `poster_page_ids` lists pages that should stay as full-bleed images (e.g. cover).
    """
    w_in, h_in = slide_dimensions_inches(options.aspect_ratio)
    face = font_face or ("Arial" if options.language == "en" else "微软雅黑")
    palette = _resolve_palette(options)
    has_bg = brand_background is not None
    brand_bytes = _read_bytes(brand_background) if brand_background is not None else None

    prs = Presentation()
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title
    blank = prs.slide_layouts[6]

    total = len(slides)
    poster_ids = set(poster_page_ids or [])
    layout_overrides = layout_overrides or {}
    if cache_dir is not None:
        svg_dir = Path(cache_dir)
    elif output_path.parent.name in ("exports", "out"):
        svg_dir = output_path.parent.parent / "slides"
    else:
        svg_dir = output_path.parent / "slides"

    page_stats: list[dict[str, Any]] = []
    poster_pages: list[str] = []
    poster_indices: list[int] = []
    background_indices: list[int] = []
    svg_paths: list[str] = []
    fallback_pages: list[str] = []

    for idx, slide in enumerate(slides):
        slide_obj = prs.slides.add_slide(blank)
        if progress_cb:
            progress_cb(idx, total, f"正在原生重排第 {idx + 1}/{total} 页…")

        # --- poster page: full-bleed image (intentionally non-editable, e.g. cover) ---
        poster_bytes: Optional[bytes] = None
        if slide.id in poster_ids:
            try:
                if poster_image_provider is not None:
                    poster_bytes = poster_image_provider(slide)
                elif slide.generated_image_path and Path(slide.generated_image_path).exists():
                    poster_bytes = Path(slide.generated_image_path).read_bytes()
            except Exception as exc:
                logger.warning("poster image unavailable for slide %s: %s", slide.id, exc)
                poster_bytes = None
        if poster_bytes is not None:
            compile_native_slide(
                slide_obj,
                svg_text=None,
                poster_picture=poster_bytes,
                slide_w_in=w_in,
                slide_h_in=h_in,
                font_face=face,
            )
            poster_pages.append(slide.id)
            poster_indices.append(idx + 1)
            page_stats.append({"page_id": slide.id, "mode": "poster"})
            continue

        # --- layout resolution ---
        layout: Optional[str] = layout_overrides.get(slide.id)
        if not layout and layout_resolver is not None:
            try:
                layout = layout_resolver(slide)
            except Exception as exc:
                logger.warning("layout_resolver failed for slide %s: %s", slide.id, exc)
                layout = None
        if layout and layout not in LAYOUT_HINT_MAP:
            logger.warning("unknown layout %r for slide %s, inferring instead", layout, slide.id)
            layout = None
        if not layout:
            layout = infer_layout_tag(slide)

        # --- native SVG: content-addressed cache, else provider (validated + retried) ---
        key = native_cache_key(slide, options, has_bg, layout, options.aspect_ratio)
        disk_path = svg_dir / f"native_{_safe_id(slide.id)}_{key}.svg"
        svg_text: Optional[str] = None
        cache_hit = False

        cached = _load_cached_svg(slide, key, disk_path)
        if cached is not None:
            svg_text, cached_path = cached
            cache_hit = True
            if getattr(slide, "native_svg_key", None) != key:
                _set_slide_attr(slide, "native_svg_key", key)
                _set_slide_attr(slide, "native_svg_path", str(cached_path))
            svg_paths.append(str(cached_path))
        elif svg_provider is not None:
            svg_text = _generate_valid_svg(
                svg_provider, slide, idx, layout=layout, has_brand_background=has_bg, retries=svg_retries
            )
            if svg_text:
                try:
                    svg_dir.mkdir(parents=True, exist_ok=True)
                    disk_path.write_text(svg_text, encoding="utf-8")
                    _set_slide_attr(slide, "native_svg_key", key)
                    _set_slide_attr(slide, "native_svg_path", str(disk_path))
                    svg_paths.append(str(disk_path))
                except Exception as exc:
                    logger.warning("cannot persist native SVG for slide %s: %s", slide.id, exc)

        info = compile_native_slide(
            slide_obj,
            svg_text=svg_text,
            brand_background=brand_bytes,
            slide_w_in=w_in,
            slide_h_in=h_in,
            font_face=face,
            fallback_title=_slide_text(slide, "title"),
            fallback_content=_slide_text(slide, "content"),
            palette=palette,
        )
        if has_bg:
            background_indices.append(idx + 1)
        stats = {"page_id": slide.id, "layout": layout, "cache_key": key, "cache_hit": cache_hit, **info}
        stats.setdefault("fallback", False)
        if stats["fallback"]:
            fallback_pages.append(slide.id)
        page_stats.append(stats)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))

    # Speaker notes (native PowerPoint Notes)
    notes = [(s.speaker_notes or "") for s in slides]
    notes_count = sum(1 for n in notes if n.strip())
    if notes_count:
        try:
            inject_speaker_notes_to_pptx(output_path, notes)
        except Exception as exc:
            logger.warning("inject speaker notes failed: %s", exc)

    if progress_cb:
        progress_cb(total, total, "已写入原生可编辑形状，正在回读校验…")

    audit = audit_native_pptx(
        output_path,
        expected_slides=total,
        expected_notes=notes_count or None,
        poster_slides=poster_indices,
        background_slides=background_indices,
    )
    for pid in fallback_pages:
        audit.warnings.append(f"页面 {pid} 的 SVG 生成失败，已降级为原生标题+要点版式")

    return NativeRestyleResult(
        pptx_path=output_path,
        audit=audit,
        page_stats=page_stats,
        poster_pages=poster_pages,
        svg_paths=svg_paths,
        fallback_pages=fallback_pages,
    )