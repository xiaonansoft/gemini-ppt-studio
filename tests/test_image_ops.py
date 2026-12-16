"""Unit tests for pure CV, palette, PhotoRestore, anti-hallucination erasure, and OCR pixel refinement."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ppt_engine.image_ops import (
    build_text_mask_and_prefill,
    check_image_integrity,
    composite_erased_with_antihallucination,
    composite_hard_mask_zero_drift,
    crop_style_reference_region,
    crop_visual_assets,
    extract_palette_local,
    image_to_bytes,
    make_palette_swatch_png,
    open_image_rgb,
    refine_ocr_items_from_pixels,
    restore_photos_lossless,
)
from ppt_engine.schemas import (
    ColorPalette,
    DetectedVisualAssetSchema,
    OCRTextItem,
    StyleRegion,
)


def _make_sample_slide(w: int = 1280, h: int = 720) -> bytes:
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    # Primary blue header band
    draw.rectangle([40, 30, 520, 95], fill=(30, 58, 138))
    # Accent bar
    draw.rectangle([40, 110, 180, 122], fill=(249, 115, 22))
    # Simulated photo block (distinct emerald + warm stripe pattern)
    draw.rectangle([720, 160, 1200, 540], fill=(16, 185, 129))
    draw.rectangle([780, 220, 1140, 480], fill=(245, 158, 11))
    # Simulated dark text bar on light card
    draw.rectangle([60, 220, 580, 260], fill=(15, 23, 42))
    # Simulated bicolor heading: left half navy, right half orange
    draw.rectangle([60, 340, 240, 390], fill=(30, 58, 138))
    draw.rectangle([250, 340, 460, 390], fill=(234, 88, 12))
    return image_to_bytes(img, fmt="PNG")


def test_palette_swatch_and_local_extraction():
    pal = ColorPalette(main="#1E3A8A", secondary="#F8FAFC", accent="#F97316")
    swatch = make_palette_swatch_png(pal)
    im = open_image_rgb(swatch)
    assert im.size == (300, 100)
    assert im.getpixel((50, 50)) == (248, 250, 252)
    assert im.getpixel((200, 50)) == (30, 58, 138)
    assert im.getpixel((280, 50)) == (249, 115, 22)

    extracted = extract_palette_local(_make_sample_slide())
    assert extracted.main.startswith("#") and len(extracted.main) == 7
    assert extracted.secondary.startswith("#") and len(extracted.secondary) == 7
    assert extracted.accent.startswith("#") and len(extracted.accent) == 7
    assert check_image_integrity(_make_sample_slide()) is True


def test_crop_visual_assets_and_lossless_photo_restore(tmp_path: Path):
    src = _make_sample_slide()
    detected = [
        DetectedVisualAssetSchema(
            type="photo",
            label="现场实拍图",
            associated_text="核心成果",
            bounding_box=[222, 562, 750, 937],
        ),
        # Generic icon should be filtered out automatically
        DetectedVisualAssetSchema(
            type="photo",
            label="灯泡装饰图标",
            bounding_box=[100, 100, 180, 180],
            is_generic_decorative_icon=True,
        ),
    ]
    cropped = crop_visual_assets(src, detected, tmp_path)
    assert len(cropped) == 1
    assert cropped[0].type == "photo"
    assert cropped[0].cropped_path and Path(cropped[0].cropped_path).exists()

    # Create a plain grey "AI redesigned" slide and restore original emerald+amber photo back onto left side
    blank_gen = image_to_bytes(Image.new("RGB", (1280, 720), (240, 240, 240)), fmt="PNG")
    restored_bytes, count = restore_photos_lossless(
        blank_gen,
        cropped,
        [{"index": 0, "bounding_box": [200, 100, 700, 480]}],
    )
    assert count == 1
    restored = open_image_rgb(restored_bytes)
    # Center of restored box should now match warm amber pixel from original cropped photo
    cx, cy = int(0.29 * 1280), int(0.45 * 720)
    r, g, b = restored.getpixel((cx, cy))
    assert r > 200 and g > 120 and b < 60
    # Outside area remains untouched grey
    assert restored.getpixel((1100, 600)) == (240, 240, 240)


def test_antihallucination_erasure_and_zero_drift_mask():
    orig = _make_sample_slide()
    items = [
        OCRTextItem(
            id="t1",
            original_text="核心增长数据",
            bounding_box=[305, 46, 362, 455],  # covers dark text bar at (60..580, 220..260)
        )
    ]
    mask_bytes, prefilled = build_text_mask_and_prefill(orig, items)
    # Simulate an AI erasure that hallucinated bright red garbage inside the box + dark-blue rim outline
    # right on the mask border + changed photo outside
    hallucinated = open_image_rgb(orig).copy()
    draw = ImageDraw.Draw(hallucinated)
    draw.rectangle([100, 225, 450, 255], fill=(255, 0, 0))  # hallucination inside erased box
    draw.rounded_rectangle([54, 214, 588, 266], radius=6, outline=(15, 40, 140), width=3)  # rim outline artifact
    draw.rectangle([720, 160, 1200, 540], fill=(0, 0, 255))  # unwanted drift outside box
    ai_bytes = image_to_bytes(hallucinated, fmt="PNG")

    cleaned_bytes = composite_erased_with_antihallucination(orig, ai_bytes, prefilled, items)
    cleaned = open_image_rgb(cleaned_bytes)
    # 1. Hallucinated red inside text box must be rolled back toward light background (~248, 250, 252)
    r, g, b = cleaned.getpixel((250, 240))
    assert r > 230 and g > 230 and b > 230
    # 1b. Hallucinated dark-blue rim outline on the outer border must also be completely removed!
    rr, rg, rb = cleaned.getpixel((250, 214))
    assert rr > 230 and rg > 230 and rb > 230
    # 2. Outside photo block must be 100% preserved original emerald (no blue drift!)
    assert cleaned.getpixel((740, 180)) == (16, 185, 129)

    # Zero-drift mask composite check
    mask_img = Image.new("L", (1280, 720), 0)
    ImageDraw.Draw(mask_img).rectangle([50, 50, 200, 150], fill=255)
    edited_all_green = image_to_bytes(Image.new("RGB", (1280, 720), (0, 200, 0)), fmt="PNG")
    comp = open_image_rgb(
        composite_hard_mask_zero_drift(orig, edited_all_green, image_to_bytes(mask_img, "PNG"), feather_px=0)
    )
    assert comp.getpixel((100, 100)) == (0, 200, 0)
    assert comp.getpixel((740, 180)) == (16, 185, 129)


def test_pixel_ocr_refinement_and_bicolor_heading():
    slide = _make_sample_slide()
    items = [
        OCRTextItem(
            id="h1",
            original_text="年度战略增长引擎",
            bounding_box=[470, 46, 545, 360],  # covers bicolor navy+orange heading bar
            font_size=28.0,
        )
    ]
    refined = refine_ocr_items_from_pixels(slide, items)
    assert len(refined) == 1
    assert refined[0].runs is not None and len(refined[0].runs) == 2


def test_style_reference_region_crop():
    strip = Image.new("RGB", (1200, 1350), (255, 255, 255))
    draw = ImageDraw.Draw(strip)
    draw.rectangle([0, 0, 1200, 675], fill=(15, 23, 42))  # top = dark cover
    draw.rectangle([0, 675, 1200, 1350], fill=(240, 253, 244))  # bottom = light body
    regions = [
        StyleRegion(role="封面页", x=0, y=0, width=1000, height=500, confidence=0.95),
        StyleRegion(role="正文页", x=0, y=500, width=1000, height=500, confidence=0.95),
    ]
    body_crop = open_image_rgb(crop_style_reference_region(image_to_bytes(strip, "PNG"), regions, "正文页"))
    assert body_crop.getpixel((100, 100))[1] > 240  # light green body region selected


def test_shifted_ocr_outward_expansion_and_badge_container_clamp():
    img = Image.new("RGB", (1280, 720), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # 1. Table cell text bar at x=200..420, y=140..162; simulate shifted OCR box starting at x=212 and ending at x=408!
    draw.rectangle([182, 120, 183, 200], fill=(180, 188, 200))  # vertical table grid line at x=182
    draw.rectangle([200, 140, 420, 162], fill=(15, 23, 42))  # dark text strokes
    # 2. Tight royal-blue badge on light-grey card at x=80..118, y=300..328 with white 'B1' strokes at x=88..108, y=307..321
    draw.rectangle([50, 280, 320, 380], fill=(241, 245, 249))
    draw.rounded_rectangle([80, 300, 118, 328], radius=5, fill=(37, 99, 235))
    draw.rectangle([88, 307, 96, 321], fill=(255, 255, 255))
    draw.rectangle([101, 307, 108, 321], fill=(255, 255, 255))
    raw = image_to_bytes(img, "PNG")

    shifted_items = [
        OCRTextItem(
            id="cell",
            original_text="就地仪表读数",
            bounding_box=[int(140 / 720 * 1000), int(212 / 1280 * 1000), int(162 / 720 * 1000), int(408 / 1280 * 1000)],
        ),
        OCRTextItem(
            id="badge",
            original_text="B1",
            bounding_box=[int(302 / 720 * 1000), int(92 / 1280 * 1000), int(328 / 720 * 1000), int(119 / 1280 * 1000)],
        ),
    ]
    refined = refine_ocr_items_from_pixels(raw, shifted_items)
    _, pre = build_text_mask_and_prefill(raw, refined)

    # Shifted left & right edges (x=203 and x=417) must be 100% erased to white, while table grid line (x=182) stays intact!
    assert pre.getpixel((203, 150)) == (255, 255, 255)
    assert pre.getpixel((417, 150)) == (255, 255, 255)
    assert pre.getpixel((182, 150))[0] < 200
    # Royal-blue badge left edge (x=83) and interior (x=92) must stay royal blue (not grey!), and B1 ink color = #FFFFFF!
    r, g, b = pre.getpixel((83, 314))
    assert r < 60 and b > 210
    ri, gi, bi = pre.getpixel((92, 314))
    assert ri < 60 and bi > 210
    assert refined[1].font_color.upper() == "#FFFFFF"
