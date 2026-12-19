"""Poster-Layer Editable PPTX pipeline (`poster_layer_pptx`).

Design goal (inspired by how `ai.pptcool.com` achieves "looks like the original
poster, yet the text is editable"):

  The visual fidelity problem with "erase text -> flat fill -> textbox" is that
  erased regions leave visible patches. And the visual beauty problem with
  "regenerate the page as SVG shapes" is that native shapes never look as good
  as an AI-rendered poster.

  This module keeps 100% of the original poster's pixels and only *opens a
  transparent window* over the text:

    layer 0 (bottom): prefill RGB canvas  (same pixels with text areas
                       filled by a container-safe local-gradient fill)
    layer 1 (middle): original 2K poster with the text mask punched to
                       alpha = 0  (so the prefill shows through where text was)
    layer 2 (top):    genuine editable native TextBoxes at the same positions

  Result: the page looks IDENTICAL to the original poster (no patch, no
  residue, no font substitution), every text block is editable, and the
  background plate is a real picture the user can hide/replace.

The transparent "cut-out" poster image is the same trick pptcool uses for its
per-element slices, but done as ONE alpha-masked full-page image (simpler,
more robust, and keeps all decoration/icons/cards pixel-perfect).

Public API:
  - `build_transparent_text_layer(poster_rgb_bytes, ocr_items) -> (poster_rgba_bytes, prefill_rgb_bytes)`
  - `export_poster_layer_pptx(...) -> PosterLayerResult`
  - `audit_poster_layer_pptx(pptx_path, ...) -> PptxAudit` (reuses native_restyle's audit)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from .export_pptx import (
    _add_editable_text_layer,
    extract_slide_ocr,
    slide_dimensions_inches,
)
from .image_ops import _build_container_safe_mask_and_prefill_arrays
from .native_restyle import PptxAudit, audit_native_pptx
from .notes_exporter import inject_speaker_notes_to_pptx
from .schemas import DeckOptions, OCRTextItem, SlideCard

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Core image layer construction
# ---------------------------------------------------------------------------


def build_transparent_text_layer(
    poster_bytes: bytes,
    ocr_items: Sequence[OCRTextItem],
) -> tuple[bytes, bytes]:
    """Given the original poster PNG bytes and OCR items, return:

      - `poster_rgba_png`: the poster with every editable-text region punched
        to alpha = 0 (all other pixels fully opaque, 100% unmodified).
      - `prefill_rgb_png`: an RGB canvas where those regions are filled by the
        container-safe local-gradient prefill (used as the bottom layer so the
        transparent windows show a seamless colour instead of a hole).

    If there are no editable OCR items, returns the original bytes for both
    (so the poster shows unchanged).
    """
    if not poster_bytes:
        return poster_bytes, poster_bytes

    img = Image.open(__import__("io").BytesIO(poster_bytes)).convert("RGB")
    editable = [
        it for it in ocr_items
        if not getattr(it, "is_artistic", False) and it.bounding_box and len(it.bounding_box) == 4
    ]
    if not editable:
        # nothing to punch -> return the original image for both layers
        rgb = img.convert("RGB")
        return _to_png_bytes(rgb.convert("RGBA")), _to_png_bytes(rgb)

    mask_arr, pre_arr, _ = _build_container_safe_mask_and_prefill_arrays(img, editable)
    # mask_arr: 0 = untouched, >0 = text region (container-safe)
    prefill_img = Image.fromarray(pre_arr.astype("uint8"), mode="RGB")
    orig_arr = __import__("numpy").asarray(img.convert("RGB"), dtype="uint8")
    alpha = __import__("numpy").where(mask_arr > 0, 0, 255).astype("uint8")
    rgba_arr = __import__("numpy").dstack([orig_arr, alpha])
    poster_rgba = Image.fromarray(rgba_arr, mode="RGBA")
    return _to_png_bytes(poster_rgba), _to_png_bytes(prefill_img)


def _to_png_bytes(im: Image.Image) -> bytes:
    import io as _io
    buf = _io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Audit (thin wrapper around native_restyle audit for a poster-layer deck)
# ---------------------------------------------------------------------------


@dataclass
class PosterLayerResult:
    pptx_path: Path
    audit: PptxAudit
    page_stats: list[dict[str, Any]] = field(default_factory=list)
    notes_expected: int = 0


def audit_poster_layer_pptx(
    pptx_path: Path,
    *,
    expected_slides: Optional[int] = None,
    expected_notes: Optional[int] = None,
) -> PptxAudit:
    """Poster-layer pages legitimately contain a full-page picture (the poster) plus editable text."""
    return _audit_poster_layer_relaxed(pptx_path, expected_slides=expected_slides, expected_notes=expected_notes)


def _audit_poster_layer_relaxed(
    pptx_path: Path,
    *,
    expected_slides: Optional[int] = None,
    expected_notes: Optional[int] = None,
) -> PptxAudit:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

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
    tol = Inches(0.05)

    for idx, slide in enumerate(prs.slides, start=1):
        pics = 0
        shapes = 0
        textboxes = 0
        for sh in slide.shapes:
            try:
                st = sh.shape_type
            except Exception:
                st = None
            if st == MSO_SHAPE_TYPE.PICTURE:
                pics += 1
            else:
                shapes += 1
            if sh.has_text_frame and sh.text_frame.text.strip():
                textboxes += 1
            try:
                if (
                    sh.left is not None and sh.top is not None
                    and (
                        sh.left < -tol * 4 or sh.top < -tol * 4
                        or sh.left + sh.width > slide_w + tol * 4
                        or sh.top + sh.height > slide_h + tol * 4
                    )
                ):
                    audit.out_of_bounds_shapes.append(f"P{idx}:{getattr(sh, 'name', 'shape')}")
            except Exception:
                pass
        audit.picture_total += pics
        audit.native_shape_total += shapes
        audit.textbox_total += textboxes
        # Poster-layer page requires at least one editable textbox
        if textboxes < 1:
            audit.issues.append(f"第 {idx} 页可编辑文本框过少（{textboxes} 个）")
        try:
            if slide.has_notes_slide and (slide.notes_slide.notes_text_frame.text or "").strip():
                audit.notes_present += 1
        except Exception:
            pass

    audit.notes_expected = int(expected_notes) if expected_notes is not None else 0
    if expected_notes is not None and audit.notes_present < expected_notes:
        audit.issues.append(f"演讲备注缺失：期望 {expected_notes}，实际 {audit.notes_present}")
    return audit


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def export_poster_layer_pptx(
    slides: Sequence[SlideCard],
    output_path: Path,
    *,
    options: DeckOptions,
    title: str = "Gemini PPT Studio",
    font_face: Optional[str] = None,
    ocr_provider: Optional[Callable[[SlideCard, bytes], list[OCRTextItem]]] = None,
    poster_provider: Optional[Callable[[SlideCard], Optional[bytes]]] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> PosterLayerResult:
    """Build a poster-layer `.pptx`.

    For each slide we need the *original generated poster image* (already
    available via `slide.generated_image_path` or `poster_provider`) and its
    OCR items (`slide.ocr_items` or `ocr_provider`).

    Per-page:
      layer 0 = prefill RGB (seamless colour where text was)
      layer 1 = original poster with text mask punched transparent
      layer 2 = native editable TextBoxes via `_add_editable_text_layer`
    """
    w_in, h_in = slide_dimensions_inches(options.aspect_ratio)
    face = font_face or ("Arial" if options.language == "en" else "微软雅黑")

    prs = Presentation()
    prs.slide_width = Inches(w_in)
    prs.slide_height = Inches(h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title
    blank = prs.slide_layouts[6]

    total = len(slides)
    page_stats: list[dict[str, Any]] = []
    notes_count = 0

    for idx, slide in enumerate(slides):
        if progress_cb:
            progress_cb(idx, total, f"正在生成海报分层页 {idx + 1}/{total}…")

        poster_bytes: Optional[bytes] = None
        if poster_provider is not None:
            poster_bytes = poster_provider(slide)
        if not poster_bytes and slide.generated_image_path and Path(slide.generated_image_path).exists():
            poster_bytes = Path(slide.generated_image_path).read_bytes()
        if not poster_bytes:
            logger.warning("poster_layer: no generated image for slide %s", slide.id)
            page_stats.append({"page_id": slide.id, "mode": "missing", "editable": 0})
            continue

        slide_obj = prs.slides.add_slide(blank)

        ocr_items: list[OCRTextItem] = list(slide.ocr_items or [])
        if not ocr_items and ocr_provider is not None:
            try:
                ocr_items = list(ocr_provider(slide, poster_bytes) or [])
            except Exception as exc:
                logger.warning("poster_layer OCR failed for slide %s: %s", slide.id, exc)
                ocr_items = []

        mask_ok = True
        try:
            poster_rgba, prefill_rgb = build_transparent_text_layer(poster_bytes, ocr_items)
        except Exception as exc:
            logger.warning("poster_layer mask build failed for slide %s: %s", slide.id, exc)
            mask_ok = False
            poster_rgba, prefill_rgb = poster_bytes, poster_bytes
            ocr_items = []  # avoid ghost double-text on un-punched poster

        if not mask_ok:
            import io as _io
            slide_obj.shapes.add_picture(_io.BytesIO(poster_bytes), 0, 0, width=Inches(w_in), height=Inches(h_in))
            page_stats.append({"page_id": slide.id, "mode": "poster_fallback_no_mask", "editable": 0})
            continue

        # Layer 0: prefill canvas (seamless colour behind the punched windows)
        import io as _io
        slide_obj.shapes.add_picture(
            _io.BytesIO(prefill_rgb), 0, 0, width=Inches(w_in), height=Inches(h_in)
        )
        # Layer 1: original poster with transparent text windows
        slide_obj.shapes.add_picture(
            _io.BytesIO(poster_rgba), 0, 0, width=Inches(w_in), height=Inches(h_in)
        )
        # Layer 2: native editable text layer
        added = 0
        if ocr_items:
            try:
                added = _add_editable_text_layer(
                    slide_obj, ocr_items, w_in, h_in,
                    language=options.language, font_face=face,
                )
            except Exception as exc:
                logger.warning("poster_layer text layer failed for slide %s: %s", slide.id, exc)
        page_stats.append(
            {
                "page_id": slide.id,
                "mode": "poster_layer",
                "ocr_items": len(ocr_items),
                "textboxes": added,
            }
        )
        if (slide.speaker_notes or "").strip():
            notes_count += 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))

    notes = [(s.speaker_notes or "") for s in slides]
    if any(n.strip() for n in notes):
        try:
            inject_speaker_notes_to_pptx(output_path, notes)
        except Exception as exc:
            logger.warning("poster_layer notes injection failed: %s", exc)

    if progress_cb:
        progress_cb(total, total, "海报分层页已写盘，正在回读校验…")

    audit = audit_poster_layer_pptx(
        output_path,
        expected_slides=total,
        expected_notes=notes_count or None,
    )
    return PosterLayerResult(
        pptx_path=output_path,
        audit=audit,
        page_stats=page_stats,
        notes_expected=notes_count,
    )
