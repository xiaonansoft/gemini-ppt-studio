"""
SVG -> 100% Native Editable PowerPoint (.pptx) Vector Shape & TextBox Compiler.

Translates Nano Banana 3 `svg_layering` output (`<rect>`, `<circle>`, `<ellipse>`, `<line>`,
`<polygon>`, `<polyline>`, `<path>`, `<linearGradient>`, and `<text>/<tspan>`) directly into
native OOXML / `python-pptx` AutoShapes, Connectors, Freeform `custGeom` paths, and TextBoxes.

Zero bitmap background, zero OCR, zero text-erasure residue — every card, rounded badge,
divider line, warning callout, and text paragraph is natively selectable, draggable,
resizable, and recolorable in PowerPoint / WPS / Keynote.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from lxml import etree as LET
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from .security import parse_safe_xml, sanitize_svg


_NAMED_COLORS: dict[str, str] = {
    "white": "#FFFFFF",
    "black": "#000000",
    "red": "#EF4444",
    "blue": "#2563EB",
    "green": "#10B981",
    "gray": "#6B7280",
    "grey": "#6B7280",
    "silver": "#C0C0C0",
    "navy": "#1E3A8A",
    "orange": "#F97316",
    "yellow": "#EAB308",
}

Affine2D = tuple[float, float, float, float, float, float]  # (a, b, c, d, tx, ty)
IDENTITY_AFFINE: Affine2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@dataclass
class GradientStop:
    offset: float
    color_hex: str
    opacity: float = 1.0


@dataclass
class LinearGradDef:
    angle_deg: float = 0.0
    stops: list[GradientStop] = field(default_factory=list)


@dataclass
class _PendingBadgeShape:
    shape: object
    x: float
    y: float
    w: float
    h: float
    has_text: bool = False


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_float(val: Optional[str], default: float = 0.0, ref_span: float = 100.0) -> float:
    if val is None:
        return default
    s = str(val).strip()
    if not s:
        return default
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100.0 * ref_span
        except ValueError:
            return default
    s = re.sub(r"(px|pt|em|rem)$", "", s, flags=re.I).strip()
    try:
        return float(s)
    except ValueError:
        return default


def _parse_color_and_alpha(raw: Optional[str]) -> tuple[Optional[str], float]:
    """Return (`#RRGGBB` or `url(#id)` or None, alpha 0..1)."""
    if raw is None:
        return None, 1.0
    s = raw.strip()
    if not s or s.lower() in ("none", "transparent"):
        return None, 0.0
    if s.lower().startswith("url("):
        m = re.search(r"url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)", s, re.I)
        return (f"url(#{m.group(1)})" if m else None), 1.0
    low = s.lower()
    if low in _NAMED_COLORS:
        return _NAMED_COLORS[low], 1.0
    if s.startswith("#"):
        hx = s[1:].strip()
        if len(hx) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", hx):
            return "#" + "".join(c * 2 for c in hx).upper(), 1.0
        if len(hx) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", hx):
            return "#" + hx.upper(), 1.0
        if len(hx) == 8 and re.fullmatch(r"[0-9a-fA-F]{8}", hx):
            a = int(hx[6:8], 16) / 255.0
            return "#" + hx[:6].upper(), a
    m_rgb = re.match(r"rgba?\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)(?:\s*,\s*([0-9.]+))?\s*\)", s, re.I)
    if m_rgb:
        r = max(0, min(255, int(round(float(m_rgb.group(1))))))
        g = max(0, min(255, int(round(float(m_rgb.group(2))))))
        b = max(0, min(255, int(round(float(m_rgb.group(3))))))
        a = float(m_rgb.group(4)) if m_rgb.group(4) is not None else 1.0
        return f"#{r:02X}{g:02X}{b:02X}", max(0.0, min(1.0, a))
    return None, 1.0


def _hex_to_rgbcolor(hex_str: str) -> RGBColor:
    s = hex_str.lstrip("#")
    return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _mul_affine(m1: Affine2D, m2: Affine2D) -> Affine2D:
    a1, b1, c1, d1, tx1, ty1 = m1
    a2, b2, c2, d2, tx2, ty2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * tx2 + c1 * ty2 + tx1,
        b1 * tx2 + d1 * ty2 + ty1,
    )


def _apply_pt(m: Affine2D, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, tx, ty = m
    return a * x + c * y + tx, b * x + d * y + ty


def _affine_scale(m: Affine2D) -> float:
    return math.hypot(m[0], m[1]) or 1.0


def _parse_transform(attr: Optional[str]) -> Affine2D:
    if not attr or not attr.strip():
        return IDENTITY_AFFINE
    cur = IDENTITY_AFFINE
    for fn_match in re.finditer(r"([a-zA-Z]+)\s*\(([^)]*)\)", attr):
        name = fn_match.group(1).lower()
        nums = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", fn_match.group(2))]
        if name == "translate" and nums:
            dx = nums[0]
            dy = nums[1] if len(nums) > 1 else 0.0
            cur = _mul_affine(cur, (1.0, 0.0, 0.0, 1.0, dx, dy))
        elif name == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            cur = _mul_affine(cur, (sx, 0.0, 0.0, sy, 0.0, 0.0))
        elif name == "rotate" and nums:
            rad = math.radians(nums[0])
            cs, sn = math.cos(rad), math.sin(rad)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                cur = _mul_affine(cur, (1.0, 0.0, 0.0, 1.0, cx, cy))
                cur = _mul_affine(cur, (cs, sn, -sn, cs, 0.0, 0.0))
                cur = _mul_affine(cur, (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                cur = _mul_affine(cur, (cs, sn, -sn, cs, 0.0, 0.0))
        elif name == "matrix" and len(nums) >= 6:
            cur = _mul_affine(cur, (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5]))
    return cur


def _parse_inline_style(style_str: Optional[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not style_str:
        return out
    for part in style_str.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if k and v:
                out[k] = v
    return out


def _parse_css_classes(root: ET.Element) -> dict[str, dict[str, str]]:
    rules: dict[str, dict[str, str]] = {}
    for el in root.iter():
        if _local_tag(el.tag) == "style" and el.text:
            cleaned = re.sub(r"/\*.*?\*/", "", el.text, flags=re.S)
            cleaned = re.sub(r"@import[^;]+;", "", cleaned)
            for m in re.finditer(r"([.#]?[a-zA-Z0-9_-]+)\s*\{([^}]*)\}", cleaned):
                sel = m.group(1).strip()
                rules[sel] = {**rules.get(sel, {}), **_parse_inline_style(m.group(2))}
    return rules


def _parse_gradients_and_shadows(root: ET.Element) -> tuple[dict[str, LinearGradDef], set[str]]:
    grads: dict[str, LinearGradDef] = {}
    shadow_ids: set[str] = set()
    for el in root.iter():
        tag = _local_tag(el.tag)
        el_id = el.attrib.get("id", "").strip()
        if tag == "linearGradient" and el_id:
            x1 = _parse_float(el.attrib.get("x1"), 0.0, 1.0)
            y1 = _parse_float(el.attrib.get("y1"), 0.0, 1.0)
            x2 = _parse_float(el.attrib.get("x2"), 1.0, 1.0)
            y2 = _parse_float(el.attrib.get("y2"), 0.0, 1.0)
            ang = (math.degrees(math.atan2(y2 - y1, x2 - x1)) + 360.0) % 360.0
            stops: list[GradientStop] = []
            for child in el:
                if _local_tag(child.tag) == "stop":
                    st = _parse_inline_style(child.attrib.get("style"))
                    off = _parse_float(child.attrib.get("offset"), 0.0, 1.0)
                    off = max(0.0, min(1.0, off))
                    sc_raw = child.attrib.get("stop-color") or st.get("stop-color") or "#1E3A8A"
                    so_raw = child.attrib.get("stop-opacity") or st.get("stop-opacity")
                    chex, calpha = _parse_color_and_alpha(sc_raw)
                    op = calpha * (_parse_float(so_raw, 1.0, 1.0) if so_raw is not None else 1.0)
                    if chex and chex.startswith("#"):
                        stops.append(GradientStop(offset=off, color_hex=chex, opacity=max(0.0, min(1.0, op))))
            if stops:
                grads[el_id] = LinearGradDef(angle_deg=ang, stops=stops)
        elif tag == "filter" and el_id:
            for child in el.iter():
                if "Shadow" in _local_tag(child.tag) or "GaussianBlur" in _local_tag(child.tag):
                    shadow_ids.add(el_id)
    return grads, shadow_ids


# ---------------------------------------------------------------------------
# OOXML Styling Helpers (Alpha Transparency, Linear Gradients, Soft Card Shadow)
# ---------------------------------------------------------------------------


def _set_solid_fill_with_alpha(shape, hex_color: str, alpha: float = 1.0) -> None:
    shape.fill.solid()
    shape.fill.fore_color.rgb = _hex_to_rgbcolor(hex_color)
    if alpha < 0.995:
        sp_pr = shape._element.spPr
        solid = sp_pr.find(qn("a:solidFill"))
        if solid is not None:
            srgb = solid.find(qn("a:srgbClr"))
            if srgb is not None:
                for old in srgb.findall(qn("a:alpha")):
                    srgb.remove(old)
                a_el = LET.SubElement(srgb, qn("a:alpha"))
                a_el.set("val", str(max(0, min(100000, int(round(alpha * 100000))))))


def _set_linear_gradient_fill(shape, grad: LinearGradDef, global_opacity: float = 1.0) -> None:
    if len(grad.stops) == 1:
        _set_solid_fill_with_alpha(shape, grad.stops[0].color_hex, grad.stops[0].opacity * global_opacity)
        return
    sp_pr = shape._element.spPr
    for tag in ("a:noFill", "a:solidFill", "a:gradFill", "a:blipFill", "a:pattFill"):
        for old in sp_pr.findall(qn(tag)):
            sp_pr.remove(old)

    grad_el = LET.Element(qn("a:gradFill"))
    gs_lst = LET.SubElement(grad_el, qn("a:gsLst"))
    for st in grad.stops:
        gs = LET.SubElement(gs_lst, qn("a:gs"))
        gs.set("pos", str(max(0, min(100000, int(round(st.offset * 100000))))))
        srgb = LET.SubElement(gs, qn("a:srgbClr"))
        srgb.set("val", st.color_hex.lstrip("#").upper())
        eff_a = st.opacity * global_opacity
        if eff_a < 0.995:
            a_el = LET.SubElement(srgb, qn("a:alpha"))
            a_el.set("val", str(max(0, min(100000, int(round(eff_a * 100000))))))
    lin = LET.SubElement(grad_el, qn("a:lin"))
    lin.set("ang", str(int(round(grad.angle_deg * 60000)) % 21600000))
    lin.set("scaled", "1")

    # Insert gradFill right after prstGeom / custGeom / xfrm per OOXML schema sequence
    insert_idx = 0
    for idx, child in enumerate(sp_pr):
        if _local_tag(child.tag) in ("xfrm", "prstGeom", "custGeom"):
            insert_idx = idx + 1
    sp_pr.insert(insert_idx, grad_el)


def _apply_fill_and_stroke(
    shape,
    props: dict[str, str],
    grads: dict[str, LinearGradDef],
    shadow_ids: set[str],
    scale_pt: float,
    default_fill: Optional[str] = "#000000",
    is_line_only: bool = False,
) -> None:
    opacity = _parse_float(props.get("opacity"), 1.0, 1.0)
    fill_op = _parse_float(props.get("fill-opacity"), 1.0, 1.0) * opacity
    stroke_op = _parse_float(props.get("stroke-opacity"), 1.0, 1.0) * opacity

    if not is_line_only:
        raw_fill = props.get("fill", default_fill)
        f_col, f_a = _parse_color_and_alpha(raw_fill)
        total_fa = f_a * fill_op
        if f_col is None or total_fa <= 0.005:
            shape.fill.background()
        elif f_col.startswith("url(#"):
            gid = f_col[5:-1]
            if gid in grads:
                _set_linear_gradient_fill(shape, grads[gid], global_opacity=total_fa)
            else:
                shape.fill.background()
        else:
            _set_solid_fill_with_alpha(shape, f_col, alpha=total_fa)

    raw_stroke = props.get("stroke")
    s_col, s_a = _parse_color_and_alpha(raw_stroke)
    sw_svg = _parse_float(props.get("stroke-width"), 1.0 if s_col else 0.0)
    total_sa = s_a * stroke_op
    if s_col and s_col.startswith("#") and sw_svg > 0.05 and total_sa > 0.01:
        shape.line.color.rgb = _hex_to_rgbcolor(s_col)
        shape.line.width = Pt(max(0.5, sw_svg * scale_pt))
        if total_sa < 0.995:
            ln = shape._element.spPr.find(qn("a:ln"))
            if ln is not None:
                solid = ln.find(qn("a:solidFill"))
                if solid is not None:
                    srgb = solid.find(qn("a:srgbClr"))
                    if srgb is not None:
                        a_el = LET.SubElement(srgb, qn("a:alpha"))
                        a_el.set("val", str(max(0, min(100000, int(round(total_sa * 100000))))))
        dash = props.get("stroke-dasharray", "").strip()
        if dash and dash.lower() != "none":
            shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    else:
        shape.line.fill.background()

    filt = props.get("filter", "")
    m_f = re.search(r"url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)", filt)
    if m_f and m_f.group(1) in shadow_ids and not is_line_only:
        shape.shadow.inherit = False
        sp_pr = shape._element.spPr
        for old in sp_pr.findall(qn("a:effectLst")):
            sp_pr.remove(old)
        eff = LET.Element(qn("a:effectLst"))
        shd = LET.SubElement(eff, qn("a:outerShdw"))
        shd.set("blurRad", "50800")
        shd.set("dist", "19050")
        shd.set("dir", "5400000")
        shd.set("algn", "tl")
        shd.set("rotWithShape", "0")
        srgb = LET.SubElement(shd, qn("a:srgbClr"))
        srgb.set("val", "0F172A")
        alp = LET.SubElement(srgb, qn("a:alpha"))
        alp.set("val", "5500")
        ln_el = sp_pr.find(qn("a:ln"))
        if ln_el is not None:
            sp_pr.insert(list(sp_pr).index(ln_el) + 1, eff)
        else:
            sp_pr.append(eff)


# ---------------------------------------------------------------------------
# SVG `<path>` & `<polygon>` Tokenizer -> Native PowerPoint `custGeom` Freeform
# ---------------------------------------------------------------------------

_PATH_TOKEN_RE = re.compile(r"([MmLlHhVvQqTtCcSsAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def _arc_to_points(
    x0: float,
    y0: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large_arc: int,
    sweep: int,
    x: float,
    y: float,
    steps: int = 12,
) -> list[tuple[float, float]]:
    if (x0 == x and y0 == y) or rx == 0 or ry == 0:
        return [(x, y)]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x0 - x) / 2.0, (y0 - y) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        sq = math.sqrt(lam)
        rx *= sq
        ry *= sq

    num = max(0.0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p)
    den = max(1e-9, rx * rx * y1p * y1p + ry * ry * x1p * x1p)
    coef = math.sqrt(num / den)
    if bool(large_arc) == bool(sweep):
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)

    cx = cos_p * cxp - sin_p * cyp + (x0 + x) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y0 + y) / 2.0

    def _vec_angle(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        det = ux * vy - uy * vx
        return math.atan2(det, dot)

    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = _vec_angle(1.0, 0.0, ux, uy)
    dtheta = _vec_angle(ux, uy, vx, vy)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2.0 * math.pi

    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        ang = theta1 + dtheta * (i / steps)
        px = cos_p * rx * math.cos(ang) - sin_p * ry * math.sin(ang) + cx
        py = sin_p * rx * math.cos(ang) + cos_p * ry * math.sin(ang) + cy
        pts.append((px, py))
    return pts


def _parse_svg_path_subpaths(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """Parse an SVG `d` attribute into a list of `(vertices, closed)` subpaths."""
    tokens = [m.group(1) or m.group(2) for m in _PATH_TOKEN_RE.finditer(d or "")]
    subpaths: list[tuple[list[tuple[float, float]], bool]] = []
    cur_pts: list[tuple[float, float]] = []
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    prev_ctrl: Optional[tuple[float, float]] = None
    prev_cmd = ""
    i = 0
    cmd = ""

    def _next_num() -> Optional[float]:
        nonlocal i
        if i >= len(tokens) or tokens[i].isalpha():
            return None
        try:
            val = float(tokens[i])
        except ValueError:
            i += 1
            return None
        i += 1
        return val

    def _next_flag() -> Optional[int]:
        """Parse SVG arc single-digit flag (`0` or `1`), splitting compact forms like `0110`."""
        nonlocal i
        if i >= len(tokens) or tokens[i].isalpha():
            return None
        tok = tokens[i]
        if tok[0] in ("0", "1"):
            flag = int(tok[0])
            rest = tok[1:]
            if rest:
                tokens[i] = rest
            else:
                i += 1
            return flag
        val = _next_num()
        return None if val is None else (1 if int(round(val)) else 0)

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
        elif not cmd:
            i += 1
            continue

        if cmd in ("Z", "z"):
            if len(cur_pts) >= 2:
                subpaths.append((cur_pts, True))
            cur_pts = []
            cx, cy = sx, sy
            prev_ctrl = None
            prev_cmd = cmd
            cmd = ""
            continue

        if i >= len(tokens) or tokens[i].isalpha():
            continue

        rel = cmd.islower()
        up = cmd.upper()

        if up == "M":
            nx, ny = _next_num(), _next_num()
            if nx is None or ny is None:
                break
            x = nx + (cx if rel else 0.0)
            y = ny + (cy if rel else 0.0)
            if len(cur_pts) >= 2:
                subpaths.append((cur_pts, False))
            cur_pts = [(x, y)]
            cx, cy = x, y
            sx, sy = x, y
            prev_ctrl = None
            prev_cmd = cmd
            cmd = "l" if rel else "L"
        elif up == "L":
            nx, ny = _next_num(), _next_num()
            if nx is None or ny is None:
                break
            x = nx + (cx if rel else 0.0)
            y = ny + (cy if rel else 0.0)
            cur_pts.append((x, y))
            cx, cy = x, y
            prev_ctrl = None
            prev_cmd = cmd
        elif up == "H":
            nx = _next_num()
            if nx is None:
                break
            x = nx + (cx if rel else 0.0)
            cur_pts.append((x, cy))
            cx = x
            prev_ctrl = None
            prev_cmd = cmd
        elif up == "V":
            ny = _next_num()
            if ny is None:
                break
            y = ny + (cy if rel else 0.0)
            cur_pts.append((cx, y))
            cy = y
            prev_ctrl = None
            prev_cmd = cmd
        elif up == "Q":
            vals = [_next_num() for _ in range(4)]
            if any(v is None for v in vals):
                break
            qx = vals[0] + (cx if rel else 0.0)  # type: ignore[operator]
            qy = vals[1] + (cy if rel else 0.0)  # type: ignore[operator]
            x = vals[2] + (cx if rel else 0.0)  # type: ignore[operator]
            y = vals[3] + (cy if rel else 0.0)  # type: ignore[operator]
            for s_i in range(1, 9):
                t = s_i / 8.0
                mt = 1.0 - t
                px = mt * mt * cx + 2 * mt * t * qx + t * t * x
                py = mt * mt * cy + 2 * mt * t * qy + t * t * y
                cur_pts.append((px, py))
            prev_ctrl = (qx, qy)
            cx, cy = x, y
            prev_cmd = cmd
        elif up == "T":
            if prev_cmd.upper() in ("Q", "T") and prev_ctrl is not None:
                qx, qy = 2 * cx - prev_ctrl[0], 2 * cy - prev_ctrl[1]
            else:
                qx, qy = cx, cy
            nx, ny = _next_num(), _next_num()
            if nx is None or ny is None:
                break
            x = nx + (cx if rel else 0.0)
            y = ny + (cy if rel else 0.0)
            for s_i in range(1, 9):
                t = s_i / 8.0
                mt = 1.0 - t
                cur_pts.append((mt * mt * cx + 2 * mt * t * qx + t * t * x, mt * mt * cy + 2 * mt * t * qy + t * t * y))
            prev_ctrl = (qx, qy)
            cx, cy = x, y
            prev_cmd = cmd
        elif up == "C":
            vals = [_next_num() for _ in range(6)]
            if any(v is None for v in vals):
                break
            x1 = vals[0] + (cx if rel else 0.0)  # type: ignore[operator]
            y1 = vals[1] + (cy if rel else 0.0)  # type: ignore[operator]
            x2 = vals[2] + (cx if rel else 0.0)  # type: ignore[operator]
            y2 = vals[3] + (cy if rel else 0.0)  # type: ignore[operator]
            x = vals[4] + (cx if rel else 0.0)  # type: ignore[operator]
            y = vals[5] + (cy if rel else 0.0)  # type: ignore[operator]
            for s_i in range(1, 11):
                t = s_i / 10.0
                mt = 1.0 - t
                px = mt**3 * cx + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x
                py = mt**3 * cy + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y
                cur_pts.append((px, py))
            prev_ctrl = (x2, y2)
            cx, cy = x, y
            prev_cmd = cmd
        elif up == "S":
            if prev_cmd.upper() in ("C", "S") and prev_ctrl is not None:
                x1, y1 = 2 * cx - prev_ctrl[0], 2 * cy - prev_ctrl[1]
            else:
                x1, y1 = cx, cy
            vals = [_next_num() for _ in range(4)]
            if any(v is None for v in vals):
                break
            x2 = vals[0] + (cx if rel else 0.0)  # type: ignore[operator]
            y2 = vals[1] + (cy if rel else 0.0)  # type: ignore[operator]
            x = vals[2] + (cx if rel else 0.0)  # type: ignore[operator]
            y = vals[3] + (cy if rel else 0.0)  # type: ignore[operator]
            for s_i in range(1, 11):
                t = s_i / 10.0
                mt = 1.0 - t
                px = mt**3 * cx + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x
                py = mt**3 * cy + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y
                cur_pts.append((px, py))
            prev_ctrl = (x2, y2)
            cx, cy = x, y
            prev_cmd = cmd
        elif up == "A":
            rx = _next_num()
            ry = _next_num()
            rot = _next_num()
            large = _next_flag()
            swp = _next_flag()
            nx = _next_num()
            ny = _next_num()
            if any(v is None for v in (rx, ry, rot, large, swp, nx, ny)):
                break
            x = nx + (cx if rel else 0.0)  # type: ignore[operator]
            y = ny + (cy if rel else 0.0)  # type: ignore[operator]
            cur_pts.extend(_arc_to_points(cx, cy, rx, ry, rot, large, swp, x, y))  # type: ignore[arg-type]
            cx, cy = x, y
            prev_ctrl = None
            prev_cmd = cmd
        else:
            i += 1

    if len(cur_pts) >= 2:
        subpaths.append((cur_pts, False))
    return subpaths


def _add_freeform_subpaths(
    slide,
    subpaths: Sequence[tuple[list[tuple[float, float]], bool]],
    xform: Affine2D,
    scale_x_emu: float,
    scale_y_emu: float,
    off_x_emu: float,
    off_y_emu: float,
):
    """Build a single native PowerPoint `custGeom` shape supporting 1 or multiple subpaths."""
    mapped: list[tuple[list[tuple[int, int]], bool]] = []
    all_xs: list[int] = []
    all_ys: list[int] = []
    for pts, closed in subpaths:
        e_pts: list[tuple[int, int]] = []
        for px, py in pts:
            gx, gy = _apply_pt(xform, px, py)
            ex = int(round(off_x_emu + gx * scale_x_emu))
            ey = int(round(off_y_emu + gy * scale_y_emu))
            e_pts.append((ex, ey))
            all_xs.append(ex)
            all_ys.append(ey)
        if len(e_pts) >= 2:
            mapped.append((e_pts, closed))

    if not mapped:
        return None

    min_x, max_x = min(all_xs), max(all_xs)
    min_y, max_y = min(all_ys), max(all_ys)
    w_emu = max(1270, max_x - min_x)
    h_emu = max(1270, max_y - min_y)

    first_pts, first_closed = mapped[0]
    fb = slide.shapes.build_freeform(Emu(first_pts[0][0]), Emu(first_pts[0][1]))
    fb.add_line_segments([(Emu(px), Emu(py)) for px, py in first_pts[1:]], close=first_closed)
    shape = fb.convert_to_shape()

    if len(mapped) > 1:
        # Rewrite <a:pathLst> across the full multi-subpath bounding box so compound icons work cleanly
        sp_pr = shape._element.spPr
        shape.left = Emu(min_x)
        shape.top = Emu(min_y)
        shape.width = Emu(w_emu)
        shape.height = Emu(h_emu)
        cust = sp_pr.find(qn("a:custGeom"))
        if cust is not None:
            path_lst = cust.find(qn("a:pathLst"))
            if path_lst is not None:
                for old_p in list(path_lst):
                    path_lst.remove(old_p)
                for e_pts, closed in mapped:
                    p_el = LET.SubElement(path_lst, qn("a:path"))
                    p_el.set("w", str(w_emu))
                    p_el.set("h", str(h_emu))
                    mv = LET.SubElement(p_el, qn("a:moveTo"))
                    pt0 = LET.SubElement(mv, qn("a:pt"))
                    pt0.set("x", str(e_pts[0][0] - min_x))
                    pt0.set("y", str(e_pts[0][1] - min_y))
                    for ex, ey in e_pts[1:]:
                        ln = LET.SubElement(p_el, qn("a:lnTo"))
                        pt = LET.SubElement(ln, qn("a:pt"))
                        pt.set("x", str(ex - min_x))
                        pt.set("y", str(ey - min_y))
                    if closed:
                        LET.SubElement(p_el, qn("a:close"))
    return shape


# ---------------------------------------------------------------------------
# Main Compiler: Add SVG Elements onto a `python-pptx` Slide
# ---------------------------------------------------------------------------


def _char_w_factor(ch: str) -> float:
    if ord(ch) > 127:
        return 1.03
    if ch.isupper():
        return 0.68
    if ch.isdigit():
        return 0.60
    if ch in " .,;:'\"|!ilI":
        return 0.35
    return 0.56


def add_svg_as_native_pptx_shapes(
    slide,
    svg_text: str,
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    font_face: str = "微软雅黑",
) -> dict[str, int]:
    """
    Parse an SVG document and emit 100% native PowerPoint vector shapes & editable textboxes onto `slide`.
    Returns statistics `{"shapes": N, "lines": M, "textboxes": K, "fused_badges": B}`.
    """
    cleaned_xml = svg_text.strip()
    if cleaned_xml.startswith("```"):
        cleaned_xml = re.sub(r"^```[a-zA-Z0-9_+.-]*\s*", "", cleaned_xml)
        cleaned_xml = re.sub(r"\s*```$", "", cleaned_xml)
    root = parse_safe_xml(sanitize_svg(cleaned_xml))

    vb_attr = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if vb_attr:
        vb_nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", vb_attr)]
        vb_x, vb_y, vb_w, vb_h = (vb_nums if len(vb_nums) >= 4 else [0.0, 0.0, 1920.0, 1080.0])[:4]
    else:
        vb_x, vb_y = 0.0, 0.0
        vb_w = _parse_float(root.attrib.get("width"), 1920.0)
        vb_h = _parse_float(root.attrib.get("height"), 1080.0)
    vb_w = max(1.0, vb_w)
    vb_h = max(1.0, vb_h)

    scale_x_in = slide_w_in / vb_w
    scale_y_in = slide_h_in / vb_h
    scale_x_emu = float(Inches(slide_w_in)) / vb_w
    scale_y_emu = float(Inches(slide_h_in)) / vb_h
    off_x_emu = -vb_x * scale_x_emu
    off_y_emu = -vb_y * scale_y_emu
    scale_pt = min(slide_w_in * 72.0 / vb_w, slide_h_in * 72.0 / vb_h)

    css_rules = _parse_css_classes(root)
    grads, shadow_ids = _parse_gradients_and_shadows(root)

    # Pre-collect vertical divider lines & card container rects in global SVG coords so left-aligned
    # text paragraphs know their natural column right margin for seamless word wrapping!
    divider_xs: list[tuple[float, float, float]] = []  # (x, y1, y2)
    container_rects: list[tuple[float, float, float, float]] = []  # (x, y, w, h)

    def _prescan(el: ET.Element, xform: Affine2D) -> None:
        tag = _local_tag(el.tag)
        if tag in ("defs", "style", "clipPath", "mask", "filter"):
            return
        cur_xf = _mul_affine(xform, _parse_transform(el.attrib.get("transform")))
        if tag == "line":
            lx1, ly1 = _apply_pt(cur_xf, _parse_float(el.attrib.get("x1")), _parse_float(el.attrib.get("y1")))
            lx2, ly2 = _apply_pt(cur_xf, _parse_float(el.attrib.get("x2")), _parse_float(el.attrib.get("y2")))
            if abs(lx1 - lx2) <= 2.0 and abs(ly2 - ly1) >= 24.0:
                divider_xs.append((0.5 * (lx1 + lx2), min(ly1, ly2), max(ly1, ly2)))
        elif tag == "rect":
            rx0 = _parse_float(el.attrib.get("x"))
            ry0 = _parse_float(el.attrib.get("y"))
            rw0 = _parse_float(el.attrib.get("width"))
            rh0 = _parse_float(el.attrib.get("height"))
            gx1, gy1 = _apply_pt(cur_xf, rx0, ry0)
            gx2, gy2 = _apply_pt(cur_xf, rx0 + rw0, ry0 + rh0)
            gw, gh = abs(gx2 - gx1), abs(gy2 - gy1)
            if 120.0 <= gw < vb_w * 0.96 and gh >= 40.0:
                container_rects.append((min(gx1, gx2), min(gy1, gy2), gw, gh))
        for child in el:
            _prescan(child, cur_xf)

    _prescan(root, IDENTITY_AFFINE)

    stats = {"shapes": 0, "lines": 0, "textboxes": 0, "fused_badges": 0}
    recent_badges: list[_PendingBadgeShape] = []
    bg_assigned = False

    def _resolve_props(el: ET.Element, inherited: dict[str, str]) -> dict[str, str]:
        tag = _local_tag(el.tag)
        merged = dict(inherited)
        if tag in css_rules:
            merged.update(css_rules[tag])
        cls_attr = el.attrib.get("class", "")
        for cname in cls_attr.split():
            if f".{cname}" in css_rules:
                merged.update(css_rules[f".{cname}"])
        el_id = el.attrib.get("id", "")
        if el_id and f"#{el_id}" in css_rules:
            merged.update(css_rules[f"#{el_id}"])
        for k in (
            "fill",
            "stroke",
            "stroke-width",
            "stroke-dasharray",
            "opacity",
            "fill-opacity",
            "stroke-opacity",
            "font-size",
            "font-weight",
            "font-family",
            "text-anchor",
            "letter-spacing",
            "filter",
            "display",
            "visibility",
        ):
            if k in el.attrib:
                merged[k] = el.attrib[k]
        merged.update(_parse_inline_style(el.attrib.get("style")))
        return merged

    def _walk(el: ET.Element, xform: Affine2D, parent_props: dict[str, str]) -> None:
        nonlocal bg_assigned
        tag = _local_tag(el.tag)
        if tag in ("defs", "style", "title", "desc", "metadata", "clipPath", "mask", "filter", "linearGradient", "radialGradient"):
            return

        props = _resolve_props(el, parent_props)
        if props.get("display", "").lower() == "none" or props.get("visibility", "").lower() == "hidden":
            return

        cur_xf = _mul_affine(xform, _parse_transform(el.attrib.get("transform")))
        # Do not cascade element-local filter/opacity multiplication onto children simultaneously
        child_inherited = {k: v for k, v in props.items() if k not in ("filter", "opacity")}

        if tag in ("svg", "g"):
            for child in el:
                _walk(child, cur_xf, child_inherited)
            return

        if tag == "rect":
            rx0 = _parse_float(el.attrib.get("x"), 0.0, vb_w)
            ry0 = _parse_float(el.attrib.get("y"), 0.0, vb_h)
            rw0 = _parse_float(el.attrib.get("width"), 0.0, vb_w)
            rh0 = _parse_float(el.attrib.get("height"), 0.0, vb_h)
            if rw0 <= 0.1 or rh0 <= 0.1:
                return
            gx1, gy1 = _apply_pt(cur_xf, rx0, ry0)
            gx2, gy2 = _apply_pt(cur_xf, rx0 + rw0, ry0 + rh0)
            gx, gy = min(gx1, gx2), min(gy1, gy2)
            gw, gh = abs(gx2 - gx1), abs(gy2 - gy1)

            # Convert full-bleed background <rect> directly to native PowerPoint Slide Background
            if (
                not bg_assigned
                and gw >= vb_w * 0.97
                and gh >= vb_h * 0.97
                and not props.get("stroke")
            ):
                f_col, f_a = _parse_color_and_alpha(props.get("fill", "#FFFFFF"))
                if f_col and f_col.startswith("#") and f_a >= 0.95:
                    slide.background.fill.solid()
                    slide.background.fill.fore_color.rgb = _hex_to_rgbcolor(f_col)
                    bg_assigned = True
                    return

            crx = _parse_float(el.attrib.get("rx"), 0.0) * _affine_scale(cur_xf)
            cry = _parse_float(el.attrib.get("ry"), crx) * _affine_scale(cur_xf)
            rad = max(crx, cry)
            shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rad > 0.4 else MSO_SHAPE.RECTANGLE
            shp = slide.shapes.add_shape(
                shape_type,
                Inches((gx - vb_x) * scale_x_in),
                Inches((gy - vb_y) * scale_y_in),
                Inches(max(0.015, gw * scale_x_in)),
                Inches(max(0.015, gh * scale_y_in)),
            )
            if shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
                min_dim = max(1.0, min(gw, gh))
                shp.adjustments[0] = max(0.0, min(0.5, rad / min_dim))
            _apply_fill_and_stroke(shp, props, grads, shadow_ids, scale_pt)
            stats["shapes"] += 1

            # Track compact pill/badge shapes so centered single-line labels can fuse directly into them
            if gw <= vb_w * 0.24 and gh <= vb_h * 0.08:
                recent_badges.append(_PendingBadgeShape(shape=shp, x=gx, y=gy, w=gw, h=gh))
                if len(recent_badges) > 6:
                    recent_badges.pop(0)
            return

        if tag in ("circle", "ellipse"):
            if tag == "circle":
                cx0 = _parse_float(el.attrib.get("cx"))
                cy0 = _parse_float(el.attrib.get("cy"))
                rx0 = ry0 = _parse_float(el.attrib.get("r"))
            else:
                cx0 = _parse_float(el.attrib.get("cx"))
                cy0 = _parse_float(el.attrib.get("cy"))
                rx0 = _parse_float(el.attrib.get("rx"))
                ry0 = _parse_float(el.attrib.get("ry"))
            if rx0 <= 0.1 or ry0 <= 0.1:
                return
            gx1, gy1 = _apply_pt(cur_xf, cx0 - rx0, cy0 - ry0)
            gx2, gy2 = _apply_pt(cur_xf, cx0 + rx0, cy0 + ry0)
            gx, gy = min(gx1, gx2), min(gy1, gy2)
            gw, gh = abs(gx2 - gx1), abs(gy2 - gy1)
            shp = slide.shapes.add_shape(
                MSO_SHAPE.OVAL,
                Inches((gx - vb_x) * scale_x_in),
                Inches((gy - vb_y) * scale_y_in),
                Inches(max(0.015, gw * scale_x_in)),
                Inches(max(0.015, gh * scale_y_in)),
            )
            _apply_fill_and_stroke(shp, props, grads, shadow_ids, scale_pt)
            stats["shapes"] += 1
            if gw <= vb_w * 0.12 and gh <= vb_h * 0.12:
                recent_badges.append(_PendingBadgeShape(shape=shp, x=gx, y=gy, w=gw, h=gh))
            return

        if tag == "line":
            x1 = _parse_float(el.attrib.get("x1"))
            y1 = _parse_float(el.attrib.get("y1"))
            x2 = _parse_float(el.attrib.get("x2"))
            y2 = _parse_float(el.attrib.get("y2"))
            gx1, gy1 = _apply_pt(cur_xf, x1, y1)
            gx2, gy2 = _apply_pt(cur_xf, x2, y2)
            conn = slide.shapes.add_connector(
                MSO_CONNECTOR.STRAIGHT,
                Inches((gx1 - vb_x) * scale_x_in),
                Inches((gy1 - vb_y) * scale_y_in),
                Inches((gx2 - vb_x) * scale_x_in),
                Inches((gy2 - vb_y) * scale_y_in),
            )
            _apply_fill_and_stroke(conn, props, grads, shadow_ids, scale_pt, default_fill=None, is_line_only=True)
            stats["lines"] += 1
            return

        if tag in ("polygon", "polyline"):
            pts_raw = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", el.attrib.get("points", ""))]
            pts = [(pts_raw[k], pts_raw[k + 1]) for k in range(0, len(pts_raw) - 1, 2)]
            if len(pts) < 2:
                return
            closed = tag == "polygon"
            shp = _add_freeform_subpaths(slide, [(pts, closed)], cur_xf, scale_x_emu, scale_y_emu, off_x_emu, off_y_emu)
            if shp is not None:
                def_fill = "#000000" if closed else "none"
                _apply_fill_and_stroke(shp, props, grads, shadow_ids, scale_pt, default_fill=def_fill)
                stats["shapes"] += 1
            return

        if tag == "path":
            subpaths = _parse_svg_path_subpaths(el.attrib.get("d", ""))
            if not subpaths:
                return
            shp = _add_freeform_subpaths(slide, subpaths, cur_xf, scale_x_emu, scale_y_emu, off_x_emu, off_y_emu)
            if shp is not None:
                any_closed = any(cl for _, cl in subpaths)
                _apply_fill_and_stroke(
                    shp, props, grads, shadow_ids, scale_pt, default_fill="#000000" if any_closed else "none"
                )
                stats["shapes"] += 1
            return

        if tag == "text":
            tx0 = _parse_float(el.attrib.get("x"))
            ty0 = _parse_float(el.attrib.get("y"))
            fs_svg = _parse_float(props.get("font-size"), 16.0) * _affine_scale(cur_xf)
            fs_pt = max(6.0, round(fs_svg * scale_pt * 2.0) / 2.0)

            fw = str(props.get("font-weight", "400")).strip().lower()
            is_bold = fw in ("bold", "bolder", "600", "700", "800", "900")
            anchor = str(props.get("text-anchor", "start")).strip().lower()
            f_col, f_a = _parse_color_and_alpha(props.get("fill", "#0F172A"))
            text_hex = f_col if (f_col and f_col.startswith("#")) else "#0F172A"

            tspans = [c for c in el if _local_tag(c.tag) == "tspan"]
            lines_data: list[tuple[str, float, float, bool, str]] = []  # (txt, gx, dy_svg, bold, hex)

            if tspans:
                # Preserve inline mixed text (el.text + tspan + tail) when tspans share one line
                has_mixed_inline = bool((el.text or "").strip()) or any((ts.tail or "").strip() for ts in tspans)
                has_line_break_tspan = any(("y" in ts.attrib or "dy" in ts.attrib or "x" in ts.attrib) for ts in tspans)
                if has_mixed_inline and not has_line_break_tspan:
                    combined = " ".join("".join(el.itertext()).split()).strip()
                    if not combined:
                        return
                    base_gx, base_gy = _apply_pt(cur_xf, tx0, ty0)
                    lines_data.append((combined, base_gx, 0.0, is_bold, text_hex))
                else:
                    cur_y = ty0
                    first_gx: Optional[float] = None
                    first_gy: Optional[float] = None
                    if (el.text or "").strip():
                        gx_lead, gy_lead = _apply_pt(cur_xf, tx0, cur_y)
                        first_gx, first_gy = gx_lead, gy_lead
                        lines_data.append((el.text.strip(), gx_lead, 0.0, is_bold, text_hex))
                    for ts in tspans:
                        t_str = "".join(ts.itertext()).strip()
                        tail_str = (ts.tail or "").strip()
                        is_first = len(lines_data) == 0
                        if not t_str and not tail_str:
                            continue
                        if t_str:
                            ts_props = _resolve_props(ts, props)
                            ts_x = _parse_float(ts.attrib.get("x"), tx0)
                            if "y" in ts.attrib:
                                new_y = _parse_float(ts.attrib.get("y"), cur_y)
                                dy_val = 0.0 if is_first else (new_y - cur_y)
                                cur_y = new_y
                            else:
                                dy_val = _parse_float(ts.attrib.get("dy"), 0.0 if is_first else fs_svg * 1.35)
                                cur_y += dy_val
                            gx_line, gy_line = _apply_pt(cur_xf, ts_x, cur_y)
                            if first_gx is None:
                                first_gx, first_gy = gx_line, gy_line
                            ts_fw = str(ts_props.get("font-weight", fw)).strip().lower()
                            ts_bold = ts_fw in ("bold", "bolder", "600", "700", "800", "900")
                            tc, _ = _parse_color_and_alpha(ts_props.get("fill", text_hex))
                            lines_data.append(
                                (
                                    t_str,
                                    gx_line,
                                    dy_val * _affine_scale(cur_xf),
                                    ts_bold,
                                    tc if (tc and tc.startswith("#")) else text_hex,
                                )
                            )
                        if tail_str:
                            if lines_data:
                                prev_t, prev_gx, prev_dy, prev_b, prev_hex = lines_data[-1]
                                lines_data[-1] = (f"{prev_t} {tail_str}".strip(), prev_gx, prev_dy, prev_b, prev_hex)
                            else:
                                gx_tail, gy_tail = _apply_pt(cur_xf, tx0, cur_y)
                                first_gx, first_gy = gx_tail, gy_tail
                                lines_data.append((tail_str, gx_tail, 0.0, is_bold, text_hex))
                    if not lines_data or first_gx is None or first_gy is None:
                        return
                    base_gx, base_gy = first_gx, first_gy
            else:
                raw_txt = " ".join("".join(el.itertext()).split()).strip()
                if not raw_txt:
                    return
                base_gx, base_gy = _apply_pt(cur_xf, tx0, ty0)
                lines_data.append((raw_txt, base_gx, 0.0, is_bold, text_hex))

            # Fuse single-line centered badge/pill text directly into its enclosing pill AutoShape!
            if len(lines_data) == 1 and anchor == "middle":
                only_txt, _, _, l_bold, l_hex = lines_data[0]
                vis_cy = base_gy - fs_svg * 0.34
                for badge in reversed(recent_badges):
                    if badge.has_text:
                        continue
                    b_cx = badge.x + badge.w / 2.0
                    b_cy = badge.y + badge.h / 2.0
                    if (
                        badge.x - 4 <= base_gx <= badge.x + badge.w + 4
                        and badge.y - 4 <= vis_cy <= badge.y + badge.h + 4
                        and abs(base_gx - b_cx) <= max(6.0, badge.w * 0.16)
                        and abs(vis_cy - b_cy) <= max(8.0, badge.h * 0.32)
                    ):
                        tf = badge.shape.text_frame
                        tf.clear()
                        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                        tf.word_wrap = False
                        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
                        p = tf.paragraphs[0]
                        p.alignment = PP_ALIGN.CENTER
                        r = p.add_run()
                        r.text = only_txt
                        r.font.name = font_face
                        r.font.size = Pt(fs_pt)
                        r.font.bold = l_bold
                        r.font.color.rgb = _hex_to_rgbcolor(l_hex)
                        badge.has_text = True
                        stats["fused_badges"] += 1
                        return

            # Standalone native editable TextBox
            max_line_units = max(sum(_char_w_factor(ch) for ch in ln[0]) for ln in lines_data)
            est_w_svg = max(fs_svg * 1.8, max_line_units * fs_svg * 1.08)

            if anchor == "middle":
                box_w_svg = est_w_svg * 1.18
                left_svg = base_gx - box_w_svg / 2.0
                ppt_align = PP_ALIGN.CENTER
            elif anchor == "end":
                box_w_svg = est_w_svg * 1.15
                left_svg = base_gx - box_w_svg
                ppt_align = PP_ALIGN.RIGHT
            else:
                ppt_align = PP_ALIGN.LEFT
                left_svg = base_gx
                # Find natural right column fence from vertical dividers or enclosing card containers
                right_limit = vb_w - 24.0
                for dx, dy1, dy2 in divider_xs:
                    if dx > base_gx + 24.0 and (dy1 - 24.0) <= base_gy <= (dy2 + 24.0):
                        right_limit = min(right_limit, dx - 14.0)
                for cx_r, cy_r, cw_r, ch_r in container_rects:
                    if cx_r - 4.0 <= base_gx <= cx_r + cw_r - 16.0 and cy_r - 4.0 <= base_gy <= cy_r + ch_r + 4.0:
                        right_limit = min(right_limit, cx_r + cw_r - 14.0)
                if len(lines_data) >= 2:
                    box_w_svg = max(est_w_svg * 1.05, min(est_w_svg * 1.16, right_limit - left_svg))
                else:
                    box_w_svg = max(est_w_svg * 1.10, min(est_w_svg * 1.15, max(est_w_svg * 1.04, right_limit - left_svg)))

            # SVG `y` is alphabetic baseline (~0.86 * fs_svg below top of CJK/Latin em-box)
            top_svg = base_gy - fs_svg * 0.90
            if len(lines_data) == 1:
                box_h_svg = fs_svg * 1.42
            else:
                total_dy = sum(max(fs_svg * 1.15, ln[2]) for ln in lines_data[1:])
                box_h_svg = total_dy + fs_svg * 1.50

            tb = slide.shapes.add_textbox(
                Inches(max(0.0, (left_svg - vb_x) * scale_x_in)),
                Inches(max(0.0, (top_svg - vb_y) * scale_y_in)),
                Inches(max(0.20, box_w_svg * scale_x_in)),
                Inches(max(0.16, box_h_svg * scale_y_in)),
            )
            tf = tb.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.word_wrap = len(lines_data) >= 2
            tf.vertical_anchor = MSO_ANCHOR.TOP if len(lines_data) >= 2 else MSO_ANCHOR.MIDDLE

            for l_idx, (l_txt, _lx, dy_svg, l_bold, l_hex) in enumerate(lines_data):
                p = tf.paragraphs[0] if l_idx == 0 else tf.add_paragraph()
                p.alignment = ppt_align
                p.space_before = Pt(0)
                p.space_after = Pt(0)
                if len(lines_data) >= 2:
                    pitch_svg = dy_svg if (l_idx > 0 and dy_svg > fs_svg * 0.7) else (
                        lines_data[1][2] if lines_data[1][2] > fs_svg * 0.7 else fs_svg * 1.45
                    )
                    p.line_spacing = Pt(max(fs_pt * 1.08, round(pitch_svg * scale_pt * 2.0) / 2.0))
                r = p.add_run()
                r.text = l_txt
                r.font.name = font_face
                r.font.size = Pt(fs_pt)
                r.font.bold = l_bold
                r.font.color.rgb = _hex_to_rgbcolor(l_hex)

            stats["textboxes"] += 1

    _walk(root, IDENTITY_AFFINE, {})
    return stats


def export_svgs_to_native_pptx(
    svg_texts: Sequence[str],
    output_path: Path,
    *,
    slide_w_in: float = 13.333,
    slide_h_in: float = 7.5,
    title: str = "Gemini PPT Studio (Native Vector)",
    font_face: str = "微软雅黑",
) -> tuple[Path, list[dict[str, int]]]:
    """Compile one or more layered SVGs into a pure 100% vector-shape PowerPoint `.pptx`."""
    prs = Presentation()
    prs.slide_width = Inches(slide_w_in)
    prs.slide_height = Inches(slide_h_in)
    prs.core_properties.author = "Gemini PPT Studio"
    prs.core_properties.title = title

    blank_layout = prs.slide_layouts[6]
    all_stats: list[dict[str, int]] = []
    for svg_str in svg_texts:
        slide = prs.slides.add_slide(blank_layout)
        st = add_svg_as_native_pptx_shapes(
            slide, svg_str, slide_w_in=slide_w_in, slide_h_in=slide_h_in, font_face=font_face
        )
        all_stats.append(st)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path, all_stats
