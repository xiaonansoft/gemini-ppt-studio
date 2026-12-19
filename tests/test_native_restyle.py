import importlib
import io
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest
from pptx import Presentation
from pptx.util import Inches, Pt

import sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

nr = importlib.import_module("ppt_engine.native_restyle")

NS = "{http://www.w3.org/2000/svg}"
VALID = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"><text x="72" y="110">Hi</text></svg>'
OPTS = SimpleNamespace(aspect_ratio="16:9", language="zh", color_palette=None)


def _slide(id="p1", **kw):
    base = dict(id=id, title="标题", content="- 要点一\n- 要点二", page_role=None, speaker_notes="",
                generated_image_path=None, native_svg_key=None, native_svg_path=None)
    return SimpleNamespace(**{**base, **kw})


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (16, 9), "white").save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(nr, "slide_dimensions_inches", lambda a: (13.333, 7.5))

    def fake_compile(slide, svg_text, *, slide_w_in, slide_h_in, font_face):
        for i in range(3):
            slide.shapes.add_textbox(Inches(1), Inches(1 + i), Inches(3), Inches(0.5)).text_frame.text = f"t{i}"
        return {"textboxes": 3}

    def fake_notes(path, notes):
        prs = Presentation(str(path))
        for s, n in zip(prs.slides, notes):
            if n.strip():
                s.notes_slide.notes_text_frame.text = n
        prs.save(str(path))

    monkeypatch.setattr(nr, "add_svg_as_native_pptx_shapes", fake_compile)
    monkeypatch.setattr(nr, "inject_speaker_notes_to_pptx", fake_notes)


def _run(tmp_path, slides, provider=None, **kw):
    return nr.export_native_restyle_pptx(slides, tmp_path / "out" / "deck.pptx", options=OPTS,
                                         svg_provider=provider, **kw)


def test_infer_layout_tag():
    assert nr.infer_layout_tag(_slide(page_role="封面")) == "cover-hero"
    assert nr.infer_layout_tag(_slide(page_role=SimpleNamespace(value="closing"))) == "three-steps-closing"
    assert nr.infer_layout_tag(_slide(title="实施路线图")) == "three-pillars-roadmap"
    assert nr.infer_layout_tag(_slide(title="其他", content="本页介绍流程")) == "process-flow-5"
    assert nr.infer_layout_tag(_slide(title="xyz", content="")) == nr.DEFAULT_LAYOUT_TAG


def test_prompt_rules():
    p = nr.build_native_svg_prompt(title="T", content="**粗** `x`", page_role=None, layout="process-flow-5",
                                   options=OPTS, has_brand_background=True, style_hint="品牌蓝")
    assert "绝对不要画整页背景矩形" in p and "y∈[190,880]" in p and "y∈[302,880]" in p
    assert "基线 y=232" in p and nr.LAYOUT_HINT_MAP["process-flow-5"] in p
    assert "粗 x" in p and "【品牌/视觉补充】" in p and "#0060B0" in p
    q = nr.build_native_svg_prompt(title="T", content="c", page_role="封面", layout="", options=OPTS)
    assert '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>' in q
    assert "y∈[68,1000]" in q and "y∈[180,1000]" in q and nr.LAYOUT_HINT_MAP["cover-hero"] in q
    assert "【品牌/视觉补充】" not in q


def test_normalize_flattens_color_tspans():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg"><g><text x="10" y="20">'
           '<tspan fill="#f00">A</tspan><tspan fill="#00f">B</tspan></text></g></svg>')
    out = nr.normalize_svg_for_pptx(svg)
    assert "tspan" not in out
    t = ET.fromstring(out).find(f".//{NS}text")
    assert t.text == "AB" and t.get("fill") == "#f00"
    assert nr.normalize_svg_for_pptx("<svg><broken") == "<svg><broken"
    multi = ('<svg xmlns="http://www.w3.org/2000/svg"><text><tspan x="1" fill="#f00">A</tspan>'
             '<tspan x="1" dy="20" fill="#00f">B</tspan></text></svg>')
    assert nr.normalize_svg_for_pptx(multi).count("<tspan") == 2


def test_normalize_keeps_bold_tspan():
    mixed = ('<svg xmlns="http://www.w3.org/2000/svg"><text>'
             '<tspan>普通</tspan><tspan font-weight="bold">粗</tspan></text></svg>')
    assert nr.normalize_svg_for_pptx(mixed).count("<tspan") == 2
    outside = ('<svg xmlns="http://www.w3.org/2000/svg"><text>前<tspan font-weight="bold" fill="#f00">A</tspan>'
               '<tspan font-weight="bold" fill="#00f">B</tspan></text></svg>')
    assert nr.normalize_svg_for_pptx(outside).count("<tspan") == 2
    allbold = ('<svg xmlns="http://www.w3.org/2000/svg"><text><tspan font-weight="bold" fill="#f00">A</tspan>'
               '<tspan font-weight="bold" fill="#00f">B</tspan></text></svg>')
    t = ET.fromstring(nr.normalize_svg_for_pptx(allbold)).find(f"{NS}text")
    assert t.text == "AB" and t.get("font-weight") == "bold" and len(list(t)) == 0


def test_validate_svg():
    out = nr.validate_svg(f"说明\n```svg\n{VALID}\n```")
    assert out.startswith("<svg") and ET.fromstring(out) is not None
    assert nr.validate_svg("no svg here") is None
    assert nr.validate_svg("<svg><rect></svg>") is None
    assert nr.validate_svg(None) is None


def test_cache_key_changes_when_content_changes():
    s = _slide()
    k = nr.native_cache_key(s, OPTS, False, "x", "16:9")
    assert len(k) == 16 and k == nr.native_cache_key(_slide(), OPTS, False, "x", "16:9")
    assert k != nr.native_cache_key(_slide(content="新内容"), OPTS, False, "x", "16:9")
    assert k != nr.native_cache_key(s, OPTS, True, "x", "16:9")
    assert k != nr.native_cache_key(s, OPTS, False, "y", "16:9")


def test_native_cache_key_ignores_svg_path():
    a = nr.native_cache_key(_slide(), OPTS, False, "x", "16:9")
    b = nr.native_cache_key(_slide(native_svg_path="/tmp/z.svg", native_svg_key="abc"), OPTS, False, "x", "16:9")
    assert a == b


def test_audit_flags_full_page_image(tmp_path):
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.shapes.add_picture(io.BytesIO(_png()), 0, 0, width=prs.slide_width, height=prs.slide_height)
    prs.save(tmp_path / "a.pptx")
    a = nr.audit_native_pptx(tmp_path / "a.pptx", expected_slides=1)
    assert not a.ok() and a.picture_total == 1
    assert any("更像整页图片" in i for i in a.issues) and any("可编辑元素过少" in i for i in a.issues)
    assert not nr.audit_native_pptx(tmp_path / "a.pptx", poster_slides=[1]).issues
    assert nr.audit_native_pptx(tmp_path / "missing.pptx").issues[0].startswith("无法打开 PPTX")


def test_audit_with_brand_background_not_flagged(tmp_path):
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.shapes.add_picture(io.BytesIO(_png()), 0, 0, width=prs.slide_width, height=prs.slide_height)
    for i in range(2):
        s.shapes.add_textbox(Inches(1), Inches(1 + i), Inches(3), Inches(0.5)).text_frame.text = f"t{i}"
    for i in range(3):
        s.shapes.add_shape(1, Inches(1 + i), Inches(4), Inches(1), Inches(1))
    prs.save(tmp_path / "b.pptx")
    assert any("更像整页图片" in i for i in nr.audit_native_pptx(tmp_path / "b.pptx").issues)
    a = nr.audit_native_pptx(tmp_path / "b.pptx", background_slides=[1])
    assert a.ok() and a.textbox_total == 2 and a.native_shape_total == 5


def test_audit_recurses_group_shapes(tmp_path):
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    grp = s.shapes.add_group_shape()
    for i in range(3):
        grp.shapes.add_textbox(Inches(1), Inches(1 + i), Inches(3), Inches(0.5)).text_frame.text = f"g{i}"
    prs.save(tmp_path / "g.pptx")
    a = nr.audit_native_pptx(tmp_path / "g.pptx")
    assert a.ok() and a.textbox_total == 3 and a.native_shape_total == 3


def test_audit_warnings_and_notes(tmp_path):
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    r = s.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.paragraphs[0].add_run()
    r.text, r.font.size = "小字", Pt(6)
    s.shapes.add_textbox(Inches(20), Inches(1), Inches(3), Inches(1)).text_frame.text = "远"
    prs.save(tmp_path / "w.pptx")
    a = nr.audit_native_pptx(tmp_path / "w.pptx", expected_slides=2, expected_notes=1)
    assert a.tiny_font_warnings and a.out_of_bounds_shapes
    assert "1 个形状超出页面边界" in a.warnings and "1 处字号小于 8pt" in a.warnings
    assert any("页数不符" in i for i in a.issues) and any("演讲备注缺失" in i for i in a.issues)
    d = a.as_dict()
    assert d["ok"] is False and d["warnings"] == a.warnings and d["notes_expected"] == 1


def test_compile_fallback_on_error(monkeypatch):
    def boom(slide, svg, **kw):
        slide.shapes.add_textbox(0, 0, 10, 10)
        raise RuntimeError("bad svg")

    monkeypatch.setattr(nr, "add_svg_as_native_pptx_shapes", boom)
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    info = nr.compile_native_slide(s, svg_text=VALID, fallback_title="T", fallback_content="- a\n2. b\n\n# c")
    assert info["fallback"] is True and info["bullets"] == 3 and info["compile_error"] == "bad svg"
    assert [sh.name for sh in s.shapes] == ["fallback_plate", "fallback_title", "fallback_bullets"]
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    assert nr.compile_native_slide(s2, svg_text=None) == {"mode": "native"} and len(s2.shapes) == 0
    assert nr.compile_native_slide(s2, svg_text=None, poster_picture=_png())["mode"] == "poster"
    assert len(s2.shapes) == 1


def test_pipeline_native_and_layout(env, tmp_path):
    seen = []

    def provider(slide, idx, **kw):
        seen.append(kw)
        return VALID

    def resolver(s):
        if s.id == "c":
            raise RuntimeError("x")
        return {"b": "bogus"}.get(s.id)

    slides = [_slide("a"), _slide("b", title="系统架构"), _slide("c", title="其他", content="无")]
    res = _run(tmp_path, slides, provider, layout_overrides={"a": "hub-four-terminals"}, layout_resolver=resolver)
    assert [p["layout"] for p in res.page_stats] == ["hub-four-terminals", "layered-architecture-3", "split-kpi-flow"]
    assert seen[0] == {"layout": "hub-four-terminals", "has_brand_background": False}
    assert res.audit.ok() and res.audit.slide_count == 3 and not res.fallback_pages
    assert len(res.svg_paths) == 3 and all((tmp_path / "slides").joinpath(p).exists() for p in res.svg_paths)
    assert slides[0].native_svg_key == res.page_stats[0]["cache_key"] and not res.page_stats[0]["cache_hit"]


def test_native_cache_hit_skips_provider(env, tmp_path):
    calls = []

    def provider(slide, idx):
        calls.append(idx)
        return VALID

    s = _slide()
    _run(tmp_path, [s], provider)
    res = _run(tmp_path, [s], provider)
    assert calls == [0] and res.page_stats[0]["cache_hit"] is True
    fresh = _slide()
    res2 = _run(tmp_path, [fresh], provider)
    assert calls == [0] and res2.page_stats[0]["cache_hit"] and fresh.native_svg_path == res2.svg_paths[0]


def test_fallback_when_svg_provider_returns_none(env, tmp_path):
    calls = []
    res = _run(tmp_path, [_slide()], lambda s, i: calls.append(i))
    assert len(calls) == 3 and res.fallback_pages == ["p1"] and res.page_stats[0]["fallback"] is True
    assert not res.svg_paths and not list(tmp_path.glob("slides/*.svg"))
    assert any("降级" in w for w in res.audit.warnings) and res.audit.ok()
    responses = iter(["garbage", VALID])
    res2 = _run(tmp_path, [_slide("p2")], lambda s, i: next(responses))
    assert not res2.fallback_pages and len(res2.svg_paths) == 1


def test_poster_index_mapping(env, tmp_path):
    png = _png()
    slides = [_slide("a"), _slide("b"), _slide("c")]
    res = _run(tmp_path, slides, lambda s, i: VALID, poster_page_ids=["b", "c"],
               poster_image_provider=lambda s: png if s.id == "b" else None)
    assert res.poster_pages == ["b"] and res.page_stats[1] == {"page_id": "b", "mode": "poster"}
    assert res.page_stats[2]["mode"] == "native" and res.audit.ok()
    assert any("第 2 页" in i for i in nr.audit_native_pptx(res.pptx_path).issues)
    assert not nr.audit_native_pptx(res.pptx_path, poster_slides=[2]).issues


def test_speaker_notes_and_brand_bg(env, tmp_path):
    slides = [_slide("a", speaker_notes="讲稿"), _slide("b")]
    res = _run(tmp_path, slides, lambda s, i: VALID, brand_background=_png())
    assert res.audit.notes_present == 1 and res.audit.notes_expected == 1 and res.audit.ok()
    assert res.audit.picture_total == 2 and all(p["has_brand_bg"] for p in res.page_stats)
    assert res.page_stats[0]["cache_key"] != nr.native_cache_key(slides[0], OPTS, False, res.page_stats[0]["layout"], "16:9")