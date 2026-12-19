"""
Reverse-Engineered Native Reconstruction (`reconstruct.pptx`).

Turns an already-rendered slide *effect image* (e.g. from Nano Banana / GPT-Image)
back into a **fully editable native PowerPoint slide**:

  1. **Layout reverse-engineering (VLM)** — Gemini reads the flat PNG + the OCR
     text inventory (coordinate-anchored ground truth) and emits a structured
     `ReconstructPageSchema` blueprint in this project's 0..1000 coordinate
     space: panels, cards, bars, pills, tables, icons, photos, lines and text
     paragraphs (with multi-color `runs`).
  2. **Pixel measurement** — every container's geometry is re-measured with an
     outward scan from its center (the VLM box is only used as a seed), then
     fills / strokes / corner radii are sampled from the actual pixels.
  3. **Clean background synthesis** — text is removed locally (container-safe
     gradient fill, no AI hallucination), then every reconstructed container is
     painted with its measured fill. Whatever remains (real photos, 3D
     illustrations, gradients, shadows, tiny icons) stays in a single
     z-order-0 background picture.
  4. **100% native assembly** — `python-pptx` AutoShapes (rrect/rect), native
     `<a:tbl>` tables (header fill, zebra rows, borders) and editable TextBoxes
     with multi-run colored paragraphs.

The OCR inventory is the single source of truth for copy: any VLM text that is
not grounded in it is rejected, so the reconstruction cannot invent words.
"""

from __future__ import annotations

import io
import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Optional, Sequence

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from .image_ops import char_width_weight, open_image_rgb, resize_for_vision
from .schemas import DeckOptions, OCRTextItem

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Structured reverse-engineering blueprint schema (Gemini structured output)
# ---------------------------------------------------------------------------


class ReconstructTextRunSchema(BaseModel):
    text: str = Field(description="Contiguous substring of the paragraph that shares one color/bold")
    color: Optional[str] = Field(default=None, description="#RRGGBB or null to inherit block color")
    bold: Optional[bool] = Field(default=None, description="true/false or null to inherit block bold")


class ReconstructTableSchema(BaseModel):
    header_rows: int = Field(default=1, description="Number of header rows at the top (usually 1)")
    cols: list[str] = Field(default_factory=list, description="Header column titles (len == columns)")
    rows: list[list[str]] = Field(
        default_factory=list, description="Data rows; each row is a list of cell strings matching len(cols)"
    )
    header_fill: Optional[str] = Field(default=None, description="#RRGGBB header row fill")
    header_color: Optional[str] = Field(default=None, description="#RRGGBB header text color")
    body_color: Optional[str] = Field(default=None, description="#RRGGBB body text color")
    alt_row_fill: Optional[str] = Field(default=None, description="#RRGGBB optional zebra row fill")
    body_fill: Optional[str] = Field(default=None, description="#RRGGBB body cell fill")


class ReconstructBlockSchema(BaseModel):
    role: Literal["panel", "card", "bar", "pill", "line", "icon", "photo", "table", "text"] = Field(
        description=(
            "table=real grid table; card=outer content card; panel=background container; "
            "bar=solid strip/rounded banner; pill=small rounded badge; line=thin divider; "
            "icon=small glyph/emoji; photo=photograph/3D illustration/hero visual; text=one text paragraph"
        )
    )
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] in 0..1000 normalized slide coordinates")
    fill: Optional[str] = Field(default=None, description="#RRGGBB fill color (sample from the image)")
    stroke: Optional[str] = Field(default=None, description="#RRGGBB stroke/border color")
    stroke_width: float = Field(default=0.0, description="Optional stroke width in 0..1000 coordinate units")
    radius: float = Field(default=0.0, description="Corner radius in 0..1000 units (0 = square corner)")
    text: str = Field(default="", description="Exact text content (must come from the OCR inventory)")
    runs: list[ReconstructTextRunSchema] = Field(
        default_factory=list,
        description="Optional multi-color segments for a text block (concatenated text must equal `text` / OCR text)",
    )
    font_size_px: float = Field(default=0.0, description="Font size in pixels estimated on a 1920x1080 canvas")
    color: str = Field(default="#0F172A", description="#RRGGBB text color")
    bold: bool = Field(default=False, description="Whether the default text weight is bold")
    align: Literal["left", "center", "right"] = Field(default="left", description="Text alignment")
    table: Optional[ReconstructTableSchema] = Field(
        default=None, description="Required when role == 'table': full native table contents"
    )


class ReconstructPageSchema(BaseModel):
    canvas: str = Field(default="#FFFFFF", description="#RRGGBB overall canvas background color")
    blocks: list[ReconstructBlockSchema] = Field(
        default_factory=list, description="Back-to-front z-order list of every visible element on the slide"
    )


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


def build_reconstruct_prompt(
    ocr_items: Sequence[OCRTextItem],
    *,
    title: str = "",
    slide_w: int = 1920,
    slide_h: int = 1080,
    extra_hint: str = "",
) -> str:
    """Assemble the layout reverse-engineering prompt (OCR text is the single source of truth)."""
    lines = []
    for it in ocr_items:
        b = it.bounding_box
        if len(b) != 4:
            continue
        lines.append(f"[{b[0]},{b[1]},{b[2]},{b[3]}] {it.new_text if it.new_text is not None else it.original_text}")
    ocr_block = "\n".join(lines) if lines else "(none)"

    return f"""你是 PPT 版式逆向工程师。下面是一张 {slide_w}x{slide_h}（16:9）的 PPT 效果图，以及从这张图识别出的全部文字及其 [ymin,xmin,ymax,xmax] 归一化坐标（0..1000）。

【唯一文字真相】OCR 文字是页面文案的唯一来源：你输出的所有 text / table 单元格文字都必须来自 OCR 列表，**严禁新增、改写、翻译或漏掉任何文字**。

请把整页逆向成结构化布局蓝图（`blocks` 按从后到前的 z-order 排列，坐标用 0..1000 归一化值，与页面宽/高的千分比一致）：

1. `role` 取值：
   - `panel`：大背景容器（如页面主内容白色面板）
   - `card`：内容卡片（带圆角边框/填充的容器）
   - `bar`：纯色条带、圆角横幅、标题色条（如底部结论栏）
   - `pill`：小胶囊标签（圆角很大、高度较小）
   - `line`：细分隔线（box 厚度只有 1~4 个单位）
   - `table`：真实网格表格（必须用 `table` 字段填完整内容）
   - `text`：一段文字（可多行）
   - `icon`：小图标/矢量图形/emoji
   - `photo`：照片、3D 插画、实景图等复杂视觉区域
2. 容器类（panel/card/bar/pill）给 `box`（外框，**尽量精确**）、`fill`（从图上采样 #RRGGBB）、`stroke`、`stroke_width`、`radius`（圆角半径，0~1000 单位）。
3. `table`：`box` 是整张表外框；`table.header_rows` 表头行数；`table.cols` 表头列名；`table.rows` 是各行单元格文字（每行长度必须等于 cols 长度）；尽量给出 `header_fill`、`header_color`、`body_color`、`alt_row_fill`。
4. `text`：`box` 贴合文字外框；`text` 是该段完整文字（多行合并为一段）；`color` 文字颜色；`font_size_px` 按 1920x1080 画布估算；`bold`；`align`。**同一段文字内若多种颜色**（如标题前半深色后半蓝色），用 `runs` 按顺序拆分（text/color/bold），拼接后必须等于 `text`。
5. 表格单元格文字只放在 `table.rows` 里，不要再单独输出 `text` block；不要把同一段文字重复输出。
6. 每一条 OCR 文字都必须落到某个 text / table 单元格里；不要遗漏，不要编造。
7. 输出前自检：逐条对照 OCR 清单，确认每一条的文字都出现在某个 text 或 table 单元格中，尤其不要漏掉页面底部的结论 / 页脚文字。\n8. **输出必须保持简洁**：`runs` 只在真正多色时提供；`table` 不要重复填 `text`；颜色只用 `#RRGGBB`；总输出控制在 12KB 以内，不要输出任何解释文字或注释。

【OCR 文字清单（[ymin,xmin,ymax,xmax] 文案）】
{ocr_block}

{('【页面标题】' + title.strip()) if title.strip() else ''}
{extra_hint.strip()}
"""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _norm_box(box: Sequence[int] | None, *, allow_thin_line: bool = False) -> Optional[list[int]]:
    if not box or len(box) < 4:
        return None
    y1, x1, y2, x2 = [max(0, min(1000, int(round(float(v))))) for v in box[:4]]
    if allow_thin_line:
        if y2 < y1:
            y1, y2 = y2, y1
        if x2 < x1:
            x1, x2 = x2, x1
        if y1 == y2 and x1 == x2:
            return None
        return [y1, x1, y2, x2]
    if y2 <= y1 or x2 <= x1:
        return None
    return [y1, x1, y2, x2]


def _parse_hex(raw: Optional[str]) -> Optional[tuple[int, int, int]]:
    if not raw:
        return None
    s = str(raw).strip().lstrip("#")
    if len(s) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(c * 2 for c in s)
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return None


def _hex_or(raw: Optional[str], fallback: str) -> str:
    rgb = _parse_hex(raw)
    if rgb is None:
        return fallback
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _rgb_color(hex_str: str) -> RGBColor:
    rgb = _parse_hex(hex_str) or (15, 23, 42)
    return RGBColor(*rgb)


def _rel_luminance(hex_str: str) -> float:
    rgb = _parse_hex(hex_str) or (255, 255, 255)
    r, g, b = [c / 255.0 for c in rgb]

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_text(fill_hex: str, dark: str = "#0F172A", light: str = "#FFFFFF") -> str:
    return light if _rel_luminance(fill_hex) < 0.45 else dark


def _compact(text: str) -> str:
    return re.sub(r"[\s\u3000]+", "", text or "")


@dataclass
class _Box:
    y1: int
    x1: int
    y2: int
    x2: int

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2.0

    @property
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2.0

    @property
    def h(self) -> int:
        return self.y2 - self.y1

    @property
    def w(self) -> int:
        return self.x2 - self.x1


def _box(b: Sequence[int]) -> _Box:
    return _Box(int(b[0]), int(b[1]), int(b[2]), int(b[3]))


def _overlap_ratio(a: Sequence[int], b: Sequence[int]) -> float:
    """Intersection area / area of `a`."""
    ab, bb = _box(a), _box(b)
    iy = max(0, min(ab.y2, bb.y2) - max(ab.y1, bb.y1))
    ix = max(0, min(ab.x2, bb.x2) - max(ab.x1, bb.x1))
    area = max(1, ab.w * ab.h)
    return (iy * ix) / area


# ---------------------------------------------------------------------------
# Text-free canvas (local, container-safe, no AI hallucination)
# ---------------------------------------------------------------------------


def _mask_intrudes_on_photo(
    orig_arr: np.ndarray,
    filled_arr: np.ndarray,
    mask: np.ndarray,
    *,
    seam_threshold: float = 30.0,
) -> bool:
    """
    True when flat local text fill has visibly damaged a rich background (photo/hero slide).

    Flat UI slides have a uniform background right around their text, so the filled
    region matches its surroundings (low "seam energy"). On a cover photo the fill is a
    flat patch of a different colour, producing a hard seam -> route to AI inpaint.
    """
    if not mask.any():
        return False
    from PIL import ImageFilter

    mimg = Image.fromarray((mask * 255).astype(np.uint8))
    dil = np.asarray(mimg.filter(ImageFilter.MaxFilter(15))) > 0
    ring = dil & ~mask
    if int(ring.sum()) < 50:
        return False
    seam = float(np.linalg.norm(filled_arr[ring].mean(axis=0) - filled_arr[mask].mean(axis=0)))
    return seam >= seam_threshold


def build_text_free_canvas(
    img_bytes: bytes,
    ocr_items: Sequence[OCRTextItem],
    gemini: Any = None,
    *,
    aspect_ratio: str = "16:9",
    image_size: str = "2K",
) -> tuple[Image.Image, np.ndarray]:
    """Remove OCR text -> (clean canvas, text mask bool array).

    Local container-safe gradient fill works for flat/gradient UI slides. When the
    masked area lands on a photograph or 3D illustration (cover / hero slides) the
    flat fill would punch white patches, so the function falls back to the AI
    hard-mask erasure (`erase_slide_text`) and derives the mask from the result.
    """
    orig_img = open_image_rgb(img_bytes)
    orig_arr = np.asarray(orig_img.convert("RGB"), dtype=np.float32)
    try:
        from .image_ops import build_text_mask_and_prefill

        editable = [it for it in ocr_items if not getattr(it, "is_artistic", False) and len(it.bounding_box) == 4]
        if not editable:
            return orig_img.convert("RGB"), np.zeros(orig_arr.shape[:2], dtype=bool)
        mask_bytes, prefill = build_text_mask_and_prefill(img_bytes, editable)
        mask_arr = np.asarray(Image.open(io.BytesIO(mask_bytes)).convert("L")) > 0
        if prefill.size != orig_img.size:
            prefill = prefill.resize(orig_img.size, Image.Resampling.LANCZOS)
        pre_arr = np.asarray(prefill.convert("RGB"), dtype=np.float32)
        if pre_arr.shape != orig_arr.shape:
            return orig_img.convert("RGB"), np.zeros(orig_arr.shape[:2], dtype=bool)
        cleaned = np.where(mask_arr[:, :, None], pre_arr, orig_arr)

        if gemini is not None and _mask_intrudes_on_photo(orig_arr, cleaned, mask_arr):
            try:
                from .export_pptx import erase_slide_text

                ai_bytes = erase_slide_text(
                    gemini,
                    img_bytes,
                    editable,
                    aspect_ratio=aspect_ratio,
                    image_size=image_size,
                    use_ai_inpaint=True,
                )
                ai_img = open_image_rgb(ai_bytes)
                if ai_img.size != orig_img.size:
                    ai_img = ai_img.resize(orig_img.size, Image.Resampling.LANCZOS)
                ai_arr = np.asarray(ai_img.convert("RGB"), dtype=np.float32)
                # the mask for calibration is wherever the AI result actually changed pixels
                changed = np.linalg.norm(ai_arr - orig_arr, axis=2) > 12.0
                mask_arr = mask_arr | changed
                return ai_img.convert("RGB"), mask_arr
            except Exception as exc:  # pragma: no cover - resilience
                logger.warning("AI photo-aware text erasure failed; keeping local canvas: %s", exc)

        return Image.fromarray(cleaned.astype(np.uint8), mode="RGB"), mask_arr
    except Exception as exc:  # pragma: no cover - safety fallback
        logger.warning("Text-free canvas synthesis failed; falling back to original pixels: %s", exc)
        return orig_img.convert("RGB"), np.zeros(orig_arr.shape[:2], dtype=bool)


# ---------------------------------------------------------------------------
# Pixel measurement: geometry, fill, stroke, radius
# ---------------------------------------------------------------------------

CONTAINER_ROLES = ("panel", "card", "bar", "pill", "line", "table")


@dataclass
class _Measured:
    box: list[int]  # 0..1000
    fill: Optional[str] = None
    stroke: Optional[str] = None
    radius: float = 0.0
    filled: bool = False
    ok: bool = False


class _PixelCalibrator:
    def __init__(self, orig_img: Image.Image, text_free_img: Image.Image, mask: np.ndarray):
        self.orig = np.asarray(orig_img.convert("RGB"), dtype=np.float32)
        self.tf = (
            np.asarray(text_free_img.convert("RGB"), dtype=np.float32)
            if text_free_img.size == orig_img.size
            else self.orig
        )
        self.mask = mask if mask.shape == self.orig.shape[:2] else np.zeros(self.orig.shape[:2], dtype=bool)
        self.h, self.w = self.orig.shape[:2]

    def _px(self, y: float, x: float) -> tuple[int, int]:
        return (
            max(0, min(self.h - 1, int(round(y / 1000.0 * self.h)))),
            max(0, min(self.w - 1, int(round(x / 1000.0 * self.w)))),
        )

    # -- edge/outline detection ---------------------------------------------
    def _find_line_candidates(self, line: np.ndarray, lo: int, hi: int, max_edge: int) -> list[int]:
        """Return indices in [lo, hi] where the colour is a *local structural edge* (outline/shadow)."""
        n = len(line)
        lo = max(0, lo)
        hi = min(n - 1, hi)
        if hi - lo < 8:
            return []
        # smooth with width 3 to suppress antialias single-pixel noise
        k = np.ones(3, dtype=np.float32) / 3.0
        sm = np.stack([np.convolve(line[:, c], k, mode="same") for c in range(3)], axis=1)
        seg = sm[lo:hi + 1]
        # Compute local reference background outside the search band when scanning a sub-range,
        # or use the global median of the scanline (robust to containers covering <50% of the axis)
        # when scanning the entire line (lo==0, hi==n-1).
        if lo <= 2 and hi >= n - 3:
            base = np.median(seg, axis=0)
        else:
            out_lo = max(0, lo - max(10, max_edge + 10))
            out_hi = min(n, hi + max(10, max_edge + 10))
            ring = np.concatenate([line[out_lo : max(out_lo, lo - 1)], line[min(hi + 2, n) : out_hi]], axis=0)
            if len(ring) < 4:
                base = np.median(seg, axis=0)
            else:
                base = np.median(ring, axis=0)
        diffs = np.linalg.norm(seg - base, axis=1)
        # local maxima of the difference along the segment
        cands: list[int] = []
        win = 6
        for i in range(win, len(seg) - win):
            v = diffs[i]
            if v < 14.0:
                continue
            if v < diffs[i - 1] or v < diffs[i + 1]:
                continue
            # local maximum within +-5
            if diffs[max(0, i - 5):i + 6].max() > v + 1e-3:
                continue
            cands.append(lo + i)
        return cands

    def measure_rect(self, seed_box: Sequence[int]) -> Optional[_Measured]:
        """Detect the container outline around the seed box.

        Strategy: take the extremes of the seed box as the search window, then look for the
        strongest structural-edge candidate beyond each extreme in a narrow band. The edge
        candidates are just the *boundary*; the true rectangle extends one pixel outward so the
        measured cover matches the rendered shape (PowerPoint strokes sit centered on the edge).
        """
        y1, x1, y2, x2 = seed_box
        sw = max(2, int(round((x2 - x1) / 1000.0 * self.w)))
        sh = max(2, int(round((y2 - y1) / 1000.0 * self.h)))
        band = max(6, int(min(sw, sh) * 0.6))

        cx_seed = max(0, min(self.w - 1, int(round((x1 + x2) / 2.0 / 1000.0 * self.w))))
        cy_seed = max(0, min(self.h - 1, int(round((y1 + y2) / 2.0 / 1000.0 * self.h))))
        col = self.tf[:, cx_seed, :]
        row = self.tf[cy_seed, :, :]

        edges = self._find_line_candidates(col, 0, self.h - 1, 0)  # all vertical structural edges
        edges_h = self._find_line_candidates(row, 0, self.w - 1, 0)  # all horizontal structural edges

        up_lim = int(round(y1 / 1000.0 * self.h))
        dn_lim = int(round(y2 / 1000.0 * self.h))
        lf_lim = int(round(x1 / 1000.0 * self.w))
        rt_lim = int(round(x2 / 1000.0 * self.w))

        up = [e for e in edges if up_lim - band <= e <= up_lim + 2]
        dn = [e for e in edges if dn_lim - 2 <= e <= dn_lim + band]
        lf = [e for e in edges_h if lf_lim - band <= e <= lf_lim + 2]
        rt = [e for e in edges_h if rt_lim - 2 <= e <= rt_lim + band]

        top_opts = [int(round(y1 / 1000.0 * self.h)), min(up) if up else None]
        dn_opts = [int(round(y2 / 1000.0 * self.h)), max(dn) if dn else None]
        top_opts = [v for v in top_opts if v is not None]
        dn_opts = [v for v in dn_opts if v is not None]
        top = min(top_opts)
        bottom = max(dn_opts)

        lf_opts = [int(round(x1 / 1000.0 * self.w)), min(lf) if lf else None]
        rt_opts = [int(round(x2 / 1000.0 * self.w)), max(rt) if rt else None]
        lf_opts = [v for v in lf_opts if v is not None]
        rt_opts = [v for v in rt_opts if v is not None]
        left = min(lf_opts)
        right = max(rt_opts)

        # skip degenerate results and fall back to the VLM box
        if bottom - top < 3 or right - left < 3:
            return None
        if bottom - top > self.h * 0.98 and right - left > self.w * 0.98:
            return None

        ny1 = max(0, min(1000, int(round(top / self.h * 1000.0))))
        ny2 = max(0, min(1000, int(round((bottom + 1) / self.h * 1000.0))))
        nx1 = max(0, min(1000, int(round(left / self.w * 1000.0))))
        nx2 = max(0, min(1000, int(round((right + 1) / self.w * 1000.0))))
        if ny2 - ny1 < 2 or nx2 - nx1 < 2:
            return None

        out = _Measured(box=[ny1, nx1, ny2, nx2], ok=True)
        out.fill, out.filled = self._measure_fill([ny1, nx1, ny2, nx2])
        out.stroke = self._measure_stroke([ny1, nx1, ny2, nx2])
        out.radius = self._measure_radius([ny1, nx1, ny2, nx2], out.fill) if (out.filled and out.fill) else 0.0
        return out

    def _measure_fill(self, box: Sequence[int]) -> tuple[Optional[str], bool]:
        """Container fill = dominant colour of the text-free pixels inside the box.

        Text masks can cover large share of a filled bar, so the vote runs on a
        2px grid over *all* non-masked pixels plus the border ring.
        """
        y1, x1, y2, x2 = box
        py1, px1 = int(y1 / 1000.0 * self.h), int(x1 / 1000.0 * self.w)
        py2 = max(py1 + 1, int(np.ceil(y2 / 1000.0 * self.h)))
        px2 = max(px1 + 1, int(np.ceil(x2 / 1000.0 * self.w)))
        hh, ww = py2 - py1, px2 - px1
        if hh < 3 or ww < 3:
            return None, False
        reg = self.tf[py1:py2, px1:px2]
        msk = self.mask[py1:py2, px1:px2]
        sub = reg[::2, ::2]
        sm = msk[::2, ::2]
        inner = sub[~sm] if (~sm).any() else sub.reshape(-1, 3)
        if len(inner) < 6:
            return None, False
        q = (inner // 8).astype(np.int32)
        keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
        vals, counts = np.unique(keys, return_counts=True)
        dom_key = vals[int(np.argmax(counts))]
        dom_px = inner[keys == dom_key]
        med = np.median(dom_px, axis=0)
        fill_hex = f"#{int(round(med[0])):02X}{int(round(med[1])):02X}{int(round(med[2])):02X}"
        filled_ratio = float(len(dom_px)) / max(1, len(inner))
        filled = filled_ratio >= 0.28
        return fill_hex, filled

    def _measure_stroke(self, box: Sequence[int]) -> Optional[str]:
        y1, x1, y2, x2 = box
        py1, px1 = int(y1 / 1000.0 * self.h), int(x1 / 1000.0 * self.w)
        py2 = max(py1 + 1, int(np.ceil(y2 / 1000.0 * self.h)))
        px2 = max(px1 + 1, int(np.ceil(x2 / 1000.0 * self.w)))
        reg = self.orig[py1:py2, px1:px2]
        msk = self.mask[py1:py2, px1:px2]
        hh, ww = reg.shape[:2]
        if hh < 5 or ww < 5:
            return None
        bw = max(2, int(min(hh, ww) * 0.03))
        bw = min(bw, max(1, min(hh, ww) // 4))
        ring = np.zeros((hh, ww), dtype=bool)
        ring[:bw, :] = True
        ring[-bw:, :] = True
        ring[:, :bw] = True
        ring[:, -bw:] = True
        valid = ring & ~msk
        px = reg[valid]
        if len(px) < 8:
            return None
        lums = px @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        dark = px[lums <= np.percentile(lums, 10)]
        med = np.median(dark, axis=0)
        return f"#{int(round(med[0])):02X}{int(round(med[1])):02X}{int(round(med[2])):02X}"

    def _measure_radius(self, box: Sequence[int], fill_hex: str) -> float:
        """Estimate the corner radius from the horizontal inset of the top *border* row's fill start."""
        fill = _parse_hex(fill_hex)
        if fill is None:
            return 0.0
        y1, x1, y2, x2 = box
        py1, px1 = int(y1 / 1000.0 * self.h), int(x1 / 1000.0 * self.w)
        py2 = max(py1 + 1, int(np.ceil(y2 / 1000.0 * self.h)))
        px2 = max(px1 + 1, int(np.ceil(x2 / 1000.0 * self.w)))
        hh, ww = py2 - py1, px2 - px1
        if hh < 10 or ww < 14:
            return 0.0
        fill_arr = np.array(fill, dtype=np.float32)
        lum_w = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

        # first row with a real border line: at least 2 "dark" pixels near the left/right band
        top_row = None
        for dy in range(0, min(hh, 10)):
            row = self.tf[py1 + dy, px1:px2]
            lum = row @ lum_w
            if int((lum < 210).sum()) >= 4:
                top_row = py1 + dy
                break
        if top_row is None:
            return 0.0

        # at the top border row the fill starts further in due to the rounded corner
        row = self.tf[top_row, px1:px2]
        inside = np.linalg.norm(row - fill_arr, axis=1) < 70.0
        if int(inside.sum()) < 2:
            return 0.0
        first = int(np.argmax(inside))
        last = ww - 1 - int(np.argmax(inside[::-1]))
        inset = float(max(first, ww - 1 - last))
        if inset <= 1.5:
            return 0.0
        r_px = min(inset, hh / 2.0, ww / 2.0)
        return float(int(round(r_px / self.h * 1000.0 * 100.0)) / 100.0)


# ---------------------------------------------------------------------------
# Pixel-level multi-colour title run detection
# ---------------------------------------------------------------------------


def detect_multicolor_runs_from_pixels(
    orig_img: Image.Image,
    box: Sequence[int],
    text: str,
    *,
    max_runs: int = 6,
) -> list[dict[str, Any]]:
    """
    Detect the colour runs of a single-line title straight from the ink pixels.

    Classifies each character (by its horizontal column band) as dark vs accent
    ink, then merges consecutive same-colour characters into `runs` with the
    measured ink colours. Returns `[]` when the line is monochrome.
    """
    text = (text or "").strip()
    if len(text) < 2:
        return []
    arr = np.asarray(orig_img.convert("RGB"), dtype=np.float32)
    h, w = arr.shape[:2]
    y1, x1, y2, x2 = box
    py1, px1 = max(0, int(y1 / 1000.0 * h)), max(0, int(x1 / 1000.0 * w))
    py2, px2 = min(h, int(np.ceil(y2 / 1000.0 * h))), min(w, int(np.ceil(x2 / 1000.0 * w)))
    reg = arr[py1:py2, px1:px2]
    if reg.size == 0 or reg.shape[0] < 4:
        return []
    lum = reg @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    # adaptive ink threshold: dark enough relative to the box background (90th percentile)
    bg_lum = float(np.percentile(lum, 90))
    ink = lum < max(60.0, bg_lum - 70.0)
    cols = ink.any(axis=0)
    xs = np.where(cols)[0]
    if len(xs) < 4:
        return []
    x0, x1i = int(xs.min()), int(xs.max()) + 1

    total = sum(char_width_weight(c) for c in text) or 1.0
    chars: list[tuple[str, str, tuple[float, float, float]]] = []
    cum = 0.0
    for c in text:
        cw = char_width_weight(c) / total
        a = int(x0 + cum * (x1i - x0))
        b = int(x0 + (cum + cw) * (x1i - x0))
        cum += cw
        a, b = max(0, a), min(reg.shape[1], max(a + 1, b))
        sub = reg[:, a:b]
        subink = ink[:, a:b]
        m = int(subink.sum())
        if m == 0:
            continue
        px = sub[subink]
        blue = float(((px[:, 2] > px[:, 0] + 40)).mean())
        red = float(((px[:, 0] > px[:, 2] + 45) & (px[:, 0] > px[:, 1] + 25)).mean())
        green = float(((px[:, 1] > px[:, 0] + 35) & (px[:, 1] > px[:, 2] + 20)).mean())
        if blue > 0.55:
            cls = "B"
        elif red > 0.55:
            cls = "R"
        elif green > 0.55:
            cls = "G"
        else:
            cls = "D"
        med = np.median(px, axis=0)
        chars.append((c, cls, (float(med[0]), float(med[1]), float(med[2]))))

    if len(chars) < 2:
        return []
    classes = {c[1] for c in chars}
    if len(classes) < 2:
        return []  # monochrome

    # merge consecutive same-class characters into runs
    runs: list[dict[str, Any]] = []
    cur_txt, cur_cls = chars[0][0], chars[0][1]
    cur_px = [chars[0][2]]
    for c, cls, px in chars[1:]:
        if cls == cur_cls:
            cur_txt += c
            cur_px.append(px)
        else:
            med = np.median(np.array(cur_px), axis=0)
            runs.append({"text": cur_txt, "color": f"#{int(med[0]):02X}{int(med[1]):02X}{int(med[2]):02X}", "bold": None})
            cur_txt, cur_cls, cur_px = c, cls, [px]
    med = np.median(np.array(cur_px), axis=0)
    runs.append({"text": cur_txt, "color": f"#{int(med[0]):02X}{int(med[1]):02X}{int(med[2]):02X}", "bold": None})

    if len(runs) > max_runs or len(runs) < 2:
        return []
    return runs


# ---------------------------------------------------------------------------
# Spec normalization & calibration
# ---------------------------------------------------------------------------


def _assemble_ocr_text(items: Sequence[OCRTextItem]) -> str:
    return _compact("".join((it.new_text if it.new_text is not None else it.original_text) for it in items))


def normalize_spec(spec: dict[str, Any], ocr_items: Sequence[OCRTextItem]) -> dict[str, Any]:
    """Drop invalid boxes and reconcile text with the OCR ground truth (no invented copy)."""
    ocr_joined = _assemble_ocr_text(ocr_items)
    blocks: list[dict[str, Any]] = []
    for blk in spec.get("blocks") or []:
        box = _norm_box(blk.get("box"), allow_thin_line=(blk.get("role") == "line"))
        if not box:
            continue
        blk = dict(blk)
        blk["box"] = box
        if blk.get("role") == "text":
            txt = str(blk.get("text") or "").strip()
            if not txt:
                continue
            if ocr_joined and _compact(txt) not in ocr_joined:
                snapped = None
                for it in ocr_items:
                    cand = it.new_text if it.new_text is not None else it.original_text
                    if _compact(cand) and _compact(cand) in _compact(txt):
                        if len(_compact(cand)) >= len(_compact(snapped or "")):
                            snapped = cand
                if snapped is None:
                    logger.warning("Reconstruct: dropped ungrounded text block %r", txt[:40])
                    continue
                blk["text"] = snapped
            runs = blk.get("runs") or []
            if runs:
                joined = "".join(str(r.get("text") or "") for r in runs)
                if _compact(joined) != _compact(blk.get("text", "")):
                    blk["runs"] = []
        blocks.append(blk)
    out = dict(spec)
    out["blocks"] = blocks
    return out


def calibrate_spec(
    spec: dict[str, Any],
    orig_img: Image.Image,
    ocr_items: Sequence[OCRTextItem],
    text_free_img: Optional[Image.Image] = None,
    mask: Optional[np.ndarray] = None,
) -> dict[str, Any]:
    """Pixel-measure geometry + fills + strokes + radii, and snap text colors to OCR ink colors."""
    text_free = text_free_img if text_free_img is not None else orig_img
    if mask is None:
        mask = np.zeros((orig_img.height, orig_img.width), dtype=bool)
    cal = _PixelCalibrator(orig_img, text_free, mask)

    orig_radius: dict[int, float] = {}
    for _i, _b in enumerate(spec.get("blocks") or []):
        orig_radius[_i] = float(_b.get("radius") or 0.0)
    blocks: list[dict[str, Any]] = []
    for _idx, blk in enumerate(spec.get("blocks") or []):
        blk = dict(blk)
        blk["_idx"] = _idx
        role = blk.get("role")
        box = _norm_box(blk.get("box"), allow_thin_line=(role == "line"))
        if not box:
            continue
        blk["box"] = box

        if role == "table":
            pass  # table geometry stays as the VLM reported it (cells are text-dense)
        elif role in CONTAINER_ROLES:
            m = cal.measure_rect(box)
            if m is not None and m.ok:
                blk["box"] = m.box
                if m.fill and m.filled:
                    # the container is a flat colour fill -> trust the measured colour
                    blk["fill"] = m.fill
                elif m.fill:
                    # photo / textured container: it must stay on the background picture,
                    # never be painted with the VLM's guessed colour (that would smear
                    # white over photos, e.g. a photo-wall card)
                    blk["fill"] = None
                if m.stroke and (role in ("card", "panel", "pill") or not m.filled):
                    blk["stroke"] = m.stroke
                if m.filled:
                    blk["radius"] = m.radius
            # role-aware radius fallback: a pill/bar is visually a capsule even when pixel
            # detection cannot resolve the corner (antialiased 1px outline on a soft background)
            h_units = blk["box"][2] - blk["box"][0]
            if role == "pill" and float(blk.get("radius") or 0.0) < 1.0:
                blk["radius"] = round(min(h_units / 2.0, 40.0), 1)
            if role in ("bar", "card", "panel") and float(blk.get("radius") or 0.0) < 3.0:
                # trust the VLM's radius hint when the pixel detector says "square"
                hinted = float(orig_radius.get(blk.get("_idx"), 0.0) or 0.0)
                if hinted >= 3.0:
                    blk["radius"] = round(min(hinted, h_units / 2.0, 40.0), 1)

        if role == "text":
            # Multi-colour title runs straight from the ink pixels. Run detection always wins
            # over VLM guesses when the pixels clearly show >1 ink colour; if pixels show a
            # single colour, drop any (wrong) multi-run guesses.
            txt_now = str(blk.get("text") or "").strip()
            if len(txt_now) >= 6 and "\n" not in txt_now:
                pixel_runs = detect_multicolor_runs_from_pixels(orig_img, box, txt_now)
                has_runs = bool(blk.get("runs"))
                if pixel_runs:
                    blk["runs"] = pixel_runs
                elif has_runs:
                    # pixel check says monochrome -> keep the runs only if they carry distinct colors
                    cols = {str(r.get("color") or "") for r in blk["runs"]}
                    if len(cols) < 2:
                        blk["runs"] = []
            votes: dict[str, float] = {}
            for it in ocr_items:
                if len(it.bounding_box) != 4:
                    continue
                if _overlap_ratio(it.bounding_box, box) >= 0.45 or _overlap_ratio(box, it.bounding_box) >= 0.45:
                    c = _hex_or(it.font_color, "#0F172A")
                    votes[c] = votes.get(c, 0.0) + max(1.0, float(len(it.original_text)))
            blk["color"] = max(votes.items(), key=lambda kv: kv[1])[0] if votes else _hex_or(blk.get("color"), "#0F172A")
            # Only snap run colors to OCR ink when the run has no color yet. Runs that came
            # from `detect_multicolor_runs_from_pixels` carry pixel-measured colors and must
            # not be flattened to the single OCR item color.
            for run in blk.get("runs") or []:
                if run.get("color"):
                    continue
                rt = _compact(str(run.get("text") or ""))
                if not rt:
                    continue
                best = None
                for it in ocr_items:
                    if len(it.bounding_box) != 4:
                        continue
                    itxt = _compact(it.original_text)
                    if rt in itxt or (len(rt) >= 2 and itxt in rt):
                        if _overlap_ratio(box, it.bounding_box) >= 0.3 or _overlap_ratio(it.bounding_box, box) >= 0.3:
                            best = it
                            break
                run["color"] = _hex_or(best.font_color, blk["color"]) if best is not None else blk["color"]

        if role == "table" and isinstance(blk.get("table"), dict):
            t = dict(blk["table"])
            y1, x1, y2, x2 = blk["box"]
            rows_n = len(t.get("rows") or [])
            hdr_h = max(1, int((y2 - y1) / max(1, rows_n + 1)))
            try:
                hf, _hf_ok = cal._measure_fill([y1, x1, min(y2, y1 + hdr_h), x2])
                if hf and _hf_ok:
                    t["header_fill"] = hf
            except Exception:
                pass
            t["header_fill"] = _hex_or(t.get("header_fill"), "#245EC9")
            t["header_color"] = _hex_or(t.get("header_color"), _contrast_text(t["header_fill"]))
            t["body_color"] = _hex_or(t.get("body_color"), "#334155")
            blk["table"] = t

        blk.pop("_idx", None)
        blocks.append(blk)

    out = dict(spec)
    out["blocks"] = blocks
    return out


def top_up_missing_ocr_text(
    spec: dict[str, Any],
    ocr_items: Sequence[OCRTextItem],
) -> dict[str, Any]:
    """
    Guarantee every OCR text item is represented by at least one native block.

    The VLM blueprint occasionally drops a line (e.g. a bottom take-away). Any
    OCR item whose text is not covered by the reconstructed text/table cells is
    appended as a default text block using the OCR bounding box / ink color, so
    no copy is lost and nothing on the slide stays baked into the background.
    """
    rendered: list[str] = []
    for blk in spec.get("blocks") or []:
        if blk.get("role") == "text":
            rendered.append(_compact(str(blk.get("text") or "")))
        elif blk.get("role") == "table" and isinstance(blk.get("table"), dict):
            t = blk["table"]
            rendered.extend(_compact(str(v)) for v in (t.get("cols") or []))
            for r in t.get("rows") or []:
                rendered.extend(_compact(str(v)) for v in r)
    rendered_delimited = "\x00".join(r for r in rendered if r)

    blocks = list(spec.get("blocks") or [])
    for it in ocr_items:
        if getattr(it, "is_artistic", False) or len(it.bounding_box) != 4:
            continue
        raw_txt = it.new_text if it.new_text is not None else it.original_text
        txt = _compact(raw_txt)
        if not txt or txt in rendered_delimited:
            continue
        blocks.append(
            {
                "role": "text",
                "box": [max(0, min(1000, int(v))) for v in it.bounding_box],
                "text": raw_txt.strip(),
                "font_size_px": max(12.0, float(it.font_size or 18.0) * 1.6),
                "color": _hex_or(getattr(it, "font_color", None), "#0F172A"),
                "bold": str(getattr(it, "font_weight", "normal")).lower() == "bold",
                "align": it.text_align or "left",
                "runs": [],
            }
        )
        logger.info("Reconstruct: topped up missing OCR text %r", txt[:30])
    out = dict(spec)
    out["blocks"] = blocks
    return out


# ---------------------------------------------------------------------------
# Clean background synthesis (paint each container with its measured fill)
# ---------------------------------------------------------------------------


def compose_background(
    text_free_img: Image.Image,
    blocks: Sequence[dict[str, Any]],
    *,
    canvas_hex: str,
) -> Image.Image:
    """Paint reconstructed containers onto the text-free canvas (what remains is the visual layer)."""
    from PIL import ImageDraw

    bg = text_free_img.convert("RGB").copy()
    w, h = bg.size
    draw = ImageDraw.Draw(bg)

    def _px(box: Sequence[int]) -> tuple[int, int, int, int]:
        y1, x1, y2, x2 = box
        return (
            max(0, int(x1 / 1000 * w)),
            max(0, int(y1 / 1000 * h)),
            min(w, int(np.ceil(x2 / 1000 * w))),
            min(h, int(np.ceil(y2 / 1000 * h))),
        )

    # collect photo regions first: containers that host a photo/illustration must NOT be
    # painted over it (that would smear the flat fill across the photo content)
    photo_boxes = []
    for blk in blocks:
        if blk.get("role") in ("photo", "icon"):
            nb = _norm_box(blk.get("box"))
            if nb:
                photo_boxes.append(nb)

    def _overlaps_photo(box: Sequence[int]) -> bool:
        for pb in photo_boxes:
            iy = max(0, min(box[2], pb[2]) - max(box[0], pb[0]))
            ix = max(0, min(box[3], pb[3]) - max(box[1], pb[1]))
            if iy > 0 and ix > 0:
                # significant overlap (>8% of the container area)
                if iy * ix > 0.08 * max(1, (box[2] - box[0]) * (box[3] - box[1])):
                    return True
        return False

    for blk in blocks:
        if blk.get("role") not in ("panel", "card", "bar", "pill", "table"):
            continue
        box = _norm_box(blk.get("box"))
        fill = _parse_hex(blk.get("fill"))
        if not box or fill is None:
            continue
        if blk.get("role") in ("card", "panel") and _overlaps_photo(box):
            # keep the original pixels (photo already rendered into the text-free canvas);
            # only re-draw the outline so the card border survives
            x0, y0, x1, y1 = _px(box)
            rad = float(blk.get("radius") or 0.0)
            rad_px = int(round(rad / 1000.0 * min(w, h)))
            rad_px = min(rad_px, (x1 - x0) // 2, (y1 - y0) // 2)
            stroke = _parse_hex(blk.get("stroke"))
            stroke_w = max(1, int(round((float(blk.get("stroke_width") or 0.0) / 1000.0) * min(w, h)))) if stroke else 0
            if stroke:
                try:
                    if rad_px > 0:
                        draw.rounded_rectangle([x0, y0, x1, y1], radius=rad_px, outline=stroke, width=stroke_w)
                    else:
                        draw.rectangle([x0, y0, x1, y1], outline=stroke, width=stroke_w)
                except Exception:
                    pass
            continue
        x0, y0, x1, y1 = _px(box)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        rad = float(blk.get("radius") or 0.0)
        rad_px = int(round(rad / 1000.0 * min(w, h)))
        rad_px = min(rad_px, (x1 - x0) // 2, (y1 - y0) // 2)
        stroke = _parse_hex(blk.get("stroke"))
        stroke_w = max(1, int(round((float(blk.get("stroke_width") or 0.0) / 1000.0) * min(w, h)))) if stroke else 0
        try:
            if rad_px > 0:
                draw.rounded_rectangle([x0, y0, x1, y1], radius=rad_px, fill=fill, outline=stroke, width=stroke_w)
            else:
                draw.rectangle([x0, y0, x1, y1], fill=fill, outline=stroke, width=stroke_w)
        except Exception:
            draw.rectangle([x0, y0, x1, y1], fill=fill)
    return bg


# ---------------------------------------------------------------------------
# Native python-pptx assembly
# ---------------------------------------------------------------------------


def _set_cell_border(cell, border_hex: str = "D6E0EE", width_emu: int = 9525) -> None:
    from lxml import etree as LET
    from pptx.oxml.ns import qn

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


def _apply_shape_style(shape, *, fill_hex: Optional[str], stroke_hex: Optional[str], stroke_pt: float) -> None:
    if fill_hex:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb_color(fill_hex)
    else:
        shape.fill.background()
    if stroke_hex and stroke_pt > 0:
        shape.line.color.rgb = _rgb_color(stroke_hex)
        shape.line.width = Pt(stroke_pt)
    else:
        shape.line.fill.background()


def _estimate_pt(
    font_size_px: float,
    box: list[int],
    text: str,
    *,
    w_in: float,
    h_in: float,
    fallback_px: float = 24.0,
) -> float:
    """Convert the VLM's 1920x1080 px estimate into points, clamped so text fits its box."""
    px = font_size_px if font_size_px and font_size_px > 2 else fallback_px
    pt = px * (w_in * 72.0 / 1920.0)
    y1, x1, y2, x2 = box
    box_h_pt = max(10.0, (y2 - y1) / 1000.0 * h_in * 72.0)
    box_w_pt = max(20.0, (x2 - x1) / 1000.0 * w_in * 72.0)
    units = max(1.0, sum(char_width_weight(ch) for ch in text))
    est_lines = max(1.0, units * pt / max(20.0, box_w_pt))
    fit_h = box_h_pt / max(1.0, est_lines * 1.18)
    pt = min(pt, max(7.5, fit_h))
    return max(7.5, min(pt, 60.0))


def _add_textbox(
    slide,
    *,
    box: list[int],
    text: str,
    font_face: str,
    font_pt: float,
    color_hex: str,
    bold: bool,
    align: str,
    w_in: float,
    h_in: float,
    runs: Optional[list[dict[str, Any]]] = None,
) -> Any:
    y1, x1, y2, x2 = box
    x = x1 / 1000.0 * w_in
    y = y1 / 1000.0 * h_in
    bw = max(0.12, (x2 - x1) / 1000.0 * w_in)
    bh = max(0.12, (y2 - y1) / 1000.0 * h_in)
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(bw), Inches(bh))
    tf = tb.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE

    lines = [p for p in str(text).split("\n")] or [""]
    align_enum = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}.get(align, PP_ALIGN.LEFT)
    # Split runs across newline boundaries so multi-line runs never duplicate line 2+
    run_lines: Optional[list[list[dict[str, Any]]]] = None
    if runs:
        split_lines: list[list[dict[str, Any]]] = [[]]
        for r in runs:
            rt = str(r.get("text") or "")
            if not rt:
                continue
            parts = rt.split("\n")
            for pi, part in enumerate(parts):
                if part:
                    split_lines[-1].append({**r, "text": part})
                if pi < len(parts) - 1:
                    split_lines.append([])
        run_lines = split_lines

    for li, line in enumerate(lines):
        p = tf.paragraphs[0] if li == 0 else tf.add_paragraph()
        p.alignment = align_enum
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        if len(lines) > 1:
            p.line_spacing = 1.12
        line_runs = run_lines[li] if (run_lines and li < len(run_lines) and run_lines[li]) else None
        if line_runs:
            for r in line_runs:
                rt = str(r.get("text") or "")
                if not rt:
                    continue
                run = p.add_run()
                run.text = rt
                run.font.name = font_face
                run.font.size = Pt(font_pt)
                run.font.bold = bold if r.get("bold") is None else bool(r["bold"])
                run.font.color.rgb = _rgb_color(_hex_or(r.get("color"), color_hex))
        else:
            run = p.add_run()
            run.text = line
            run.font.name = font_face
            run.font.size = Pt(font_pt)
            run.font.bold = bold
            run.font.color.rgb = _rgb_color(color_hex)
    return tb


def _draw_table(
    slide,
    blk: dict[str, Any],
    table: dict[str, Any],
    *,
    font_face: str,
    w_in: float,
    h_in: float,
    default_body_color: str,
    default_line: str,
) -> None:
    headers: list[str] = [str(c) for c in (table.get("cols") or [])]
    rows: list[list[str]] = [[str(v) for v in r] for r in (table.get("rows") or [])]
    n_cols = len(headers)
    if n_cols == 0:
        return
    norm_rows = []
    for r in rows:
        r = list(r[:n_cols]) + [""] * max(0, n_cols - len(r))
        norm_rows.append(r)
    rows = norm_rows

    y1, x1, y2, x2 = blk["box"]
    tx = x1 / 1000.0 * w_in
    ty = y1 / 1000.0 * h_in
    tw = max(1.0, (x2 - x1) / 1000.0 * w_in)
    th = max(0.5, (y2 - y1) / 1000.0 * h_in)
    n_rows = len(rows) + 1

    gf = slide.shapes.add_table(n_rows, n_cols, Inches(tx), Inches(ty), Inches(tw), Inches(th))
    tbl = gf.table

    header_fill = _hex_or(table.get("header_fill"), "#245EC9")
    header_color = _hex_or(table.get("header_color"), "#FFFFFF")
    body_color = _hex_or(table.get("body_color"), default_body_color)
    alt_fill = _hex_or(table.get("alt_row_fill"), "#F4F8FF") if table.get("alt_row_fill") else "#F4F8FF"
    body_fill = _hex_or(table.get("body_fill"), "#FFFFFF")

    weights = []
    for c_i in range(n_cols):
        max_len = max([len(headers[c_i])] + [len(r[c_i]) for r in rows] or [2])
        weights.append(max(4.0, min(44.0, float(max_len) ** 0.78)))
    total_wt = sum(weights) or 1.0
    for c_i in range(n_cols):
        tbl.columns[c_i].width = Inches(tw * (weights[c_i] / total_wt))
    if len(rows) == 0:
        hdr_h = th
    else:
        raw_hdr_h = th / max(1, n_rows) * (1.15 if len(rows) >= 2 else 1.4)
        hdr_h = min(th * 0.55, raw_hdr_h)
    tbl.rows[0].height = Inches(hdr_h)
    for r_i in range(1, n_rows):
        tbl.rows[r_i].height = Inches(max(0.16, (th - hdr_h) / max(1, n_rows - 1)))

    total_chars = sum(len(str(v)) for v in headers) + sum(len(v) for r in rows for v in r)
    body_pt = 10.5 if total_chars < 180 and n_rows <= 5 else (9.5 if total_chars < 320 else 8.5)
    header_pt = body_pt + 0.5

    for c_i, h_text in enumerate(headers):
        cell = tbl.cell(0, c_i)
        cell.fill.solid()
        cell.fill.fore_color.rgb = _rgb_color(header_fill)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_left = cell.margin_right = Inches(0.06)
        cell.margin_top = cell.margin_bottom = Inches(0.03)
        _set_cell_border(cell, border_hex=default_line)
        cell.text_frame.word_wrap = True
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER if c_i == 0 and len(headers) > 1 and len(h_text) <= 4 else PP_ALIGN.LEFT
        run = p.add_run()
        run.text = h_text
        run.font.name = font_face
        run.font.size = Pt(header_pt)
        run.font.bold = True
        run.font.color.rgb = _rgb_color(header_color)

    for r_i, r_vals in enumerate(rows, start=1):
        row_bg = body_fill if (r_i % 2 == 1) else alt_fill
        for c_i in range(n_cols):
            val = str(r_vals[c_i]).strip() if c_i < len(r_vals) else ""
            cell = tbl.cell(r_i, c_i)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb_color(row_bg)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            _set_cell_border(cell, border_hex=default_line)
            cell.text_frame.word_wrap = True
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if c_i == 0 and len(val) <= 6 else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = val
            run.font.name = font_face
            run.font.size = Pt(body_pt)
            run.font.bold = c_i == 0 and len(val) <= 6
            run.font.color.rgb = _rgb_color(body_color)


def add_reconstructed_slide_to_pptx(
    slide,
    reconstruct_spec: dict[str, Any],
    *,
    background_image: Optional[Path | bytes] = None,
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    font_face: str = "微软雅黑",
) -> dict[str, int]:
    """Assemble one 100% native-reconstructed slide from a `ReconstructPageSchema` dict."""
    blocks: list[dict[str, Any]] = list(reconstruct_spec.get("blocks") or [])
    canvas_hex = _hex_or(reconstruct_spec.get("canvas"), "#FFFFFF")
    counts = {"native_shapes": 0, "native_tables": 0, "textboxes": 0, "background_picture": 0}

    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb_color(canvas_hex)

    if background_image is not None:
        raw = background_image if isinstance(background_image, bytes) else Path(background_image).read_bytes()
        slide.shapes.add_picture(io.BytesIO(raw), Inches(0), Inches(0), width=Inches(slide_w_in), height=Inches(slide_h_in))
        counts["background_picture"] = 1

    w_in, h_in = slide_w_in, slide_h_in

    for blk in blocks:
        role = blk.get("role")
        box = _norm_box(blk.get("box"), allow_thin_line=(role == "line"))
        if not box:
            continue
        y1, x1, y2, x2 = box

        if role == "text":
            txt = str(blk.get("text") or "").strip()
            if not txt:
                continue
            fs_pt = _estimate_pt(float(blk.get("font_size_px") or 0.0), box, txt, w_in=w_in, h_in=h_in)
            _add_textbox(
                slide,
                box=box,
                text=txt,
                font_face=font_face,
                font_pt=fs_pt,
                color_hex=_hex_or(blk.get("color"), "#0F172A"),
                bold=bool(blk.get("bold")),
                align=blk.get("align") or "left",
                w_in=w_in,
                h_in=h_in,
                runs=blk.get("runs") or None,
            )
            counts["textboxes"] += 1
            continue

        if role in ("panel", "card", "bar", "pill", "line"):
            fill_hex = _hex_or(blk.get("fill"), canvas_hex) if blk.get("fill") else None
            stroke_hex = _hex_or(blk.get("stroke"), None) if blk.get("stroke") else None
            sw = float(blk.get("stroke_width") or 0.0)
            stroke_pt = max(0.5, sw / 1000.0 * min(w_in, h_in) * 72.0) if stroke_hex else 0.0
            rad = float(blk.get("radius") or 0.0)
            gw = max(0.01, (x2 - x1) / 1000.0 * w_in)
            gh = max(0.01, (y2 - y1) / 1000.0 * h_in)
            use_rr = role != "line" and rad >= 1.0
            shp = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE if use_rr else MSO_SHAPE.RECTANGLE,
                Inches(x1 / 1000.0 * w_in),
                Inches(y1 / 1000.0 * h_in),
                Inches(gw),
                Inches(gh),
            )
            if use_rr:
                min_dim_units = max(1.0, float(min(x2 - x1, y2 - y1)))
                shp.adjustments[0] = _clamp(rad / min_dim_units, 0.0, 0.5)
            _apply_shape_style(shp, fill_hex=fill_hex, stroke_hex=stroke_hex, stroke_pt=stroke_pt)
            counts["native_shapes"] += 1
            continue

        if role == "table":
            table = blk.get("table")
            if isinstance(table, dict):
                _draw_table(
                    slide,
                    blk,
                    table,
                    font_face=font_face,
                    w_in=w_in,
                    h_in=h_in,
                    default_body_color="#334155",
                    default_line="#CBD5E1",
                )
                counts["native_tables"] += 1
            else:
                logger.warning("Reconstruct: table block without payload at %s; skipped.", box)
            continue

        # icon / photo: stays on the z-order-0 background picture (pixel identical)

    return counts


def export_reconstructed_pptx(
    entries: Sequence[dict[str, Any]],
    output_path: Path,
    *,
    options: DeckOptions,
    title: str = "Gemini PPT Studio (Reconstructed)",
    font_face: Optional[str] = None,
) -> Path:
    """Assemble `reconstruct_spec` entries into a .pptx."""
    from pptx import Presentation

    from .export_pptx import slide_dimensions_inches

    w_in, h_in = slide_dimensions_inches(options.aspect_ratio)
    prs = Presentation()
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title
    blank = prs.slide_layouts[6]
    face = font_face or ("Arial" if options.language == "en" else "微软雅黑")

    for entry in entries:
        slide = prs.slides.add_slide(blank)
        add_reconstructed_slide_to_pptx(
            slide,
            entry["reconstruct_spec"],
            background_image=entry.get("background_image_bytes"),
            slide_w_in=w_in,
            slide_h_in=h_in,
            font_face=face,
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path


# ---------------------------------------------------------------------------
# High-level pipeline
# ---------------------------------------------------------------------------


def _salvage_truncated_json(raw: str) -> Optional[dict[str, Any]]:
    """Repair a JSON response cut off mid-string (model output budget exhausted)."""
    import json as _json

    txt = (raw or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_+.-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    # find the outermost object
    start = txt.find("{")
    if start == -1:
        return None
    body = txt[start:]
    # cut the trailing partial fragment: the last comma that is not inside a string
    # then close open brackets by walking the string state machine
    stack: list[str] = []
    in_str = False
    esc = False
    last_safe = 0
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                stack.append("}")
            elif ch == "[":
                stack.append("]")
            elif ch in "}]":
                if stack:
                    stack.pop()
            if not in_str and ch in "}]":
                last_safe = i + 1
    if not stack:
        try:
            return _json.loads(body[:last_safe] if last_safe else body)
        except Exception:
            pass
    cut = body.rstrip()
    # drop the incomplete trailing token (inside string / after comma)
    if in_str:
        nl_idx = cut.rfind("\n")
        comma_idx = cut.rfind(",")
        cut_pos = nl_idx if nl_idx > 0 else comma_idx
        if cut_pos <= 0:
            return None
        cut = cut[:cut_pos].rstrip()
    while cut and cut[-1] in ",:":
        cut = cut[:-1].rstrip()
    closer = "".join(reversed(stack))
    for attempt in (cut + closer, cut + "}" + closer, cut):
        try:
            obj = _json.loads(attempt)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _call_reconstruct_structured(gemini: Any, prompt: str, *, image_bytes: bytes, ocr_items: Sequence[OCRTextItem]) -> dict[str, Any]:
    """Call Gemini structured output; retry on truncated JSON / validation errors."""
    import json as _json

    labeled = [("PPT slide effect image", resize_for_vision(image_bytes, max_side=1920, quality=92))]
    last_exc: Optional[Exception] = None
    for attempt in range(3):
        try:
            resp = gemini.generate_structured(
                prompt,
                ReconstructPageSchema,
                labeled_images=labeled,
                temperature=0.1 + 0.05 * attempt,
                thinking_level="medium",
            )
            return resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
        except Exception as exc:
            last_exc = exc
            raw = getattr(exc, "raw_text", None) or ""
            # salvage: try to repair the tail and keep the blocks emitted so far
            salvaged = _salvage_truncated_json(raw)
            if salvaged and salvaged.get("blocks"):
                logger.warning("Reconstruct: JSON truncated; salvaged %d blocks.", len(salvaged["blocks"]))
                return salvaged
            logger.warning("Reconstruct structured call failed (attempt %d/3): %s", attempt + 1, exc)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Reconstruct structured call failed without exception")


def reconstruct_slide_from_image(
    *,
    gemini: Any,
    image_bytes: bytes,
    ocr_items: Sequence[OCRTextItem],
    title: str = "",
    save_asset_fn: Optional[Callable[[str, bytes], Path]] = None,
    extra_hint: str = "",
    jpeg_quality: int = 90,
    aspect_ratio: str = "16:9",
    image_size: str = "2K",
) -> tuple[dict[str, Any], bytes]:
    """
    Reverse-engineer a flat slide effect image into a native reconstruction.

    Returns `(reconstruct_spec, background_image_bytes)`: the spec feeds
    `add_reconstructed_slide_to_pptx`, the background bytes are the clean visual
    layer (photos / 3D / illustrations / gaps) for z-order 0.
    """
    ocr_items = [it if isinstance(it, OCRTextItem) else OCRTextItem(**it) for it in ocr_items]
    orig_img = open_image_rgb(image_bytes)

    # 1) text removal -> text-free canvas (local gradient fill; AI inpaint on photo slides)
    text_free_img, mask = build_text_free_canvas(
        image_bytes, ocr_items, gemini=gemini, aspect_ratio=aspect_ratio, image_size=image_size
    )

    # 2) VLM layout reverse-engineering (OCR inventory is the text ground truth)
    prompt = build_reconstruct_prompt(ocr_items, title=title, extra_hint=extra_hint)
    spec = _call_reconstruct_structured(gemini, prompt, image_bytes=image_bytes, ocr_items=ocr_items)
    spec = normalize_spec(spec, ocr_items)

    # 3) pixel calibration
    spec = calibrate_spec(spec, orig_img, ocr_items, text_free_img=text_free_img, mask=mask)

    # 3b) guarantee every OCR line lands in a native block
    spec = top_up_missing_ocr_text(spec, ocr_items)

    # 4) clean background layer
    bg_img = compose_background(text_free_img, spec.get("blocks") or [], canvas_hex=_hex_or(spec.get("canvas"), "#FFFFFF"))
    buf = io.BytesIO()
    bg_img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    bg_bytes = buf.getvalue()

    if save_asset_fn is not None:
        saved_bg = save_asset_fn("reconstruct_bg_jpeg", bg_bytes)
        if saved_bg is not None:
            spec["background_image_path"] = str(saved_bg)
    return spec, bg_bytes


def ocr_text_coverage(spec: dict[str, Any], ocr_items: Sequence[OCRTextItem]) -> float:
    """Share of OCR characters covered by reconstructed native text/table blocks."""
    ocr_joined = _assemble_ocr_text(ocr_items)
    if not ocr_joined:
        return 1.0
    rendered: list[str] = []
    for blk in spec.get("blocks") or []:
        if blk.get("role") == "text":
            rendered.append(_compact(str(blk.get("text") or "")))
        elif blk.get("role") == "table" and isinstance(blk.get("table"), dict):
            t = blk["table"]
            rendered.extend(_compact(str(v)) for v in (t.get("cols") or []))
            for r in t.get("rows") or []:
                rendered.extend(_compact(str(v)) for v in r)
    rendered_joined = "".join(rendered)
    if not rendered_joined:
        return 0.0
    have = Counter(ocr_joined)
    got = Counter(rendered_joined)
    covered = sum(min(n, got.get(ch, 0)) for ch, n in have.items())
    return covered / max(1, len(ocr_joined))
