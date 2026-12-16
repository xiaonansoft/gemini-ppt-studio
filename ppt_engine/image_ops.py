"""Pure Pillow + NumPy computer-vision, palette, masking, and compositing operations."""

from __future__ import annotations

import io
import math
import re
from pathlib import Path
from typing import Iterable, Optional, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .prompts import GENERIC_ICON_PATTERN
from .schemas import (
    ASSET_TYPE_LABELS,
    ColorPalette,
    DetectedVisualAssetSchema,
    OCRTextItem,
    PageRole,
    StyleRegion,
    TextRun,
    VisualAsset,
)


def open_image_rgb(raw_bytes: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw_bytes))
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    return img.convert("RGB")


def image_to_bytes(img: Image.Image, fmt: str = "PNG", quality: int = 94) -> bytes:
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def resize_for_vision(raw_bytes: bytes, max_side: int = 1280, quality: int = 86) -> bytes:
    img = open_image_rgb(raw_bytes)
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    return image_to_bytes(img, fmt="JPEG", quality=quality)


def check_image_integrity(raw_bytes: bytes) -> bool:
    """Reject tiny, unreadable, or bottom-band black-corrupted generated images."""
    try:
        img = open_image_rgb(raw_bytes)
        w, h = img.size
        if w < 64 or h < 64:
            return False
        small = img.resize((100, max(10, int(h / w * 100))), Image.Resampling.BILINEAR)
        arr = np.asarray(small)
        row = arr[int(arr.shape[0] * 0.9)]
        near_black = np.all(row < 5, axis=1)
        if float(near_black.mean()) > 0.96 and float(arr.mean()) > 30:
            return False
        return True
    except Exception:
        return False


def _rgb_to_hex(r: float, g: float, b: float) -> str:
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, int(round(r)))),
        max(0, min(255, int(round(g)))),
        max(0, min(255, int(round(b)))),
    )


def _hex_to_rgb(hex_color: str, default: tuple[int, int, int] = (30, 41, 59)) -> tuple[int, int, int]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(ch * 2 for ch in s)
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return default


def _rgb_to_hsl(r: int, g: int, b: int) -> tuple[float, float, float]:
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    l = (mx + mn) / 2.0
    if mx == mn:
        return 0.0, 0.0, l
    d = mx - mn
    s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == rf:
        h = (gf - bf) / d + (6.0 if gf < bf else 0.0)
    elif mx == gf:
        h = (bf - rf) / d + 2.0
    else:
        h = (rf - gf) / d + 4.0
    return h / 6.0, s, l


def _color_dist(c1: Sequence[float], c2: Sequence[float]) -> float:
    return math.sqrt((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)


def make_palette_swatch_png(palette: ColorPalette) -> bytes:
    """Create a 300x100 three-zone color swatch strip (50% canvas, 35% main, 15% accent)."""
    img = Image.new("RGB", (300, 100), _hex_to_rgb(palette.secondary, (255, 255, 255)))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 150, 100], fill=_hex_to_rgb(palette.secondary, (255, 255, 255)))
    draw.rectangle([150, 0, 255, 100], fill=_hex_to_rgb(palette.main, (30, 58, 138)))
    draw.rectangle([255, 0, 300, 100], fill=_hex_to_rgb(palette.accent, (249, 115, 22)))
    return image_to_bytes(img, fmt="PNG")


def extract_palette_local(raw_bytes: bytes) -> ColorPalette:
    """Fast local heuristic extraction of (main, secondary/canvas, accent) from a slide image."""
    img = open_image_rgb(raw_bytes).resize((120, 120), Image.Resampling.BILINEAR)
    arr = np.asarray(img, dtype=np.int32)
    step = 12
    q = np.clip(np.round(arr / step) * step, 0, 255).astype(np.int32)

    counts: dict[tuple[int, int, int], int] = {}
    edge_counts: dict[tuple[int, int, int], int] = {}
    margin = 6
    h, w, _ = q.shape
    for y in range(h):
        for x in range(w):
            key = (int(q[y, x, 0]), int(q[y, x, 1]), int(q[y, x, 2]))
            counts[key] = counts.get(key, 0) + 1
            if x < margin or x >= w - margin or y < margin or y >= h - margin:
                edge_counts[key] = edge_counts.get(key, 0) + 1

    if not counts:
        return ColorPalette()

    total = sum(counts.values())
    entries = []
    for (r, g, b), cnt in counts.items():
        h_val, s_val, l_val = _rgb_to_hsl(r, g, b)
        entries.append({"rgb": (r, g, b), "h": h_val, "s": s_val, "l": l_val, "count": cnt})
    entries.sort(key=lambda e: e["count"], reverse=True)

    edge_sorted = sorted(edge_counts.items(), key=lambda kv: kv[1], reverse=True)
    bg_rgb = edge_sorted[0][0] if edge_sorted else entries[0]["rgb"]
    bg_h, bg_s, bg_l = _rgb_to_hsl(*bg_rgb)
    bg_ratio = (edge_sorted[0][1] / max(1, sum(edge_counts.values()))) if edge_sorted else 1.0

    light_candidates = [e for e in entries if e["l"] > 0.82 and e["s"] < 0.28 and e["count"] / total > 0.08]
    if bg_l < 0.35 and light_candidates and (counts.get(bg_rgb, 0) / total) < 0.18 and bg_ratio < 0.55:
        bg_rgb = light_candidates[0]["rgb"]
        bg_h, bg_s, bg_l = _rgb_to_hsl(*bg_rgb)
    if bg_l > 0.93:
        bg_rgb = (255, 255, 255)

    main_candidates = [e for e in entries if _color_dist(e["rgb"], bg_rgb) > 50]
    main_candidates.sort(key=lambda e: e["count"] * (e["s"] + 0.15), reverse=True)
    main_rgb = main_candidates[0]["rgb"] if main_candidates else bg_rgb

    accent_candidates = [
        e for e in entries
        if e["s"] > 0.2 and 0.15 < e["l"] < 0.92
        and _color_dist(e["rgb"], bg_rgb) > 55
        and _color_dist(e["rgb"], main_rgb) > 45
    ]
    accent_candidates.sort(
        key=lambda e: e["count"] * (0.25 + (max(e["rgb"]) - min(e["rgb"])) / 255.0),
        reverse=True,
    )
    if accent_candidates:
        accent_rgb = accent_candidates[0]["rgb"]
    else:
        _, _, ml = _rgb_to_hsl(*main_rgb)
        accent_rgb = (255, 255, 255) if ml < 0.5 else (79, 70, 229)

    return ColorPalette(
        main=_rgb_to_hex(*main_rgb),
        secondary=_rgb_to_hex(*bg_rgb),
        accent=_rgb_to_hex(*accent_rgb),
    )


def infer_background_tone(palette: Optional[ColorPalette]) -> Optional[str]:
    if not palette:
        return None
    r, g, b = _hex_to_rgb(palette.secondary, (255, 255, 255))
    luma = r * 0.299 + g * 0.587 + b * 0.114
    return "dark" if luma < 138 else "light"


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    inter_y1 = max(a[0], b[0])
    inter_x1 = max(a[1], b[1])
    inter_y2 = min(a[2], b[2])
    inter_x2 = min(a[3], b[3])
    inter = max(0.0, inter_y2 - inter_y1) * max(0.0, inter_x2 - inter_x1)
    if inter <= 0:
        return 0.0
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def bbox_overlap_min(a: Sequence[float], b: Sequence[float]) -> float:
    inter_y1 = max(a[0], b[0])
    inter_x1 = max(a[1], b[1])
    inter_y2 = min(a[2], b[2])
    inter_x2 = min(a[3], b[3])
    inter = max(0.0, inter_y2 - inter_y1) * max(0.0, inter_x2 - inter_x1)
    if inter <= 0:
        return 0.0
    min_area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / min_area if min_area > 0 else 0.0


# ---------------------------------------------------------------------------
# Original Slide Visual Asset Extraction & Lossless PhotoRestore
# ---------------------------------------------------------------------------


def crop_visual_assets(
    source_bytes: bytes,
    detected: Sequence[DetectedVisualAssetSchema],
    out_dir: Path,
    prefix: str = "asset",
) -> list[VisualAsset]:
    """Filter generic decorative icons, dedupe overlapping boxes, and crop real assets."""
    if not detected:
        return []
    valid_types = {"photo", "document_screenshot", "scientific_diagram", "logo", "product", "map"}
    candidates: list[dict] = []
    for item in detected:
        raw_type = (item.type or "").strip().lower()
        if item.is_generic_decorative_icon or raw_type == "generic_decorative_icon":
            continue
        if GENERIC_ICON_PATTERN.search(item.label or ""):
            continue
        norm_type = "logo" if raw_type == "brand_logo" else raw_type
        if norm_type == "logo" and not item.has_brand_name_or_unique_emblem:
            continue
        final_type = norm_type if norm_type in valid_types else "photo"
        if not item.bounding_box or len(item.bounding_box) != 4:
            continue
        y1, x1, y2, x2 = [max(0, min(1000, int(round(v)))) for v in item.bounding_box]
        bw, bh = x2 - x1, y2 - y1
        area_ratio = (bw * bh) / 1_000_000.0
        if bw < 20 or bh < 20 or area_ratio > 0.82:
            continue
        candidates.append(
            {
                "type": final_type,
                "label": (item.label or ASSET_TYPE_LABELS[final_type]).strip()[:32],
                "associated_text": (item.associated_text or "").strip()[:40],
                "box": [y1, x1, y2, x2],
            }
        )

    deduped: list[dict] = []
    for c in candidates:
        if any(bbox_iou(existing["box"], c["box"]) > 0.65 for existing in deduped):
            continue
        deduped.append(c)
        if len(deduped) >= 10:
            break

    if not deduped:
        return []

    src_img = open_image_rgb(source_bytes)
    w, h = src_img.size
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[VisualAsset] = []

    for idx, c in enumerate(deduped):
        y1, x1, y2, x2 = c["box"]
        tight = c["type"] in ("photo", "document_screenshot", "product")
        pad_x = 0 if tight else int(round(w * 0.012))
        pad_y = 0 if tight else int(round(h * 0.012))
        left = max(0, int(math.floor(x1 / 1000.0 * w)) - pad_x)
        top = max(0, int(math.floor(y1 / 1000.0 * h)) - pad_y)
        right = min(w, int(math.ceil(x2 / 1000.0 * w)) + pad_x)
        bottom = min(h, int(math.ceil(y2 / 1000.0 * h)) + pad_y)
        if right - left < 24 or bottom - top < 24:
            continue
        crop = src_img.crop((left, top, right, bottom))
        max_dim = 768 if len(deduped) > 4 else 1280
        if max(crop.size) > max_dim:
            scale = max_dim / max(crop.size)
            crop = crop.resize((max(1, int(crop.width * scale)), max(1, int(crop.height * scale))), Image.Resampling.LANCZOS)
        use_png = c["type"] in ("logo", "scientific_diagram", "document_screenshot")
        ext = "png" if use_png else "jpg"
        out_path = out_dir / f"{prefix}_{idx:02d}_{c['type']}.{ext}"
        if use_png:
            crop.save(out_path, format="PNG")
        else:
            crop.save(out_path, format="JPEG", quality=92 if len(deduped) <= 4 else 88)
        results.append(
            VisualAsset(
                type=c["type"],
                type_label=ASSET_TYPE_LABELS.get(c["type"], "照片/实景图"),
                label=c["label"],
                associated_text=c["associated_text"],
                bounding_box=c["box"],
                cropped_path=str(out_path),
            )
        )
    return results


def restore_photos_lossless(
    generated_bytes: bytes,
    assets: Sequence[VisualAsset],
    placements: Sequence[dict],
) -> tuple[bytes, int]:
    """Composite original high-res photos back into the newly generated slide (PhotoRestore)."""
    if not assets or not placements:
        return generated_bytes, 0

    base = open_image_rgb(generated_bytes).convert("RGBA")
    bw, bh = base.size
    used_indices: set[int] = set()
    placed_boxes: list[list[int]] = []
    restored_count = 0

    for pl in placements:
        idx = int(pl.get("index", -1))
        box = pl.get("bounding_box") or []
        if idx < 0 or idx >= len(assets) or idx in used_indices or len(box) != 4:
            continue
        asset = assets[idx]
        if asset.type in ("logo", "map") or not asset.cropped_path or not Path(asset.cropped_path).exists():
            continue
        y1, x1, y2, x2 = [int(round(v)) for v in box]
        if y1 < 0 or x1 < 0 or y2 > 1000 or x2 > 1000 or y2 <= y1 or x2 <= x1:
            continue
        norm_box = [y1, x1, y2, x2]
        if any(bbox_iou(pb, norm_box) > 0.25 for pb in placed_boxes):
            continue

        px = int(round(x1 / 1000.0 * bw))
        py = int(round(y1 / 1000.0 * bh))
        pw = int(round((x2 - x1) / 1000.0 * bw))
        ph = int(round((y2 - y1) / 1000.0 * bh))
        if pw < bw * 0.04 or ph < bh * 0.04 or (pw > bw * 0.98 and ph > bh * 0.98):
            continue

        orig = open_image_rgb(Path(asset.cropped_path).read_bytes())
        ow, oh = orig.size
        if ow <= 0 or oh <= 0:
            continue
        orig_ratio = ow / oh
        dest_ratio = pw / ph
        if max(orig_ratio / dest_ratio, dest_ratio / orig_ratio) > 1.9:
            continue

        # Cover center-crop original to destination ratio
        if orig_ratio > dest_ratio:
            crop_w = int(round(oh * dest_ratio))
            offset_x = (ow - crop_w) // 2
            orig_cropped = orig.crop((offset_x, 0, offset_x + crop_w, oh))
        else:
            crop_h = int(round(ow / dest_ratio))
            offset_y = (oh - crop_h) // 2
            orig_cropped = orig.crop((0, offset_y, ow, offset_y + crop_h))

        dx = max(0, px - 1)
        dy = max(0, py - 1)
        dw = min(bw - dx, pw + 2)
        dh = min(bh - dy, ph + 2)
        resized = orig_cropped.resize((dw, dh), Image.Resampling.LANCZOS).convert("RGBA")

        radius = max(0, min(12, int(min(dw, dh) * 0.025)))
        mask = Image.new("L", (dw, dh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, dw - 1, dh - 1], radius=radius, fill=255)
        base.paste(resized, (dx, dy), mask)
        used_indices.add(idx)
        placed_boxes.append(norm_box)
        restored_count += 1

    if restored_count == 0:
        return generated_bytes, 0
    return image_to_bytes(base.convert("RGB"), fmt="PNG"), restored_count


# ---------------------------------------------------------------------------
# Style Reference Region Slicing
# ---------------------------------------------------------------------------


def crop_style_reference_region(
    ref_bytes: bytes,
    regions: Sequence[StyleRegion],
    target_role: PageRole,
) -> bytes:
    """Slice out the best matching page-role sub-image from a multi-page reference sheet."""
    if not regions:
        return ref_bytes
    fallback_order: dict[PageRole, list[PageRole]] = {
        "封面页": ["封面页", "正文页"],
        "目录页": ["目录页", "正文页", "封面页"],
        "章节过渡页": ["章节过渡页", "正文页", "封面页"],
        "结束页": ["结束页", "正文页", "封面页"],
        "正文页": ["正文页", "章节过渡页", "封面页"],
    }
    chosen: Optional[StyleRegion] = None
    for candidate_role in fallback_order.get(target_role, ["正文页", "封面页"]):
        matches = [r for r in regions if r.role == candidate_role]
        if matches:
            chosen = max(matches, key=lambda r: r.confidence)
            break
    if chosen is None:
        return ref_bytes

    img = open_image_rgb(ref_bytes)
    w, h = img.size
    left = int(round(chosen.x / 1000.0 * w))
    top = int(round(chosen.y / 1000.0 * h))
    cw = int(round(chosen.width / 1000.0 * w))
    ch = int(round(chosen.height / 1000.0 * h))
    if cw < 80 or ch < 80:
        return ref_bytes
    crop = img.crop((max(0, left), max(0, top), min(w, left + cw), min(h, top + ch)))
    if crop.width > 1600:
        scale = 1600.0 / crop.width
        crop = crop.resize((1600, max(1, int(crop.height * scale))), Image.Resampling.LANCZOS)
    return image_to_bytes(crop, fmt="JPEG", quality=90)


# ---------------------------------------------------------------------------
# Container-Safe Text Erasure Masking, Outward Glyph Expansion & Compositing
# ---------------------------------------------------------------------------


def _adaptive_pad(box_h: float, img_h: int) -> int:
    lo = max(4, int(round(img_h * 0.0035)))
    hi = max(12, int(round(img_h * 0.014)))
    return max(lo, min(hi, int(round(box_h * 0.18))))


def _estimate_patch_bg_and_fg(
    arr: np.ndarray, x1: int, y1: int, x2: int, y2: int
) -> tuple[np.ndarray, np.ndarray, float]:
    """
    Robustly estimate the true interior container background color (`inner_bg`)
    and glyph ink color (`fg_rgb`) inside `[x1:x2, y1:y2]`, even for ultra-tight bold boxes
    (`编号`, `架空管廊`, `4`) AND tight colored badges/pills (`B1..B5`).
    """
    h, w, _ = arr.shape
    ix1, iy1 = max(0, x1), max(0, y1)
    ix2, iy2 = min(w, max(ix1 + 1, x2)), min(h, max(iy1 + 1, y2))
    core = arr[iy1:iy2, ix1:ix2].reshape(-1, 3)
    if len(core) == 0:
        return np.array([255.0, 255.0, 255.0]), np.array([30.0, 41.0, 59.0]), 220.0

    # Quantize interior candidate colors at 24-RGB intervals
    bins = (core // 24.0).astype(np.int32)
    uniq_bins, inv, counts = np.unique(bins, axis=0, return_inverse=True, return_counts=True)
    top_order = np.argsort(counts)[::-1][: min(6, len(uniq_bins))]
    candidates = [np.median(core[inv == bi], axis=0) for bi in top_order]

    # Sample 4-sided immediate exterior moat ring `[ix1-r : ix2+r, iy1-r : iy2+r] \ core`.
    # True container background ALWAYS surrounds the glyphs in this moat ring (even on tight badges like B1),
    # whereas glyph ink drops near 0% outside the character box!
    r = max(3, min(10, int(round((iy2 - iy1) * 0.22))))
    rx1, ry1 = max(0, ix1 - r), max(0, iy1 - r)
    rx2, ry2 = min(w, ix2 + r), min(h, iy2 + r)
    ring_parts = []
    if ry1 < iy1:
        ring_parts.append(arr[ry1:iy1, rx1:rx2].reshape(-1, 3))
    if iy2 < ry2:
        ring_parts.append(arr[iy2:ry2, rx1:rx2].reshape(-1, 3))
    if rx1 < ix1:
        ring_parts.append(arr[iy1:iy2, rx1:ix1].reshape(-1, 3))
    if ix2 < rx2:
        ring_parts.append(arr[iy1:iy2, ix2:rx2].reshape(-1, 3))
    ring = np.concatenate(ring_parts, axis=0) if ring_parts else np.empty((0, 3), dtype=np.float32)

    core_2d = arr[iy1:iy2, ix1:ix2]
    if core_2d.shape[0] >= 3 and core_2d.shape[1] >= 3:
        perim = np.concatenate(
            [core_2d[0, :], core_2d[-1, :], core_2d[1:-1, 0], core_2d[1:-1, -1]], axis=0
        )
    else:
        perim = core

    if len(ring) > 0:
        # Add dominant color of exterior moat ring as an explicit candidate (essential for tight/solid bars)
        rbins = (ring // 24.0).astype(np.int32)
        ru, rinv, rcnts = np.unique(rbins, axis=0, return_inverse=True, return_counts=True)
        ring_dom = np.median(ring[rinv == rcnts.argmax()], axis=0)
        candidates.append(ring_dom)

    cand_stats: list[tuple[float, float, float, np.ndarray]] = []
    for cand in candidates:
        inliers = np.linalg.norm(core - cand, axis=1) <= 26.0
        c_frac = float(inliers.mean())
        med = np.median(core[inliers], axis=0) if inliers.any() else cand
        far_frac = float((np.linalg.norm(core - med, axis=1) >= 32.0).mean())
        p_frac = float((np.linalg.norm(perim - med, axis=1) <= 28.0).mean())
        cand_stats.append((c_frac, far_frac, p_frac, med))
    cand_stats.sort(key=lambda x: x[0], reverse=True)

    top_c, top_far, top_perim, top_med = cand_stats[0]
    if 0.55 <= top_c <= 0.88 and top_far >= 0.10 and top_perim >= 0.55:
        # Verified enclosed badge/container surface (e.g. royal-blue B1..B5 pill enclosing white glyphs)
        best_bg = top_med
    elif len(ring) == 0:
        best_bg = top_med
    else:
        # Use 4-sided exterior moat ring to identify true surrounding background (handles ultra-tight bold glyphs & solid bars)
        best_bg = top_med
        best_score = -1.0
        for c_frac, _ff, _pf, med in cand_stats:
            ring_frac = float((np.linalg.norm(ring - med, axis=1) <= 28.0).mean())
            score = ring_frac * 2.8 + c_frac
            if score > best_score:
                best_score = score
                best_bg = med

    dists = np.linalg.norm(core - best_bg, axis=1)
    far = core[dists >= 28.0]
    far_d = dists[dists >= 28.0]
    if len(far) >= 3:
        top_k = max(2, int(len(core) * 0.08))
        order = np.argsort(far_d)[::-1][: min(len(far), top_k)]
        fg_rgb = far[order].mean(axis=0)
    else:
        bg_luma = float(0.299 * best_bg[0] + 0.587 * best_bg[1] + 0.114 * best_bg[2])
        fg_rgb = np.array([30.0, 41.0, 59.0]) if bg_luma > 140 else np.array([255.0, 255.0, 255.0])

    fg_dist = float(np.linalg.norm(fg_rgb - best_bg))
    return best_bg, fg_rgb, fg_dist


def _local_strip_bg(
    arr: np.ndarray, x1: int, y1: int, x2: int, y2: int, ref_bg: np.ndarray
) -> np.ndarray:
    """Estimate local background near one end of a box (handles smooth horizontal/vertical banner gradients)."""
    h, w, _ = arr.shape
    ix1, iy1 = max(0, x1), max(0, y1)
    ix2, iy2 = min(w, max(ix1 + 1, x2)), min(h, max(iy1 + 1, y2))
    samples = [arr[iy1:iy2, ix1:ix2].reshape(-1, 3)]
    if iy1 >= 3:
        samples.append(arr[iy1 - 3 : iy1, ix1:ix2].reshape(-1, 3))
    if iy2 + 3 <= h:
        samples.append(arr[iy2 : iy2 + 3, ix1:ix2].reshape(-1, 3))
    pts = np.concatenate(samples, axis=0)
    close = pts[np.linalg.norm(pts - ref_bg, axis=1) <= 52.0]
    if len(close) >= 3:
        return np.median(close, axis=0)
    return ref_bg


def _count_visual_lines(ink_mask: np.ndarray) -> int:
    """Count distinct horizontal text lines inside an ink mask via 1D row projection."""
    bh, bw = ink_mask.shape
    if bh < 10 or bw < 6:
        return 1
    row_frac = ink_mask.mean(axis=1).astype(np.float32)
    if bh >= 5:
        kernel = np.array([0.2, 0.6, 1.0, 0.6, 0.2], dtype=np.float32) / 2.6
        smooth = np.convolve(row_frac, kernel, mode="same")
    else:
        smooth = row_frac
    peak = float(smooth.max())
    if peak <= 0.015:
        return 1
    active = smooth > max(0.018, peak * 0.14)
    min_band_h = max(4, int(round(bh * 0.08)))
    min_valley_h = max(2, int(round(bh * 0.03)))

    # Merge tiny 1px intra-line dips first
    bands: list[tuple[int, int]] = []
    in_band = False
    start = 0
    for y, val in enumerate(active):
        if val and not in_band:
            start = y
            in_band = True
        elif not val and in_band:
            bands.append((start, y))
            in_band = False
    if in_band:
        bands.append((start, bh))

    merged: list[tuple[int, int]] = []
    for b0, b1 in bands:
        if merged and (b0 - merged[-1][1]) < min_valley_h:
            merged[-1] = (merged[-1][0], b1)
        else:
            merged.append((b0, b1))

    valid = [b for b in merged if (b[1] - b[0]) >= min_band_h]
    return max(1, len(valid))


def _expand_and_trim_box_px(
    arr: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    sibling_boxes: Sequence[tuple[int, int, int, int]] = (),
    self_idx: int = -1,
) -> tuple[int, int, int, int, np.ndarray, np.ndarray, float, int]:
    """
    Outward connected-glyph region growing + tight trimming on `arr`.
    Captures cut-off leading/trailing characters (`管`, `就`, `称`, `段`, `】`, `B1`) while
    stopping cleanly at container walls, table grid lines, icons (`🏆`, `⚠️`, `📌`), and sibling boxes.
    """
    h, w, _ = arr.shape
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, max(x1 + 2, x2)), min(h, max(y1 + 2, y2))

    inner_bg, fg_rgb, fg_dist = _estimate_patch_bg_and_fg(arr, x1, y1, x2, y2)
    span_w = max(8, min(40, (x2 - x1) // 2))
    bg_L = _local_strip_bg(arr, x1, y1, min(x2, x1 + span_w), y2, inner_bg)
    bg_R = _local_strip_bg(arr, max(x1, x2 - span_w), y1, x2, y2, inner_bg)

    ink_thresh = max(26.0, min(44.0, fg_dist * 0.34))
    bg_tol = max(28.0, min(42.0, fg_dist * 0.32))

    # Initial line height estimate
    t_init = np.linspace(0.0, 1.0, max(1, x2 - x1), dtype=np.float32)[None, :, None]
    bg_ramp0 = bg_L[None, None, :] * (1.0 - t_init) + bg_R[None, None, :] * t_init
    mask0 = np.linalg.norm(arr[y1:y2, x1:x2] - bg_ramp0, axis=2) > ink_thresh
    n_lines0 = _count_visual_lines(mask0)
    bh = max(4, y2 - y1)
    line_h = max(8.0, bh / max(1, n_lines0))

    max_dx = max(22, min(int(round(w * 0.055)), int(round(line_h * 2.6))))
    max_dy = max(6, min(int(round(h * 0.025)), int(round(line_h * 0.55))))
    pad_v = max(4, int(round(line_h * 0.38)))
    scale_f = max(1.0, w / 1600.0)
    hard_gap = max(3, int(round(3.0 * scale_f)))
    color_gap = max(5, int(round(5.0 * scale_f)))

    # Determine horizontal sibling fences so two adjacent same-row items bridge cracks without swallowing each other
    left_fence = 0
    right_fence = w
    for idx, (sx1, sy1, sx2, sy2) in enumerate(sibling_boxes):
        if idx == self_idx:
            continue
        v_ov = min(y2, sy2) - max(y1, sy1)
        if v_ov < min(bh, max(2, sy2 - sy1)) * 0.45:
            continue
        if sx2 <= x1 + int(round(4 * scale_f)):
            left_fence = max(left_fence, max(0, sx2 - int(round(2 * scale_f))))
        elif sx1 >= x2 - int(round(4 * scale_f)):
            right_fence = min(right_fence, min(w, sx1 + int(round(2 * scale_f))))

    def _scan_x(start_x: int, step: int, limit_x: int, loc_bg: np.ndarray) -> int:
        best_x = start_x
        gap = 0
        ey1, ey2 = max(0, y1 - pad_v), min(h, y2 + pad_v)
        # Trim 2px extreme top/bottom corner rows on single-line boxes so rounded pill corners don't look like ink
        trim_r = min(3, max(0, (y2 - y1) // 7)) if n_lines0 == 1 else 0
        cy1, cy2 = y1 + trim_r, max(y1 + trim_r + 2, y2 - trim_r)
        cx = start_x + step
        steps = 0
        while (cx >= limit_x if step < 0 else cx < limit_x) and steps < max_dx:
            steps += 1
            ext_col = arr[ey1:ey2, cx]
            d_ext = np.linalg.norm(ext_col - loc_bg, axis=1)
            bg_support = float((d_ext <= bg_tol).mean())
            if bg_support < 0.14:
                # Exited tight badge/pill container or hit solid full-height vertical grid line
                break
            # Reject continuous full-height vertical border line
            if (d_ext > ink_thresh).mean() > 0.86 and ey1 < y1 and ey2 > y2:
                top_hit = (np.linalg.norm(arr[ey1:y1, cx] - loc_bg, axis=1) > ink_thresh).mean() > 0.75
                bot_hit = (np.linalg.norm(arr[y2:ey2, cx] - loc_bg, axis=1) > ink_thresh).mean() > 0.75
                if top_hit and bot_hit:
                    break

            col = arr[cy1:cy2, cx]
            d_col = np.linalg.norm(col - loc_bg, axis=1)
            ink_px = col[d_col > ink_thresh]
            if len(ink_px) >= 1:
                if gap <= hard_gap:
                    best_x = cx if step < 0 else cx + 1
                    gap = 0
                elif gap <= color_gap:
                    # Only bridge wider 4-5px radical/bracket gap if stroke color matches text ink (blocks colorful icons)
                    med_ink = np.median(ink_px, axis=0)
                    if float(np.linalg.norm(med_ink - fg_rgb)) <= max(54.0, fg_dist * 0.42):
                        best_x = cx if step < 0 else cx + 1
                        gap = 0
                    else:
                        break
                else:
                    break
            else:
                gap += 1
                if gap > color_gap:
                    break
            cx += step
        return best_x

    nx1 = _scan_x(x1, -1, left_fence, bg_L)
    nx2 = _scan_x(x2, +1, right_fence, bg_R)
    nx2 = max(nx1 + 2, nx2)

    # Refresh local left/right background at expanded horizontal span
    span_w2 = max(8, min(44, (nx2 - nx1) // 2))
    bg_L = _local_strip_bg(arr, nx1, y1, min(nx2, nx1 + span_w2), y2, inner_bg)
    bg_R = _local_strip_bg(arr, max(nx1, nx2 - span_w2), y1, nx2, y2, inner_bg)
    t_row = np.linspace(0.0, 1.0, nx2 - nx1, dtype=np.float32)[:, None]
    row_bg_ramp = bg_L[None, :] * (1.0 - t_row) + bg_R[None, :] * t_row

    max_gap_y = max(2, int(round(2.0 * scale_f)))

    def _scan_y(start_y: int, step: int) -> int:
        best_y = start_y
        gap = 0
        cy = start_y + step
        steps = 0
        # For narrow badges/pills, ignore extreme left/right 15% corner columns so rounded corners don't trigger y-growth
        trim_c = max(0, int(round((nx2 - nx1) * 0.15))) if (nx2 - nx1) < int(round(48 * scale_f)) else 0
        sx1, sx2 = nx1 + trim_c, max(nx1 + trim_c + 2, nx2 - trim_c)
        sub_ramp = row_bg_ramp[sx1 - nx1 : sx2 - nx1]
        while 0 <= cy < h and steps < max_dy:
            steps += 1
            row = arr[cy, sx1:sx2]
            d_row = np.linalg.norm(row - sub_ramp, axis=1)
            bg_sup = float((d_row <= bg_tol).mean())
            if bg_sup < 0.20:
                # Exited horizontal container/header bar or hit continuous horizontal table divider line
                break
            ink_frac = float((d_row > ink_thresh).mean())
            if ink_frac > 0.84 and (nx2 - nx1) > int(round(40 * scale_f)):
                break
            min_row_ink = max(2, min(8, int(round((sx2 - sx1) * 0.015))))
            if int((d_row > ink_thresh).sum()) >= min_row_ink:
                best_y = cy if step < 0 else cy + 1
                gap = 0
            else:
                gap += 1
                if gap > max_gap_y:
                    break
            cy += step
        return best_y

    ny1 = _scan_y(y1, -1)
    ny2 = max(ny1 + 2, _scan_y(y2, +1))

    # Re-evaluate true ink mask inside `[ny1:ny2, nx1:nx2]`, measuring container background support
    # across `[ny1 - pad_v : ny2 + pad_v]` so full-height vertical stems (`P`, `1`, `I`, `【`, `】`) are preserved
    # while exterior overhang columns outside a tight badge (`B1`) or full vertical grid lines are trimmed!
    ey1, ey2 = max(0, ny1 - pad_v), min(h, ny2 + pad_v)
    ext_v_patch = arr[ey1:ey2, nx1:nx2]
    d_ext_v = np.linalg.norm(ext_v_patch - row_bg_ramp[None, :, :], axis=2)
    col_bg_sup = (d_ext_v <= bg_tol).mean(axis=0)
    valid_col = col_bg_sup >= 0.14

    patch = arr[ny1:ny2, nx1:nx2]
    d_patch_bg = np.linalg.norm(patch - row_bg_ramp[None, :, :], axis=2)
    valid_cols_mask = valid_col if valid_col.any() else np.ones(nx2 - nx1, dtype=bool)
    row_bg_sup = (d_patch_bg[:, valid_cols_mask] <= bg_tol).mean(axis=1)
    # Single-glyph horizontal strokes can fill a wide fraction of a tight box, so check against extended x-moat too
    ex1, ex2 = max(0, nx1 - pad_v), min(w, nx2 + pad_v)
    t_ext = np.linspace(0.0, 1.0, max(1, ex2 - ex1), dtype=np.float32)[:, None]
    ext_ramp = bg_L[None, :] * (1.0 - t_ext) + bg_R[None, :] * t_ext
    d_ext_h = np.linalg.norm(arr[ny1:ny2, ex1:ex2] - ext_ramp[None, :, :], axis=2)
    valid_row = np.maximum(row_bg_sup, (d_ext_h <= bg_tol).mean(axis=1)) >= 0.12

    ink_mask = (d_patch_bg > ink_thresh) & valid_col[None, :] & valid_row[:, None]
    ys, xs = np.where(ink_mask)
    if len(xs) > 3:
        tx1 = nx1 + int(xs.min())
        tx2 = nx1 + int(xs.max()) + 1
        ty1 = ny1 + int(ys.min())
        ty2 = ny1 + int(ys.max()) + 1
        if tx2 > tx1 and ty2 > ty1:
            nx1, ny1, nx2, ny2 = tx1, ty1, tx2, ty2
            ink_mask = ink_mask[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]

    # Recompute final foreground ink color solely from verified interior ink pixels
    final_patch = arr[ny1:ny2, nx1:nx2]
    ink_pixels = final_patch[ink_mask]
    if len(ink_pixels) >= 3:
        d_ink = np.linalg.norm(ink_pixels - inner_bg, axis=1)
        top_k = max(2, int(len(ink_pixels) * 0.35))
        fg_rgb = np.median(ink_pixels[np.argsort(d_ink)[::-1][:top_k]], axis=0)
        fg_dist = float(np.linalg.norm(fg_rgb - inner_bg))

    visual_lines = _count_visual_lines(ink_mask)
    return nx1, ny1, nx2, ny2, inner_bg, fg_rgb, fg_dist, visual_lines


def _build_container_safe_mask_and_prefill_arrays(
    img: Image.Image,
    ocr_items: Sequence[OCRTextItem],
) -> tuple[np.ndarray, np.ndarray, list[tuple[int, int, int, int, int, int]]]:
    """
    Core engine returning:
      - `mask_arr`: uint8 (h, w) binary hard-mask strictly respecting pill/badge walls & table grid lines
      - `pre_arr`: uint8 (h, w, 3) seamless local-gradient prefilled RGB array
      - `box_records`: list of (rx, ry, rw, rh, pad, verify_pad) for anti-hallucination verification
    """
    w, h = img.size
    arr = np.asarray(img, dtype=np.float32)
    mask_arr = np.zeros((h, w), dtype=np.uint8)
    pre_arr = np.asarray(img, dtype=np.uint8).copy()

    editable_raw: list[tuple[OCRTextItem, tuple[int, int, int, int]]] = []
    for item in ocr_items:
        if item.is_artistic or not item.bounding_box or len(item.bounding_box) != 4:
            continue
        y1n, x1n, y2n, x2n = item.bounding_box
        if x2n <= x1n or y2n <= y1n:
            continue
        bx1 = max(0, int(round(x1n / 1000.0 * w)))
        by1 = max(0, int(round(y1n / 1000.0 * h)))
        bx2 = min(w, max(bx1 + 2, int(round(x2n / 1000.0 * w))))
        by2 = min(h, max(by1 + 2, int(round(y2n / 1000.0 * h))))
        editable_raw.append((item, (bx1, by1, bx2, by2)))

    raw_boxes = [b for _, b in editable_raw]
    blur_r = max(3, min(7, int(round(h * 0.0035))))
    box_records: list[tuple[int, int, int, int, int, int]] = []

    for idx, (_item, (bx1, by1, bx2, by2)) in enumerate(editable_raw):
        # Self-heal any shifted/cached OCR bounding box on full-res image before masking!
        nx1, ny1, nx2, ny2, inner_bg, _fg_rgb, fg_dist, n_lines = _expand_and_trim_box_px(
            arr, bx1, by1, bx2, by2, sibling_boxes=raw_boxes, self_idx=idx
        )
        rx, ry = nx1, ny1
        rw, rh = max(2, nx2 - nx1), max(2, ny2 - ny1)
        line_rh = rh / max(1, n_lines)
        pad = _adaptive_pad(line_rh, h)
        verify_pad = pad + 2 * blur_r
        box_records.append((rx, ry, rw, rh, pad, verify_pad))

        kx1 = max(0, rx - pad)
        ky1 = max(0, ry - pad)
        kx2 = min(w, rx + rw + pad)
        ky2 = min(h, ry + rh + pad)
        kw, kh = max(2, kx2 - kx1), max(2, ky2 - ky1)

        # Build smooth background fill inside [ky1:ky2, kx1:kx2] using interior-anchored gradient
        span_x = max(6, min(48, rw // 2))
        span_y = max(4, min(32, rh // 2))
        bg_L = _local_strip_bg(arr, rx, ry, min(rx + rw, rx + span_x), ry + rh, inner_bg)
        bg_R = _local_strip_bg(arr, max(rx, rx + rw - span_x), ry, rx + rw, ry + rh, inner_bg)
        bg_T = _local_strip_bg(arr, rx, ry, rx + rw, min(ry + rh, ry + span_y), inner_bg)
        bg_B = _local_strip_bg(arr, rx, max(ry, ry + rh - span_y), rx + rw, ry + rh, inner_bg)

        d_lr = float(np.linalg.norm(bg_L - bg_R))
        d_tb = float(np.linalg.norm(bg_T - bg_B))

        if d_lr >= d_tb and 6.0 <= d_lr <= 95.0:
            t = np.linspace(0.0, 1.0, kw, dtype=np.float32)[None, :, None]
            fill_patch = bg_L[None, None, :] * (1.0 - t) + bg_R[None, None, :] * t
            fill_patch = np.broadcast_to(fill_patch, (kh, kw, 3)).copy()
        elif 6.0 <= d_tb <= 95.0:
            t = np.linspace(0.0, 1.0, kh, dtype=np.float32)[:, None, None]
            fill_patch = bg_T[None, None, :] * (1.0 - t) + bg_B[None, None, :] * t
            fill_patch = np.broadcast_to(fill_patch, (kh, kw, 3)).copy()
        else:
            fill_c = 0.5 * (bg_L + bg_R)
            fill_patch = np.broadcast_to(fill_c[None, None, :], (kh, kw, 3)).copy()

        # Topological perimeter flood-fill on 2px wider window `[wy1:wy2, wx1:wx2]` to protect
        # exterior card backgrounds outside tight colored pills (`B1..B5`) and adjacent table grid lines,
        # while NEVER entering the tight glyph core `[rx:rx+rw, ry:ry+rh]`.
        wx1, wy1 = max(0, kx1 - 2), max(0, ky1 - 2)
        wx2, wy2 = min(w, kx2 + 2), min(h, ky2 + 2)
        win_rgb = arr[wy1:wy2, wx1:wx2]
        wh, ww = win_rgb.shape[:2]
        if d_lr >= d_tb and 6.0 <= d_lr <= 95.0:
            tw = np.linspace(0.0, 1.0, ww, dtype=np.float32)[None, :, None]
            win_bg = bg_L[None, None, :] * (1.0 - tw) + bg_R[None, None, :] * tw
        elif 6.0 <= d_tb <= 95.0:
            tw = np.linspace(0.0, 1.0, wh, dtype=np.float32)[:, None, None]
            win_bg = bg_T[None, None, :] * (1.0 - tw) + bg_B[None, None, :] * tw
        else:
            win_bg = inner_bg[None, None, :]

        wall_tol = max(26.0, min(38.0, fg_dist * 0.28))
        non_bg = np.linalg.norm(win_rgb - win_bg, axis=2) > wall_tol
        # Forbid exterior flood-fill from entering the verified tight glyph box `[rx:rx+rw, ry:ry+rh]`
        gx1, gy1 = max(0, rx - wx1), max(0, ry - wy1)
        gx2, gy2 = min(ww, rx + rw - wx1), min(wh, ry + rh - wy1)
        non_bg_margin = non_bg.copy()
        non_bg_margin[gy1:gy2, gx1:gx2] = False

        ext = np.zeros((wh, ww), dtype=bool)
        if wy1 > 0:
            ext[0, :] = non_bg_margin[0, :]
        if wy2 < h:
            ext[-1, :] = non_bg_margin[-1, :]
        if wx1 > 0:
            ext[:, 0] = non_bg_margin[:, 0]
        if wx2 < w:
            ext[:, -1] = non_bg_margin[:, -1]

        if ext.any():
            while True:
                nxt = ext.copy()
                nxt[1:, :] |= ext[:-1, :]
                nxt[:-1, :] |= ext[1:, :]
                nxt[:, 1:] |= ext[:, :-1]
                nxt[:, :-1] |= ext[:, 1:]
                nxt &= non_bg_margin
                if np.array_equal(nxt, ext):
                    break
                ext = nxt

        ext_sub = ext[ky1 - wy1 : ky2 - wy1, kx1 - wx1 : kx2 - wx1]

        # Rounded rectangle base mask minus protected exterior/border pixels (`ext_sub`)
        rr_img = Image.new("L", (kw, kh), 0)
        radius = min(8, min(kw, kh) // 4)
        ImageDraw.Draw(rr_img).rounded_rectangle([0, 0, kw - 1, kh - 1], radius=radius, fill=255)
        local_mask = (np.asarray(rr_img) > 127) & (~ext_sub)

        mask_sub = mask_arr[ky1:ky2, kx1:kx2]
        mask_sub[local_mask] = 255

        pre_sub = pre_arr[ky1:ky2, kx1:kx2]
        pre_sub[local_mask] = np.clip(fill_patch[local_mask], 0, 255).astype(np.uint8)

    return mask_arr, pre_arr, box_records


def build_text_mask_and_prefill(
    raw_bytes: bytes,
    ocr_items: Sequence[OCRTextItem],
) -> tuple[bytes, Image.Image]:
    """Build (1) exact container-clamped binary PNG hard-mask, and (2) clean gradient pre-filled image."""
    img = open_image_rgb(raw_bytes)
    mask_arr, pre_arr, _ = _build_container_safe_mask_and_prefill_arrays(img, ocr_items)
    return image_to_bytes(Image.fromarray(mask_arr, mode="L"), fmt="PNG"), Image.fromarray(pre_arr, mode="RGB")


def composite_erased_with_antihallucination(
    original_bytes: bytes,
    ai_erased_bytes: bytes,
    prefilled_img: Image.Image,
    ocr_items: Sequence[OCRTextItem],
) -> bytes:
    """Verify AI-erased boxes against clean container-safe prefill to kill hallucinations, then composite back."""
    orig = open_image_rgb(original_bytes)
    w, h = orig.size
    ai_img = open_image_rgb(ai_erased_bytes)
    if ai_img.size != (w, h):
        ai_img = ai_img.resize((w, h), Image.Resampling.LANCZOS)

    mask_arr, fresh_pre_arr, box_records = _build_container_safe_mask_and_prefill_arrays(orig, ocr_items)
    pre_img = prefilled_img.resize((w, h), Image.Resampling.LANCZOS) if prefilled_img.size != (w, h) else prefilled_img
    pre_arr = np.asarray(pre_img, dtype=np.float32)
    # Keep protected container walls (`mask_arr == 0`) strictly equal to original pixels
    orig_arr = np.asarray(orig, dtype=np.float32)
    safe_pre_arr = np.where((mask_arr > 0)[:, :, None], pre_arr, orig_arr)
    # If caller passed an older prefilled_img that missed expanded strokes, heal inside mask_arr with fresh_pre_arr
    fresh_pre_f = fresh_pre_arr.astype(np.float32)
    diff_orig_pre = np.linalg.norm(safe_pre_arr - orig_arr, axis=2)
    unedited_in_mask = (mask_arr > 0) & (diff_orig_pre < 2.0)
    if unedited_in_mask.any():
        safe_pre_arr[unedited_in_mask] = fresh_pre_f[unedited_in_mask]

    ai_arr = np.asarray(ai_img, dtype=np.float32).copy()

    for rx, ry, rw, rh, pad, verify_pad in box_records:
        cx1, cy1 = max(0, rx - max(2, pad // 2)), max(0, ry - max(2, pad // 2))
        cx2, cy2 = min(w, rx + rw + max(2, pad // 2)), min(h, ry + rh + max(2, pad // 2))
        if cx2 - cx1 <= 1 or cy2 - cy1 <= 1:
            continue

        vx1, vy1 = max(0, rx - verify_pad), max(0, ry - verify_pad)
        vx2, vy2 = min(w, rx + rw + verify_pad), min(h, ry + rh + verify_pad)
        pre_box = safe_pre_arr[vy1:vy2, vx1:vx2]
        ai_box = ai_arr[vy1:vy2, vx1:vx2]

        core_pre = safe_pre_arr[cy1:cy2, cx1:cx2]
        center_c = core_pre[core_pre.shape[0] // 2, core_pre.shape[1] // 2]
        corners = [core_pre[0, 0], core_pre[0, -1], core_pre[-1, 0], core_pre[-1, -1]]
        max_corner_diff = max(float(np.linalg.norm(c - center_c)) for c in corners)
        thresh = 22.0 if max_corner_diff <= 12.0 else 48.0

        pixel_diff = np.linalg.norm(ai_box - pre_box, axis=2)
        hallucinated_ratio = float((pixel_diff > thresh).mean())
        if hallucinated_ratio >= 0.03:
            ai_arr[vy1:vy2, vx1:vx2] = pre_box
        else:
            outlier_lo = 24.0 if max_corner_diff <= 12.0 else 42.0
            outlier_hi = outlier_lo + 16.0
            outlier_w = np.clip((pixel_diff - outlier_lo) / (outlier_hi - outlier_lo), 0.0, 1.0)
            w3 = outlier_w[:, :, None]
            ai_arr[vy1:vy2, vx1:vx2] = ai_box * (1.0 - w3) + pre_box * w3

    # Soft-feather ONLY inside container-safe mask so protected pill/grid borders never get blurred over!
    hard_mask_pil = Image.fromarray(mask_arr, mode="L")
    soft_pil = hard_mask_pil.filter(ImageFilter.GaussianBlur(radius=1.6))
    soft_arr = np.minimum(mask_arr, np.maximum(mask_arr, np.asarray(soft_pil)))
    # Clamp feather strictly to `mask_arr > 0` where container walls exist, allowing 1px soft blend on open canvas
    alpha_arr = np.where(mask_arr > 0, np.asarray(hard_mask_pil), 0).astype(np.uint8)
    cleaned_ai = Image.fromarray(np.clip(ai_arr, 0, 255).astype(np.uint8), mode="RGB")
    composited = Image.composite(cleaned_ai, orig, Image.fromarray(alpha_arr, mode="L"))
    return image_to_bytes(composited, fmt="PNG")


def composite_hard_mask_zero_drift(
    original_bytes: bytes,
    edited_bytes: bytes,
    mask_bytes: bytes,
    feather_px: int = 3,
) -> bytes:
    """Guarantee zero pixel drift outside the user-painted edit mask."""
    orig = open_image_rgb(original_bytes)
    w, h = orig.size
    edited = open_image_rgb(edited_bytes)
    if edited.size != (w, h):
        edited = edited.resize((w, h), Image.Resampling.LANCZOS)
    mask = Image.open(io.BytesIO(mask_bytes)).convert("L")
    if mask.size != (w, h):
        mask = mask.resize((w, h), Image.Resampling.BILINEAR)
    if feather_px > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(radius=feather_px))
    out = Image.composite(edited, orig, mask)
    return image_to_bytes(out, fmt="PNG")


# ---------------------------------------------------------------------------
# Pixel-Level OCR Typography Refinement & Multi-Color Heading Detection
# ---------------------------------------------------------------------------


def char_width_weight(ch: str) -> float:
    if ord(ch) > 127:
        return 1.0
    if ch.isupper():
        return 0.68
    if ch.isdigit():
        return 0.60
    if ch.islower():
        return 0.54
    if ch in " .,;:'\"|!ilI":
        return 0.34
    return 0.56


def estimate_font_pt(
    text: str,
    box: Sequence[int],
    slide_w_pt: float,
    slide_h_pt: float,
    is_vertical: bool = False,
    visual_lines: int = 1,
) -> float:
    box_h_pt = (box[2] - box[0]) / 1000.0 * slide_h_pt
    box_w_pt = (box[3] - box[1]) / 1000.0 * slide_w_pt
    if is_vertical:
        return round(max(8.0, min(72.0, box_w_pt / 0.88)) * 2.0) / 2.0

    explicit_lines = text.count("\n") + 1
    n_lines = max(1, visual_lines, explicit_lines)

    has_cjk = bool(re.search(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", text))
    is_num_caps = bool(re.fullmatch(r"[A-Z0-9\s%+\-.,/:≥≤]+", text))
    cap_ratio = 0.86 if has_cjk else 0.74 if is_num_caps else 0.72

    if n_lines >= 2:
        # Multi-line wrapped block: total height = n_lines * cap_ratio * pt + (n_lines - 1) * 0.42 * pt
        h_est = box_h_pt / (cap_ratio * n_lines + 0.42 * (n_lines - 1))
        clean_chars = [ch for ch in text if ch != "\n"]
        w_units = sum(char_width_weight(ch) for ch in clean_chars)
        eff_lines = max(1.25, n_lines - 0.35)
        w_est = (box_w_pt * eff_lines / w_units) if w_units >= 3.0 else h_est
        pt = min(h_est * 1.05, h_est * 0.52 + w_est * 0.48)
        return round(max(7.5, min(48.0, pt)) * 2.0) / 2.0

    h_est = box_h_pt / cap_ratio
    w_units = sum(char_width_weight(ch) for ch in text)
    w_est = (box_w_pt / w_units) if w_units >= 1.1 else h_est
    rel_diff = abs(h_est - w_est) / max(1.0, h_est)

    if w_units < 2.2 and h_est > w_est * 1.18:
        # Short 2-char badge/pill labels (e.g. 'B1', 'P1'): box height often includes pill padding, trust width!
        pt = w_est * 0.85 + h_est * 0.15
    elif h_est > w_est * 1.15 and w_units >= 2.2:
        pt = min(h_est, w_est * 1.06)
    elif rel_diff <= 0.35:
        pt = h_est * 0.45 + w_est * 0.55
    else:
        pt = min(h_est, w_est * 1.14)
    return round(max(6.5, min(84.0, pt)) * 2.0) / 2.0


def _detect_multicolor_runs(
    arr: np.ndarray,
    box: Sequence[int],
    text: str,
    bg_rgb: np.ndarray,
    font_size_pt: float,
) -> Optional[list[TextRun]]:
    """Detect intentional bicolor/multi-color runs inside a prominent single-line heading."""
    chars = list(text)
    if font_size_pt < 20.0 or len(chars) < 2 or len(chars) > 26 or "\n" in text:
        return None
    h, w, _ = arr.shape
    x1 = max(0, int(math.floor(box[1] / 1000.0 * w)))
    y1 = max(0, int(math.floor(box[0] / 1000.0 * h)))
    bw = max(2, min(w - x1, int(math.ceil((box[3] - box[1]) / 1000.0 * w))))
    bh = max(2, min(h - y1, int(math.ceil((box[2] - box[0]) / 1000.0 * h))))
    if bh < 20 or bw < 40:
        return None

    weights = [char_width_weight(c) for c in chars]
    total_w = sum(weights)
    if total_w <= 0:
        return None

    patch = arr[y1 : y1 + bh, x1 : x1 + bw].astype(np.float32)
    per_char: list[tuple[str, Optional[np.ndarray]]] = []
    acc = 0.0
    for ch, wt in zip(chars, weights):
        cx1 = int(math.floor(acc / total_w * bw))
        acc += wt
        cx2 = max(cx1 + 1, min(bw, int(math.ceil(acc / total_w * bw))))
        if not ch.strip():
            per_char.append((ch, None))
            continue
        sub = patch[::2, cx1:cx2:2].reshape(-1, 3)
        if len(sub) == 0:
            per_char.append((ch, None))
            continue
        dists = np.linalg.norm(sub - bg_rgb, axis=1)
        top_k = max(1, int(len(sub) * 0.1))
        order = np.argsort(dists)[::-1][:top_k]
        valid = sub[order][dists[order] >= 45.0]
        per_char.append((ch, valid.mean(axis=0) if len(valid) > 0 else None))

    groups: list[dict] = []
    for ch, rgb in per_char:
        if rgb is None:
            if groups:
                groups[-1]["text"] += ch
            continue
        if not groups or float(np.linalg.norm(rgb - groups[-1]["avg"])) >= 82.0:
            groups.append({"text": ch, "rgbs": [rgb], "avg": rgb})
        else:
            groups[-1]["text"] += ch
            groups[-1]["rgbs"].append(rgb)
            groups[-1]["avg"] = np.mean(groups[-1]["rgbs"], axis=0)

    if len(groups) < 2 or len(groups) > 4:
        return None
    max_jump = 0.0
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            max_jump = max(max_jump, float(np.linalg.norm(groups[i]["avg"] - groups[j]["avg"])))
    if max_jump < 95.0:
        return None

    return [
        TextRun(text=g["text"], color=_rgb_to_hex(*g["avg"]).lstrip("#"))
        for g in groups
    ]


def refine_ocr_items_from_pixels(
    image_bytes: bytes,
    items: Sequence[OCRTextItem],
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
) -> list[OCRTextItem]:
    """Refine OCR text boxes with outward glyph expansion, true container bg/ink color, multi-line sizing, and bicolor runs."""
    img = open_image_rgb(image_bytes)
    w, h = img.size
    if max(w, h) > 1600:
        scale = 1600.0 / max(w, h)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        w, h = img.size
    arr = np.asarray(img, dtype=np.float32)

    slide_w_pt = slide_w_in * 72.0
    slide_h_pt = slide_h_in * 72.0

    valid_entries: list[tuple[OCRTextItem, str, tuple[int, int, int, int]]] = []
    for item in items:
        if not item.bounding_box or len(item.bounding_box) != 4:
            continue
        y1n, x1n, y2n, x2n = [max(0, min(1000, int(round(v)))) for v in item.bounding_box]
        if x2n <= x1n or y2n <= y1n:
            continue
        text = (item.new_text or item.original_text or "").strip()
        if not text:
            continue
        x1 = max(0, int(round(x1n / 1000.0 * w)))
        y1 = max(0, int(round(y1n / 1000.0 * h)))
        x2 = min(w, max(x1 + 2, int(round(x2n / 1000.0 * w))))
        y2 = min(h, max(y1 + 2, int(round(y2n / 1000.0 * h))))
        valid_entries.append((item, text, (x1, y1, x2, y2)))

    sibling_boxes = [b for _, _, b in valid_entries]
    refined: list[OCRTextItem] = []

    for idx, (item, text, (x1, y1, x2, y2)) in enumerate(valid_entries):
        nx1, ny1, nx2, ny2, bg_rgb, fg_rgb, fg_dist, visual_lines = _expand_and_trim_box_px(
            arr, x1, y1, x2, y2, sibling_boxes=sibling_boxes, self_idx=idx
        )

        patch = arr[ny1:ny2, nx1:nx2]
        d_fg = np.linalg.norm(patch - fg_rgb[None, None, :], axis=2)
        d_bg = np.linalg.norm(patch - bg_rgb[None, None, :], axis=2)
        ink_mask = (d_fg < d_bg) & (d_bg > max(22.0, fg_dist * 0.34))
        ink_density = float(ink_mask.mean()) if ink_mask.size > 0 else 0.25

        ty1 = max(0, min(1000, int(round(ny1 / h * 1000.0))))
        tx1 = max(0, min(1000, int(round(nx1 / w * 1000.0))))
        ty2 = max(ty1 + 1, min(1000, int(round(ny2 / h * 1000.0))))
        tx2 = max(tx1 + 1, min(1000, int(round(nx2 / w * 1000.0))))
        tight_box = [ty1, tx1, ty2, tx2]

        is_vert = item.is_vertical or (
            (ny2 - ny1) > (nx2 - nx1) * 1.6 and len(text) > 1 and "\n" not in text and visual_lines == 1
        )
        is_multi = (not is_vert) and (visual_lines >= 2 or "\n" in text or (item.is_multi_line and len(text) >= 16))
        eff_lines = max(2 if is_multi else 1, visual_lines)
        font_pt = estimate_font_pt(
            text, tight_box, slide_w_pt, slide_h_pt, is_vertical=is_vert, visual_lines=eff_lines
        )
        is_bold = (
            font_pt >= 24.0
            or (font_pt >= 18.5 and len(text) <= 10)
            or (font_pt >= 14.0 and ink_density >= 0.34)
            or (font_pt < 14.0 and ink_density >= 0.45)
            or (not is_multi and len(text) <= 4 and item.font_weight == "bold")
            or (font_pt >= 14.0 and item.font_weight == "bold")
        )
        color_hex = _rgb_to_hex(*fg_rgb)

        unchanged = (item.new_text or "").strip() == (item.original_text or "").strip()
        runs = None
        if unchanged and not is_vert and not is_multi and not item.is_artistic:
            runs = _detect_multicolor_runs(arr, tight_box, text, bg_rgb, font_pt)

        refined.append(
            item.model_copy(
                update={
                    "bounding_box": tight_box,
                    "visual_center": [(tight_box[1] + tight_box[3]) // 2, (tight_box[0] + tight_box[2]) // 2],
                    "font_size": font_pt,
                    "font_color": color_hex,
                    "font_weight": "bold" if is_bold else "normal",
                    "is_vertical": is_vert,
                    "is_multi_line": is_multi,
                    "runs": runs,
                }
            )
        )
    return refined


def clean_and_trim_rgba_cutout(png_bytes: bytes, alpha_threshold: int = 16, margin_ratio: float = 0.025) -> bytes:
    """
    Clean a Nano Banana 3 `background='transparent'` RGBA PNG cutout:
      1. Zero out sparse ghost alpha `< alpha_threshold` (official Nano Banana 3 best practice).
      2. Trim excess empty transparent outer padding so the isolated 2.5D/3D illustration
         maximizes visual presence inside its PPT layout slot.
    """
    im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    arr = np.asarray(im, dtype=np.uint8).copy()
    alpha = arr[:, :, 3]
    alpha[alpha < alpha_threshold] = 0
    arr[:, :, 3] = alpha

    ys, xs = np.where(alpha >= alpha_threshold)
    if len(xs) > 16:
        h, w = alpha.shape
        pad_x = max(4, int(round(w * margin_ratio)))
        pad_y = max(4, int(round(h * margin_ratio)))
        x1 = max(0, int(xs.min()) - pad_x)
        y1 = max(0, int(ys.min()) - pad_y)
        x2 = min(w, int(xs.max()) + 1 + pad_x)
        y2 = min(h, int(ys.max()) + 1 + pad_y)
        if x2 - x1 >= 32 and y2 - y1 >= 32:
            arr = arr[y1:y2, x1:x2]

    out = Image.fromarray(arr, mode="RGBA")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def detect_slide_border_bg_hex(image_bytes: bytes) -> tuple[str, bool]:
    """Sample outer 4% perimeter of a slide screenshot to detect true canvas background color & dark/light tone,
    immune to large dark UI screenshots or photos placed inside the slide body."""
    img = open_image_rgb(image_bytes)
    arr = np.asarray(img, dtype=np.uint8)
    h, w, _ = arr.shape
    m = max(3, int(round(min(h, w) * 0.04)))
    border = np.concatenate(
        [
            arr[:m, :].reshape(-1, 3),
            arr[-m:, :].reshape(-1, 3),
            arr[:, :m].reshape(-1, 3),
            arr[:, -m:].reshape(-1, 3),
        ],
        axis=0,
    )
    med = np.median(border, axis=0).astype(int)
    r, g, b = int(med[0]), int(med[1]), int(med[2])
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return f"#{r:02X}{g:02X}{b:02X}", (lum < 120.0)
