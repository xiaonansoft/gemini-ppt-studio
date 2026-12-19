"""Editable PPTX reconstruction pipeline (Gemini OCR + Anti-Hallucination Erasure + python-pptx) + Image PPTX & PDF export."""

from __future__ import annotations

import io
import logging
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

import pymupdf as fitz  # PyMuPDF
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from .gemini_client import GeminiService
from .hybrid_composer import add_hybrid_slide_to_pptx
from .image_ops import (
    bbox_overlap_min,
    build_text_mask_and_prefill,
    char_width_weight,
    composite_erased_with_antihallucination,
    image_to_bytes,
    open_image_rgb,
    refine_ocr_items_from_pixels,
    resize_for_vision,
)
from .prompts import CLINICAL_TEXT_ERASURE_PROMPT, OCR_STRUCTURED_EXTRACT_PROMPT
from .schemas import DeckOptions, OCRStructuredResponseSchema, OCRTextItem, TextRun
from .svg_to_pptx import add_svg_as_native_pptx_shapes

logger = logging.getLogger(__name__)

THUMB_REL_TYPE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"


def slide_dimensions_inches(aspect_ratio: str) -> tuple[float, float]:
    mapping = {
        "16:9": (13.333, 7.5),
        "4:3": (10.0, 7.5),
        "1:1": (10.0, 10.0),
        "9:16": (7.5, 13.333),
        "3:4": (7.5, 10.0),
        "21:9": (17.5, 7.5),
    }
    return mapping.get(aspect_ratio, (13.333, 7.5))


def _hex_to_rgbcolor(hex_str: str, fallback: tuple[int, int, int] = (30, 41, 59)) -> RGBColor:
    s = (hex_str or "").strip().lstrip("#")
    if len(s) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(c * 2 for c in s)
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return RGBColor(*fallback)


def _merge_overlapping_ocr(items: list[OCRTextItem]) -> list[OCRTextItem]:
    """Deduplicate overlapping OCR detections (mirrors dual-pass consolidation)."""
    pool = list(items)
    changed = True
    while changed:
        changed = False
        out: list[OCRTextItem] = []
        used: set[int] = set()
        for i in range(len(pool)):
            if i in used:
                continue
            cur = pool[i]
            for j in range(i + 1, len(pool)):
                if j in used:
                    continue
                other = pool[j]
                if len(cur.bounding_box) == 4 and len(other.bounding_box) == 4:
                    ov = bbox_overlap_min(cur.bounding_box, other.bounding_box)
                    t1 = cur.original_text.strip()
                    t2 = other.original_text.strip()
                    if ov > 0.6 or ((t1 in t2 or t2 in t1) and ov > 0.12):
                        b1, b2 = cur.bounding_box, other.bounding_box
                        keep_text = cur.original_text if len(t1) >= len(t2) else other.original_text
                        cur = cur.model_copy(
                            update={
                                "original_text": keep_text,
                                "new_text": keep_text,
                                "bounding_box": [
                                    min(b1[0], b2[0]),
                                    min(b1[1], b2[1]),
                                    max(b1[2], b2[2]),
                                    max(b1[3], b2[3]),
                                ],
                                "is_artistic": cur.is_artistic or other.is_artistic,
                            }
                        )
                        used.add(j)
                        changed = True
            out.append(cur)
        pool = out
    return pool


def extract_slide_ocr(
    gemini: GeminiService,
    image_bytes: bytes,
    *,
    aspect_ratio: str = "16:9",
) -> list[OCRTextItem]:
    """Run Gemini multimodal structured OCR + pixel-level ink color & bbox refinement."""
    vision_img = resize_for_vision(image_bytes, max_side=1920, quality=92)
    resp = gemini.generate_structured(
        OCR_STRUCTURED_EXTRACT_PROMPT,
        OCRStructuredResponseSchema,
        labeled_images=[("Presentation slide to analyze:", vision_img)],
        model=gemini.settings.text_model,
        temperature=0.05,
        thinking_level="medium",
    )
    raw_items: list[OCRTextItem] = []
    for idx, el in enumerate(resp.items):
        box = el.bounding_box
        if not box or len(box) != 4:
            continue
        # Handle 0..1 normalized boxes if ever returned
        if all(0 <= v <= 1 for v in box) and max(box) <= 1:
            box = [int(round(v * 1000)) for v in box]
        raw_items.append(
            OCRTextItem(
                id=el.id or f"ocr-{idx + 1}",
                original_text=el.original_text.strip(),
                new_text=el.original_text.strip(),
                bounding_box=[max(0, min(1000, int(round(v)))) for v in box],
                visual_center=el.visual_center if len(el.visual_center) == 2 else None,
                font_size=float(el.font_size or 18.0),
                font_color=el.font_color or "#1E293B",
                font_weight=el.font_weight,
                text_align=el.text_align,
                is_multi_line=el.is_multi_line,
                is_vertical=el.is_vertical,
                is_artistic=el.is_artistic,
                container_info=el.container_info,
            )
        )
    merged = _merge_overlapping_ocr(raw_items)
    w_in, h_in = slide_dimensions_inches(aspect_ratio)
    return refine_ocr_items_from_pixels(image_bytes, merged, slide_w_in=w_in, slide_h_in=h_in)


def erase_slide_text(
    gemini: Optional[GeminiService],
    image_bytes: bytes,
    ocr_items: Sequence[OCRTextItem],
    *,
    aspect_ratio: str = "16:9",
    image_size: str = "2K",
    use_ai_inpaint: bool = True,
) -> bytes:
    """Erase non-artistic OCR text using Nano Banana 3 hard-mask + anti-hallucination verification."""
    editable = [it for it in ocr_items if not it.is_artistic and len(it.bounding_box) == 4]
    if not editable:
        return image_bytes

    mask_bytes, prefilled_img = build_text_mask_and_prefill(image_bytes, editable)
    prefilled_bytes = image_to_bytes(prefilled_img, fmt="PNG")
    if not use_ai_inpaint or gemini is None:
        return composite_erased_with_antihallucination(
            image_bytes,
            prefilled_bytes,
            prefilled_img,
            editable,
        )

    try:
        # Send gradient-prefilled slide (text pre-covered) + binary hard-mask to Nano Banana 3 on v1beta
        # so the model never sees raw dark glyph edges and never hallucinates pill outlines or ghost text.
        ai_erased = gemini.edit_image_with_hard_mask(
            base_image_bytes=prefilled_bytes,
            mask_image_bytes=mask_bytes,
            prompt=CLINICAL_TEXT_ERASURE_PROMPT,
            aspect_ratio=aspect_ratio,
            image_size=image_size,
            thinking_level="medium",
        )
        return composite_erased_with_antihallucination(
            image_bytes, ai_erased, prefilled_img, editable
        )
    except Exception as exc:
        logger.warning("AI text erasure failed; falling back to clean local gradient fill: %s", exc)
        return composite_erased_with_antihallucination(
            image_bytes,
            prefilled_bytes,
            prefilled_img,
            editable,
        )


# ---------------------------------------------------------------------------
# Typography Layout Engine: Overlap Guard + Paragraph Clustering
# ---------------------------------------------------------------------------


@dataclass
class _LineNode:
    item: OCRTextItem
    text: str
    box: list[int]
    font_size: float
    is_bold: bool
    color_hex: str
    is_vertical: bool
    is_multi_line: bool
    runs: Optional[list[TextRun]]
    max_bottom_in: Optional[float] = None
    max_right_in: Optional[float] = None


@dataclass
class _ParagraphGroup:
    lines: list[_LineNode]
    font_size: float
    is_bold: bool
    color_hex: str
    runs: Optional[list[TextRun]]


def _rgb_tuple(hex_color: str) -> tuple[int, int, int]:
    s = hex_color.strip().lstrip("#")
    if len(s) == 6:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return (30, 41, 59)


def _clamp_inflated_nodes(nodes: list[_LineNode], slide_w_in: float, slide_h_in: float) -> None:
    """Prevent oversized OCR boxes (e.g. from fast vision passes) from producing giant 60-84pt labels."""
    slide_w_pt = slide_w_in * 72.0
    slide_h_pt = slide_h_in * 72.0
    for n in nodes:
        if n.is_vertical or n.is_multi_line or "\n" in n.text:
            continue
        w_units = sum(char_width_weight(ch) for ch in n.text)
        if w_units <= 0.5:
            continue
        bw_pt = max(6.0, (n.box[3] - n.box[1]) / 1000.0 * slide_w_pt)
        bh_pt = max(6.0, (n.box[2] - n.box[0]) / 1000.0 * slide_h_pt)
        max_w_pt = bw_pt / w_units
        # If font_size is wildly taller than what can fit horizontally in its own box width, clamp it
        if n.font_size > 26.0 and len(n.text) <= 12 and n.font_size > max_w_pt * 1.35:
            n.font_size = max(10.0, round(max_w_pt * 1.15 * 2.0) / 2.0)
        # Keep single-line box height reasonable around font_size
        if bh_pt > n.font_size * 2.1 and n.box[0] > 180:
            new_h_norm = max(12, int(round((n.font_size * 1.45 / slide_h_pt) * 1000.0)))
            n.box[2] = min(1000, n.box[0] + new_h_norm)


def _merge_same_line_fragments(nodes: list[_LineNode]) -> list[_LineNode]:
    """Merge horizontally adjacent/overlapping fragments on the same visual line into one multi-run textbox."""
    if len(nodes) <= 1:
        return nodes
    ordered = sorted(nodes, key=lambda n: ((n.box[0] + n.box[2]) / 2.0, n.box[1]))
    merged: list[_LineNode] = []
    for cur in ordered:
        if (
            not merged
            or cur.is_vertical
            or cur.is_multi_line
            or "\n" in cur.text
        ):
            merged.append(cur)
            continue
        prev = merged[-1]
        if prev.is_vertical or prev.is_multi_line or "\n" in prev.text:
            merged.append(cur)
            continue
        ph = max(6.0, float(prev.box[2] - prev.box[0]))
        ch = max(6.0, float(cur.box[2] - cur.box[0]))
        pcy = (prev.box[0] + prev.box[2]) / 2.0
        ccy = (cur.box[0] + cur.box[2]) / 2.0
        y_ov = min(prev.box[2], cur.box[2]) - max(prev.box[0], cur.box[0])
        fs_ratio = max(prev.font_size, cur.font_size) / max(1.0, min(prev.font_size, cur.font_size))
        x_gap = cur.box[1] - prev.box[3]
        if (
            abs(ccy - pcy) <= 0.55 * min(ph, ch)
            and y_ov >= 0.35 * min(ph, ch)
            and x_gap <= 18
            and cur.box[1] > prev.box[1] + 12
            and cur.box[3] > prev.box[3] + 10
            and fs_ratio <= 1.35
        ):
            prev_runs = list(prev.runs) if prev.runs else [TextRun(text=prev.text, color=prev.color_hex.lstrip("#"))]
            cur_runs = list(cur.runs) if cur.runs else [TextRun(text=cur.text, color=cur.color_hex.lstrip("#"))]
            sep = " " if (x_gap > 6 and prev.text[-1].isascii() and cur.text[0].isascii()) else ""
            if sep:
                cur_runs[0] = TextRun(text=sep + cur_runs[0].text, color=cur_runs[0].color)
            prev.runs = prev_runs + cur_runs
            prev.text = prev.text + sep + cur.text
            prev.box = [
                min(prev.box[0], cur.box[0]),
                min(prev.box[1], cur.box[1]),
                max(prev.box[2], cur.box[2]),
                max(prev.box[3], cur.box[3]),
            ]
            prev.font_size = min(prev.font_size, cur.font_size)
            prev.is_bold = prev.is_bold or cur.is_bold
        else:
            merged.append(cur)
    return merged


def _guard_vertical_overlap(nodes: list[_LineNode], slide_h_pt: float, slide_h_in: float) -> None:
    """Prevent headings and multi-line titles from vertically overlapping lines directly underneath."""
    for a in nodes:
        if a.is_vertical:
            continue
        nearest_top = 1000
        for b in nodes:
            if b is a or b.box[0] < a.box[0] + 14:
                continue
            x_overlap = min(a.box[3], b.box[3]) - max(a.box[1], b.box[1])
            min_w = min(a.box[3] - a.box[1], b.box[3] - b.box[1])
            if x_overlap >= max(8, min_w * 0.18) and b.box[0] < nearest_top:
                nearest_top = b.box[0]
        if nearest_top < 1000:
            avail_pt = (nearest_top - a.box[0]) / 1000.0 * slide_h_pt - 2.0
            if a.font_size >= 20.0 and avail_pt >= 16.0 and a.font_size * 1.24 > avail_pt:
                a.font_size = max(14.0, math.floor((avail_pt / 1.24) * 2.0) / 2.0)
            a.max_bottom_in = nearest_top / 1000.0 * slide_h_in - 0.015


def _guard_horizontal_bounds(nodes: list[_LineNode], slide_w_in: float) -> None:
    """Clamp right-hand textbox boundary against same-row neighboring columns/cards to prevent cross-column overflow."""
    for a in nodes:
        if a.is_vertical:
            continue
        ah = max(6, a.box[2] - a.box[0])
        nearest_left = 1000
        for b in nodes:
            if b is a or b.is_vertical:
                continue
            if b.box[1] <= a.box[1] + 24:
                continue
            bh = max(6, b.box[2] - b.box[0])
            y_ov = min(a.box[2], b.box[2]) - max(a.box[0], b.box[0])
            if y_ov >= min(ah, bh) * 0.30 and b.box[1] < nearest_left:
                nearest_left = b.box[1]
        if nearest_left < 1000:
            # Leave a clean margin before the next column/card's text (protects table vertical dividers too)
            gap_norm = max(3, min(10, (nearest_left - a.box[3]) // 2))
            a.max_right_in = max(
                (a.box[1] + 18) / 1000.0 * slide_w_in,
                (nearest_left - gap_norm) / 1000.0 * slide_w_in,
            )
        else:
            a.max_right_in = slide_w_in - 0.08


def _has_same_row_sibling(node: _LineNode, all_nodes: Sequence[_LineNode]) -> bool:
    cy = (node.box[0] + node.box[2]) / 2.0
    bh = max(8.0, float(node.box[2] - node.box[0]))
    for other in all_nodes:
        if other is node or abs(other.font_size - node.font_size) > 2.5:
            continue
        ocy = (other.box[0] + other.box[2]) / 2.0
        if abs(ocy - cy) <= bh * 0.65 and node.box[3] - 6 <= other.box[1] <= node.box[3] + 85:
            return True
    return False


def _cluster_body_paragraphs(nodes: list[_LineNode]) -> list[_ParagraphGroup]:
    """Merge consecutive left-aligned single-line body rows of matching typography into editable paragraphs."""
    ordered = sorted(nodes, key=lambda n: (n.box[0], n.box[1]))
    used = [False] * len(ordered)
    groups: list[_ParagraphGroup] = []

    for i, a in enumerate(ordered):
        if used[i]:
            continue
        used[i] = True
        bw = a.box[3] - a.box[1]
        if (
            a.is_vertical
            or a.is_multi_line
            or a.font_size >= 19.0
            or a.runs
            or "\n" in a.text
            or len(a.text) <= 3
            or bw < 85
            or _has_same_row_sibling(a, ordered)
        ):
            groups.append(_ParagraphGroup([a], a.font_size, a.is_bold, a.color_hex, a.runs))
            continue

        base_h = max(6.0, float(a.box[2] - a.box[0]))
        a_rgb = _rgb_tuple(a.color_hex)
        cluster = [a]
        avg_pitch: Optional[float] = None

        for j in range(i + 1, len(ordered)):
            if used[j]:
                continue
            b = ordered[j]
            prev = cluster[-1]
            if (
                b.is_vertical
                or b.is_multi_line
                or b.font_size >= 19.0
                or b.runs
                or "\n" in b.text
                or len(b.text) <= 2
                or b.is_bold != prev.is_bold
                or _has_same_row_sibling(b, ordered)
            ):
                continue
            bh = max(6.0, float(b.box[2] - b.box[0]))
            b_rgb = _rgb_tuple(b.color_hex)
            c_dist = math.sqrt(sum((a_rgb[k] - b_rgb[k]) ** 2 for k in range(3)))
            if (
                abs(bh - base_h) / base_h > 0.22
                or abs(b.font_size - a.font_size) > 1.8
                or abs(b.box[1] - a.box[1]) > 14
                or c_dist > 48.0
            ):
                continue
            prev_h = max(8.0, float(prev.box[2] - prev.box[0]))
            gap = b.box[0] - prev.box[2]
            x_ov = min(prev.box[3], b.box[3]) - max(prev.box[1], b.box[1])
            min_w = min(prev.box[3] - prev.box[1], b.box[3] - b.box[1])
            if gap < -4 or gap > prev_h * 1.65 or x_ov < min_w * 0.25:
                continue
            pitch = ((b.box[0] + b.box[2]) - (prev.box[0] + prev.box[2])) / 2.0
            if avg_pitch is not None and (pitch < avg_pitch * 0.65 or pitch > avg_pitch * 1.38):
                continue
            used[j] = True
            cluster.append(b)
            avg_pitch = pitch if avg_pitch is None else (avg_pitch + pitch) / 2.0

        sizes = sorted(n.font_size for n in cluster)
        med_size = sizes[len(sizes) // 2]
        groups.append(_ParagraphGroup(cluster, round(med_size * 2.0) / 2.0, a.is_bold, a.color_hex, None))

    return groups


def _apply_vertical_ea_text(text_frame) -> None:
    """Set PowerPoint East Asian vertical text attribute (`vert="eaVert"`) on bodyPr."""
    body_pr = text_frame._txBody.find(qn("a:bodyPr"))
    if body_pr is not None:
        body_pr.set("vert", "eaVert")


def _add_editable_text_layer(
    slide,
    ocr_items: Sequence[OCRTextItem],
    slide_w_in: float,
    slide_h_in: float,
    language: str = "zh",
    font_face: Optional[str] = None,
) -> int:
    """Add crisp native editable python-pptx textboxes onto a slide."""
    font_face = font_face or ("Arial" if language == "en" else "微软雅黑")
    slide_h_pt = slide_h_in * 72.0

    nodes: list[_LineNode] = []
    for item in ocr_items:
        if item.is_artistic or not item.bounding_box or len(item.bounding_box) != 4:
            continue
        text = (item.new_text or item.original_text or "").replace("\\n", "\n").strip()
        if not text:
            continue
        y1, x1, y2, x2 = item.bounding_box
        if x2 <= x1 or y2 <= y1:
            continue
        nodes.append(
            _LineNode(
                item=item,
                text=text,
                box=[y1, x1, y2, x2],
                font_size=float(item.font_size or 16.0),
                is_bold=(item.font_weight == "bold"),
                color_hex=item.font_color or "#1E293B",
                is_vertical=item.is_vertical,
                is_multi_line=bool(item.is_multi_line or "\n" in text),
                runs=item.runs,
            )
        )

    if not nodes:
        return 0

    _clamp_inflated_nodes(nodes, slide_w_in, slide_h_in)
    nodes = _merge_same_line_fragments(nodes)
    _guard_vertical_overlap(nodes, slide_h_pt, slide_h_in)
    _guard_horizontal_bounds(nodes, slide_w_in)
    groups = _cluster_body_paragraphs(nodes)
    align_map = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}
    added = 0

    for g in groups:
        if len(g.lines) == 1:
            ln = g.lines[0]
            bx = ln.box[1] / 1000.0 * slide_w_in
            by = ln.box[0] / 1000.0 * slide_h_in
            bw = (ln.box[3] - ln.box[1]) / 1000.0 * slide_w_in
            bh = (ln.box[2] - ln.box[0]) / 1000.0 * slide_h_in

            # Case 1A: Single OCRTextItem that wraps across multiple visual lines (e.g. dense table cells / card bodies)
            if not ln.is_vertical and ln.is_multi_line:
                avail_w = (ln.max_right_in - bx) if ln.max_right_in is not None else (slide_w_in - bx - 0.08)
                box_w = max(0.38, min(max(bw * 1.04, 0.45), max(0.38, avail_w)))
                # Gently scale 0.96x so Microsoft YaHei wraps within the same line count as rendered CJK glyphs
                wrapped_fs = max(7.0, math.floor(g.font_size * 0.96 * 2.0) / 2.0)
                box_y = max(0.0, by - wrapped_fs * 0.12 / 72.0)
                box_h = max(bh * 1.16, wrapped_fs * 2.6 / 72.0)
                if ln.max_bottom_in is not None and box_y + box_h > ln.max_bottom_in:
                    box_h = max(0.24, ln.max_bottom_in - box_y)

                tx_box = slide.shapes.add_textbox(Inches(bx), Inches(box_y), Inches(box_w), Inches(box_h))
                tf = tx_box.text_frame
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.word_wrap = True
                tf.vertical_anchor = MSO_ANCHOR.TOP

                sub_lines = [s for s in ln.text.split("\n") if s.strip()] or [ln.text]
                for s_idx, s_text in enumerate(sub_lines):
                    p = tf.paragraphs[0] if s_idx == 0 else tf.add_paragraph()
                    p.alignment = align_map.get(ln.item.text_align, PP_ALIGN.LEFT)
                    p.line_spacing = 1.15
                    r = p.add_run()
                    r.text = s_text
                    r.font.name = font_face
                    r.font.size = Pt(wrapped_fs)
                    r.font.bold = g.is_bold
                    r.font.color.rgb = _hex_to_rgbcolor(g.color_hex)
                added += 1
                continue

            # Case 1B: True single-line text or short badge/index label ('B1', 'P1', '编号', titles)
            render_fs = g.font_size
            w_units = sum(char_width_weight(ch) for ch in ln.text)
            est_text_w_in = w_units * render_fs * 1.06 / 72.0

            if not ln.is_vertical and ln.max_right_in is not None:
                avail_w = max(0.24, ln.max_right_in - bx)
                if len(ln.text) >= 5 and est_text_w_in > avail_w * 1.02:
                    # Gently step down font size so single-line table cells never cross column grid dividers
                    fitted_fs = math.floor((avail_w * 72.0 / max(1.0, w_units * 1.06)) * 2.0) / 2.0
                    render_fs = max(7.0, min(render_fs, fitted_fs))
                    est_text_w_in = w_units * render_fs * 1.06 / 72.0

            mid_y = by + bh / 2.0
            box_h = bh if ln.is_vertical else max(bh, render_fs * 1.35 / 72.0)
            box_y = by if ln.is_vertical else max(0.0, mid_y - box_h / 2.0)
            if not ln.is_vertical and ln.max_bottom_in is not None and box_y + box_h > ln.max_bottom_in:
                box_h = max(0.18, ln.max_bottom_in - box_y)
                if box_y + box_h > ln.max_bottom_in:
                    box_y = max(0.0, ln.max_bottom_in - box_h)

            if ln.is_vertical:
                box_w = max(bw, render_fs * 1.35 / 72.0)
                align_val = align_map.get(ln.item.text_align, PP_ALIGN.LEFT)
            elif len(ln.text) <= 3 and w_units <= 3.1:
                # Center short badge/pill/index codes ('B1', 'P1', '4', '编号') symmetrically over their detected center
                mid_x = bx + bw / 2.0
                box_w = max(bw * 1.15, est_text_w_in * 1.25, 0.28)
                bx = max(0.0, mid_x - box_w / 2.0)
                align_val = PP_ALIGN.CENTER
            else:
                avail_w = (ln.max_right_in - bx) if ln.max_right_in is not None else (slide_w_in - bx - 0.05)
                box_w = min(max(bw * 1.08, est_text_w_in, 0.28), max(0.28, avail_w))
                align_val = align_map.get(ln.item.text_align, PP_ALIGN.LEFT)

            needs_wrap = (not ln.is_vertical) and len(ln.text) >= 10 and (est_text_w_in > box_w * 1.03)
            if needs_wrap:
                box_h = max(box_h, render_fs * 2.65 / 72.0)
                box_y = by

            tx_box = slide.shapes.add_textbox(Inches(bx), Inches(box_y), Inches(box_w), Inches(box_h))
            tf = tx_box.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.word_wrap = needs_wrap
            tf.vertical_anchor = MSO_ANCHOR.TOP if needs_wrap else MSO_ANCHOR.MIDDLE
            if ln.is_vertical:
                _apply_vertical_ea_text(tf)

            p = tf.paragraphs[0]
            p.alignment = align_val
            if g.runs and len(g.runs) >= 2:
                for run_spec in g.runs:
                    r = p.add_run()
                    r.text = run_spec.text
                    r.font.name = font_face
                    r.font.size = Pt(render_fs)
                    r.font.bold = g.is_bold
                    r.font.color.rgb = _hex_to_rgbcolor(run_spec.color)
            else:
                r = p.add_run()
                r.text = ln.text
                r.font.name = font_face
                r.font.size = Pt(render_fs)
                r.font.bold = g.is_bold
                r.font.color.rgb = _hex_to_rgbcolor(g.color_hex)
            added += 1
        else:
            first, last = g.lines[0], g.lines[-1]
            min_x = min(ln.box[1] for ln in g.lines)
            max_x = max(ln.box[3] for ln in g.lines)
            pitches = [
                (((g.lines[k].box[0] + g.lines[k].box[2]) - (g.lines[k - 1].box[0] + g.lines[k - 1].box[2])) / 2.0)
                / 1000.0
                * slide_h_pt
                for k in range(1, len(g.lines))
            ]
            avg_pitch_pt = max(g.font_size * 1.15, sum(pitches) / max(1, len(pitches)))
            line_mult = max(0.95, min(2.4, round(avg_pitch_pt / (g.font_size * 1.21), 2)))

            max_est_w_in = (
                max(sum(char_width_weight(ch) for ch in ln.text) for ln in g.lines) * g.font_size * 1.08 / 72.0
            )
            bx = min_x / 1000.0 * slide_w_in
            bw = max((max_x - min_x) / 1000.0 * slide_w_in * 1.12, max_est_w_in, 0.6)
            top_in = first.box[0] / 1000.0 * slide_h_in
            bot_in = last.box[2] / 1000.0 * slide_h_in
            box_y = max(0.0, top_in - g.font_size * 0.16 / 72.0)
            box_h = max(bot_in - box_y + g.font_size * 0.5 / 72.0, avg_pitch_pt * len(g.lines) / 72.0)

            tx_box = slide.shapes.add_textbox(Inches(bx), Inches(box_y), Inches(bw), Inches(box_h))
            tf = tx_box.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.word_wrap = True
            tf.vertical_anchor = MSO_ANCHOR.TOP

            for idx, ln in enumerate(g.lines):
                p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
                p.alignment = PP_ALIGN.LEFT
                p.line_spacing = line_mult
                r = p.add_run()
                r.text = ln.text
                r.font.name = font_face
                r.font.size = Pt(g.font_size)
                r.font.bold = g.is_bold
                r.font.color.rgb = _hex_to_rgbcolor(g.color_hex)
            added += 1

    return added


def _inject_cover_thumbnail(pptx_path: Path, cover_image_bytes: bytes) -> None:
    """Inject a crisp 960x540 JPEG cover thumbnail into the OOXML .pptx package."""
    try:
        im = open_image_rgb(cover_image_bytes)
        scale = min(960 / im.width, 540 / im.height)
        nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
        thumb_canvas = Image.new("RGB", (960, 540), (255, 255, 255))
        thumb_canvas.paste(im.resize((nw, nh), Image.Resampling.LANCZOS), ((960 - nw) // 2, (540 - nh) // 2))
        thumb_bytes = image_to_bytes(thumb_canvas, fmt="JPEG", quality=90)

        import os
        import tempfile
        from lxml import etree as _let

        fd, tmp_name = tempfile.mkstemp(prefix=f".{pptx_path.name}.", suffix=".tmp", dir=str(pptx_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "_rels/.rels":
                        rels_root = _let.fromstring(data)
                        used_ids = set()
                        for rel in list(rels_root):
                            if rel.attrib.get("Type") == THUMB_REL_TYPE:
                                rels_root.remove(rel)
                            else:
                                used_ids.add(rel.attrib.get("Id", ""))
                        rid = "rIdThumbnail"
                        suffix = 1
                        while rid in used_ids:
                            rid = f"rIdThumbnail{suffix}"
                            suffix += 1
                        ns = rels_root.nsmap.get(None)
                        tag = f"{{{ns}}}Relationship" if ns else "Relationship"
                        new_rel = _let.Element(tag, Id=rid, Type=THUMB_REL_TYPE, Target="docProps/thumbnail.jpeg")
                        rels_root.append(new_rel)
                        data = _let.tostring(rels_root, xml_declaration=True, encoding="UTF-8", standalone=True)
                    elif item.filename == "[Content_Types].xml":
                        ct_root = _let.fromstring(data)
                        has_jpeg = any(
                            el.attrib.get("Extension", "").lower() == "jpeg"
                            for el in ct_root
                            if el.tag.endswith("Default")
                        )
                        if not has_jpeg:
                            ns = ct_root.nsmap.get(None)
                            tag = f"{{{ns}}}Default" if ns else "Default"
                            ct_root.append(_let.Element(tag, Extension="jpeg", ContentType="image/jpeg"))
                            data = _let.tostring(ct_root, xml_declaration=True, encoding="UTF-8", standalone=True)
                    elif item.filename == "docProps/thumbnail.jpeg":
                        continue
                    zout.writestr(item, data)
                zout.writestr("docProps/thumbnail.jpeg", thumb_bytes)
            os.replace(tmp_path, pptx_path)
        finally:
            tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        logger.warning("Could not inject PPTX cover thumbnail: %s", exc)


# ---------------------------------------------------------------------------
# Public Export APIs
# ---------------------------------------------------------------------------


def inject_brand_logo_to_pptx(
    pptx_path: Path,
    logo_path: Path,
    *,
    position: str = "top-right",
    max_width_in: float = 1.35,
    max_height_in: float = 0.45,
    margin_in: float = 0.25,
) -> Path:
    """Stamp a corporate Brand Kit logo cleanly onto every slide of a generated .pptx."""
    if not logo_path.exists() or position == "none":
        return pptx_path
    try:
        logo_bytes = logo_path.read_bytes()
        with Image.open(io.BytesIO(logo_bytes)) as im:
            iw, ih = max(1, im.width), max(1, im.height)
        ratio = iw / float(ih)
        w_in = max_width_in
        h_in = w_in / ratio
        if h_in > max_height_in:
            h_in = max_height_in
            w_in = h_in * ratio

        prs = Presentation(str(pptx_path))
        slide_w = prs.slide_width / 914400.0
        slide_h = prs.slide_height / 914400.0

        if position == "top-left":
            left, top = margin_in, margin_in
        elif position == "bottom-left":
            left, top = margin_in, max(margin_in, slide_h - h_in - margin_in)
        elif position == "bottom-right":
            left, top = max(margin_in, slide_w - w_in - margin_in), max(margin_in, slide_h - h_in - margin_in)
        else:  # top-right
            left, top = max(margin_in, slide_w - w_in - margin_in), margin_in

        for slide in prs.slides:
            slide.shapes.add_picture(
                io.BytesIO(logo_bytes),
                Inches(left),
                Inches(top),
                width=Inches(w_in),
                height=Inches(h_in),
            )
        prs.save(str(pptx_path))
    except Exception as exc:
        logger.warning("Brand Kit logo injection skipped: %s", exc)
    return pptx_path


def export_editable_pptx(
    slides_payload: Sequence[dict],
    output_path: Path,
    *,
    options: DeckOptions,
    title: str = "Gemini PPT Studio",
    gemini: Optional[GeminiService] = None,
    use_ai_inpaint: bool = True,
    font_face: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> Path:
    """
    Build a native editable-text .pptx from generated slide images.

    Each item in `slides_payload` accepts:
      - `image_bytes`: bytes (original generated slide)
      - `ocr_items`: Optional[list[OCRTextItem]] (if omitted, runs Gemini OCR automatically)
      - `erased_image_bytes`: Optional[bytes] (if omitted, runs hard-mask anti-hallucination erasure)
    """
    prs = Presentation()
    w_in, h_in = slide_dimensions_inches(options.aspect_ratio)
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title

    blank_layout = prs.slide_layouts[6]
    total = len(slides_payload)
    cover_bytes: Optional[bytes] = None

    font_face = font_face or ("Arial" if options.language == "en" else "微软雅黑")

    for idx, entry in enumerate(slides_payload):
        orig_bytes: Optional[bytes] = entry.get("image_bytes")
        has_hybrid = bool(entry.get("hybrid_spec"))
        has_svg = bool(entry.get("svg_text"))
        if not has_hybrid and not has_svg and not orig_bytes:
            continue
        if cover_bytes is None and orig_bytes:
            cover_bytes = orig_bytes

        slide = prs.slides.add_slide(blank_layout)

        # Route 1: 100% Native Hybrid Slide (Native PowerPoint `<a:tbl>` Table + Native Cards + RGBA Cutout Layer)
        if has_hybrid:
            add_hybrid_slide_to_pptx(
                slide,
                entry["hybrid_spec"],
                palette=options.color_palette,
                slide_w_in=w_in,
                slide_h_in=h_in,
                font_face=font_face,
            )
            if progress_cb:
                progress_cb(idx + 1, total, f"第 {idx + 1}/{total} 页：已组装原生表格/卡片 + 透明 RGBA 插画图层")
            continue

        # Route 2: 100% Native Vector Shape Slide compiled directly from Nano Banana 3 `svg_layering`
        if has_svg:
            add_svg_as_native_pptx_shapes(
                slide,
                entry["svg_text"],
                slide_w_in=w_in,
                slide_h_in=h_in,
                font_face=font_face,
            )
            if progress_cb:
                progress_cb(idx + 1, total, f"第 {idx + 1}/{total} 页：已直译 100% 原生 PPT 矢量形状与文本框（零位图）")
            continue

        # Route 3: Full-Canvas Raster Poster Slide (OCR + Container-Safe Anti-Hallucination Erasure + TextBoxes)
        assert orig_bytes is not None
        ocr_items: list[OCRTextItem] = list(entry.get("ocr_items") or [])
        if not ocr_items and gemini is not None:
            if progress_cb:
                progress_cb(idx, total, f"第 {idx + 1}/{total} 页：Gemini 多模态 OCR 识字与排版解析中…")
            ocr_items = extract_slide_ocr(gemini, orig_bytes, aspect_ratio=options.aspect_ratio)
        elif ocr_items and not entry.get("ocr_refined"):
            ocr_items = refine_ocr_items_from_pixels(orig_bytes, ocr_items, slide_w_in=w_in, slide_h_in=h_in)

        erased_bytes: Optional[bytes] = entry.get("erased_image_bytes")
        if erased_bytes is None:
            if progress_cb:
                progress_cb(idx, total, f"第 {idx + 1}/{total} 页：无痕擦除文字并构建干净底图…")
            erased_bytes = erase_slide_text(
                gemini,
                orig_bytes,
                ocr_items,
                aspect_ratio=options.aspect_ratio,
                image_size=options.image_size,
                use_ai_inpaint=use_ai_inpaint,
            )

        slide.shapes.add_picture(io.BytesIO(erased_bytes), Inches(0), Inches(0), width=Inches(w_in), height=Inches(h_in))
        _add_editable_text_layer(slide, ocr_items, w_in, h_in, language=options.language, font_face=font_face)
        if progress_cb:
            progress_cb(idx + 1, total, f"第 {idx + 1}/{total} 页：已写入无痕擦字底图与原生可编辑文本框")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    if cover_bytes:
        _inject_cover_thumbnail(output_path, cover_bytes)
    return output_path


def export_image_pptx(
    slide_images: Sequence[bytes],
    output_path: Path,
    *,
    aspect_ratio: str = "16:9",
    title: str = "Gemini PPT Studio",
) -> Path:
    """Fast lossless image-only .pptx export with cover thumbnail injection."""
    prs = Presentation()
    w_in, h_in = slide_dimensions_inches(aspect_ratio)
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title

    blank_layout = prs.slide_layouts[6]
    for img_bytes in slide_images:
        slide = prs.slides.add_slide(blank_layout)
        slide.shapes.add_picture(io.BytesIO(img_bytes), Inches(0), Inches(0), width=Inches(w_in), height=Inches(h_in))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    if slide_images:
        _inject_cover_thumbnail(output_path, slide_images[0])
    return output_path


def export_pdf(
    slide_images: Sequence[bytes],
    output_path: Path,
    *,
    aspect_ratio: str = "16:9",
) -> Path:
    """Export generated slides to a crisp landscape multi-page PDF via PyMuPDF."""
    w_in, h_in = slide_dimensions_inches(aspect_ratio)
    w_pt, h_pt = w_in * 72.0, h_in * 72.0
    doc = fitz.open()
    try:
        for raw in slide_images:
            page = doc.new_page(width=w_pt, height=h_pt)
            page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), stream=raw)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(output_path))
    finally:
        doc.close()
    return output_path
