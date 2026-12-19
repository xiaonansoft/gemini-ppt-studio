"""Tests for the poster-layer editable PPTX export (poster_layer_pptx)."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
from pptx import Presentation

from ppt_engine.poster_layer import (
    audit_poster_layer_pptx,
    build_transparent_text_layer,
    export_poster_layer_pptx,
)
from ppt_engine.schemas import DeckOptions, OCRTextItem, SlideCard


def _poster_bytes() -> bytes:
    im = Image.new("RGB", (640, 360), "white")
    # draw a blue band + a text-ish dark block to have non-white pixels
    for x in range(40, 200):
        for y in range(60, 100):
            im.putpixel((x, y), (30, 90, 160))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _ocr() -> list[OCRTextItem]:
    return [
        OCRTextItem(
            id="o1",
            original_text="建设目标",
            new_text="建设目标",
            bounding_box=[60, 40, 100, 200],
            font_size=18.0,
            font_color="#0B2D5C",
            font_weight="bold",
            text_align="left",
        )
    ]


def test_build_transparent_layer_punches_alpha_in_text_area():
    poster = _poster_bytes()
    rgba, prefill = build_transparent_text_layer(poster, _ocr())
    im = Image.open(io.BytesIO(rgba)).convert("RGBA")
    # text bbox [y1=60,x1=40,y2=100,x2=200] on 640x360 -> some alpha==0 inside
    a = im.getchannel("A")
    assert a.getextrema()[0] == 0, "text region should be punched transparent"
    # outside text area should remain opaque (e.g. bottom-right corner)
    assert im.getpixel((620, 350))[3] == 255
    # prefill returns a valid RGB image of same size
    pf = Image.open(io.BytesIO(prefill))
    assert pf.size == (640, 360)


def test_build_transparent_layer_without_ocr_keeps_opaque():
    poster = _poster_bytes()
    rgba, _ = build_transparent_text_layer(poster, [])
    im = Image.open(io.BytesIO(rgba)).convert("RGBA")
    assert im.getchannel("A").getextrema() == (255, 255)


def test_export_poster_layer_structure(tmp_path: Path):
    poster = _poster_bytes()
    slides = [
        SlideCard(id="pl-1", page_role="正文页", title="目标页", content="- 要点",
                  speaker_notes="备注一"),
        SlideCard(id="pl-2", page_role="正文页", title="第二页", content="- 要点2",
                  speaker_notes="备注二"),
    ]
    out = tmp_path / "poster_layer.pptx"
    result = export_poster_layer_pptx(
        slides, out, options=DeckOptions(),
        poster_provider=lambda s: poster,
        ocr_provider=lambda s, b: _ocr(),
    )
    assert out.exists()
    prs = Presentation(str(out))
    assert len(prs.slides) == 2
    for s in prs.slides:
        pics = [sh for sh in s.shapes if sh.shape_type == 13]
        txts = [sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        # 2 pictures (prefill + alpha poster) + >=1 textbox
        assert len(pics) == 2
        assert len(txts) >= 1
    assert result.audit.ok(), result.audit.issues
    assert result.audit.notes_present == 2
    # notes actually injected
    for s in prs.slides:
        assert (s.notes_slide.notes_text_frame.text or "").strip()


def test_audit_flags_missing_text(tmp_path: Path):
    # a deck with only pictures should be flagged
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.shapes.add_picture(io.BytesIO(_poster_bytes()), 0, 0, width=prs.slide_width, height=prs.slide_height)
    p = tmp_path / "no_text.pptx"
    prs.save(str(p))
    a = audit_poster_layer_pptx(p, expected_slides=1)
    assert not a.ok()
