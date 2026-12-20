"""Clean-Room Parametric Business Diagram SVG Engine (100% Native PPTX Vector Compatible).

Inspired by the "Search -> Populate JSON -> Deterministic Geometry SVG" paradigm,
without using any third-party AGPL template code or browser-only `<foreignObject>` hacks.

Every generated SVG uses pure geometric primitives (`<rect>`, `<circle>`, `<line>`,
`<polygon>`, `<path>`, `<linearGradient>`, `<text>/<tspan>`) specifically engineered so:
  1. React Web Studio previews them instantaneously at 0ms / 0 Token cost;
  2. `svg_to_pptx.add_svg_as_native_pptx_shapes()` compiles every sector, trapezoid,
     chevron, hub connector, Venn circle, badge, and label into 100% native editable
     PowerPoint AutoShapes, `custGeom` Freeforms, Connectors, and TextBoxes.
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal, Optional, Sequence
from xml.sax.saxutils import escape as _xml_esc

from pydantic import BaseModel, Field

from .schemas import ColorPalette

DiagramKind = Literal[
    "cycle_loop",
    "hub_orbit",
    "quadrant_2x2",
    "pyramid_tiers",
    "funnel_stages",
    "chevron_flow",
    "venn_synergy",
    "tree_decomposition",
]

DIAGRAM_CATALOG: list[dict[str, str]] = [
    {
        "id": "cycle_loop",
        "name": "环形闭环飞轮",
        "badge": "闭环",
        "desc": "适用于 PDCA、感知-研判-处置-复盘、数据自进化飞轮（3~6 节点）",
    },
    {
        "id": "hub_orbit",
        "name": "中心辐射中枢",
        "badge": "中枢",
        "desc": "适用于一脑多端、统一底座赋能多场景、核心平台辐射（3~6 节点）",
    },
    {
        "id": "quadrant_2x2",
        "name": "2×2 战略四象限",
        "badge": "象限",
        "desc": "适用于 SWOT、优先级矩阵、价值×复杂度定位分析（4 象限）",
    },
    {
        "id": "pyramid_tiers",
        "name": "分层金字塔",
        "badge": "金字塔",
        "desc": "适用于顶层战略到底座支撑、层级递进体系（3~5 层）",
    },
    {
        "id": "funnel_stages",
        "name": "阶梯转化漏斗",
        "badge": "漏斗",
        "desc": "适用于层层筛选、告警降噪收敛、商业线索转化率（3~5 阶）",
    },
    {
        "id": "chevron_flow",
        "name": "燕尾箭头工序流",
        "badge": "工序流",
        "desc": "适用于端到端作业链路、N 步法实施工序与阶段交付物（3~6 步）",
    },
    {
        "id": "venn_synergy",
        "name": "维恩交集协同",
        "badge": "交集",
        "desc": "适用于三位一体、双轮驱动、多学科/多要素深度融合（2~3 圆）",
    },
    {
        "id": "tree_decomposition",
        "name": "逻辑树目标拆解",
        "badge": "逻辑树",
        "desc": "适用于核心总纲拆解三大抓手/四大支柱、根因与举措分解（3~5 分支）",
    },
]


class DiagramNode(BaseModel):
    badge: str = ""
    title: str = ""
    detail: str = ""
    metric: str = ""


class DiagramSpec(BaseModel):
    kind: DiagramKind = "cycle_loop"
    center_title: str = ""
    center_subtitle: str = ""
    x_axis_left: str = "基础投入"
    x_axis_right: str = "高战略协同"
    y_axis_bottom: str = "常规稳态"
    y_axis_top: str = "高业务价值"
    nodes: list[DiagramNode] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Color & Typography Geometry Helpers
# ---------------------------------------------------------------------------


def _norm_hex(raw: Optional[str], fallback: str = "#1E3A8A") -> str:
    s = (raw or "").strip().lstrip("#")
    if len(s) == 3 and all(c in "0123456789abcdefABCDEF" for c in s):
        s = "".join(c * 2 for c in s)
    if len(s) >= 6 and all(c in "0123456789abcdefABCDEF" for c in s[:6]):
        return f"#{s[:6].upper()}"
    return fallback.upper()


def _rgb_tuple(hex_color: str) -> tuple[int, int, int]:
    c = _norm_hex(hex_color).lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _lum(hex_color: str) -> float:
    r, g, b = _rgb_tuple(hex_color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _mix(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _rgb_tuple(c1)
    r2, g2, b2 = _rgb_tuple(c2)
    t = max(0.0, min(1.0, t))
    return f"#{int(round(r1 + (r2 - r1) * t)):02X}{int(round(g1 + (g2 - g1) * t)):02X}{int(round(b1 + (b2 - b1) * t)):02X}"


def _diagram_tokens(palette: Optional[ColorPalette]) -> dict[str, Any]:
    main = _norm_hex(palette.main if palette else "#1E3A8A", "#1E3A8A")
    bg = _norm_hex(palette.secondary if palette else "#FFFFFF", "#FFFFFF")
    accent = _norm_hex(palette.accent if palette else "#0EA5E9", "#0EA5E9")
    dark = _lum(bg) < 0.38
    if dark:
        card = _mix(bg, "#FFFFFF", 0.08)
        card_alt = _mix(bg, "#FFFFFF", 0.13)
        border = _mix(bg, "#FFFFFF", 0.19)
        ink = "#F8FAFC"
        muted = "#CBD5E1"
        tint_main = _mix(bg, main, 0.28)
        tint_accent = _mix(bg, accent, 0.26)
    else:
        card = "#F8FAFC"
        card_alt = "#FFFFFF"
        border = "#CBD5E1"
        ink = "#0F172A"
        muted = "#475569"
        tint_main = _mix(main, "#FFFFFF", 0.88)
        tint_accent = _mix(accent, "#FFFFFF", 0.88)
    on_main = "#FFFFFF" if _lum(main) < 0.62 else "#0F172A"
    on_accent = "#FFFFFF" if _lum(accent) < 0.62 else "#0F172A"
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
        "tint_main": tint_main,
        "tint_accent": tint_accent,
        "on_main": on_main,
        "on_accent": on_accent,
    }


def _visual_units(text: str) -> float:
    u = 0.0
    for ch in text or "":
        u += 1.0 if ord(ch) > 127 else 0.56
    return u


def _wrap_cjk_lines(text: str, max_units: float, max_lines: int = 2) -> list[str]:
    s = " ".join((text or "").strip().split())
    if not s:
        return []
    max_units = max(4.0, max_units)
    lines: list[str] = []
    cur = ""
    cur_u = 0.0
    for idx, ch in enumerate(s):
        w = 1.0 if ord(ch) > 127 else 0.56
        if cur and (cur_u + w) > max_units:
            if len(lines) == max_lines - 1:
                remain = s[idx:].strip()
                if remain:
                    trimmed = cur[:-1] if len(cur) > 1 else cur
                    lines.append(trimmed + "…")
                else:
                    lines.append(cur)
                return lines
            lines.append(cur.rstrip())
            cur = ch.lstrip()
            cur_u = w if cur else 0.0
        else:
            cur += ch
            cur_u += w
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _svg_multiline_text(
    x: float,
    y: float,
    lines: Sequence[str],
    *,
    font_size: float = 22.0,
    fill: str = "#0F172A",
    font_weight: str = "400",
    anchor: str = "start",
    line_height: float = 1.38,
) -> str:
    clean = [ln for ln in lines if ln.strip()]
    if not clean:
        return ""
    if len(clean) == 1:
        return (
            f'<text x="{x:.1f}" y="{y:.1f}" font-size="{font_size:.1f}" '
            f'font-weight="{font_weight}" fill="{fill}" text-anchor="{anchor}">'
            f"{_xml_esc(clean[0])}</text>"
        )
    dy = font_size * line_height
    tspans = []
    for i, ln in enumerate(clean):
        if i == 0:
            tspans.append(f'<tspan x="{x:.1f}" y="{y:.1f}">{_xml_esc(ln)}</tspan>')
        else:
            tspans.append(f'<tspan x="{x:.1f}" dy="{dy:.1f}">{_xml_esc(ln)}</tspan>')
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{font_size:.1f}" '
        f'font-weight="{font_weight}" fill="{fill}" text-anchor="{anchor}">'
        + "".join(tspans)
        + "</text>"
    )


def _arrow_head_polygon(tip_x: float, tip_y: float, angle_rad: float, size: float, fill: str) -> str:
    back_x = tip_x - math.cos(angle_rad) * size
    back_y = tip_y - math.sin(angle_rad) * size
    perp_x = -math.sin(angle_rad) * (size * 0.56)
    perp_y = math.cos(angle_rad) * (size * 0.56)
    p1 = f"{tip_x:.1f},{tip_y:.1f}"
    p2 = f"{back_x + perp_x:.1f},{back_y + perp_y:.1f}"
    p3 = f"{back_x - perp_x:.1f},{back_y - perp_y:.1f}"
    return f'<polygon points="{p1} {p2} {p3}" fill="{fill}" />'


# ---------------------------------------------------------------------------
# Stage 1 & 2: Semantic Diagram Router (Search -> Populate JSON, 0 LLM Tokens)
# ---------------------------------------------------------------------------

_METRIC_TOKEN_RE = re.compile(
    r"([+\-<>≤≥~]?\s*\d+(?:\.\d+)?\s*(?:%|倍|万|亿|元|秒|ms|分钟|小时|天|个月|年|路|台|套|类|项))"
)

_DIAGRAM_PATTERNS: list[tuple[DiagramKind, re.Pattern[str]]] = [
    (
        "quadrant_2x2",
        re.compile(r"四象限|象限图|2x2|2×2|SWOT|波士顿矩阵|优先级矩阵|价值[×xX与]复杂度", re.I),
    ),
    (
        "funnel_stages",
        re.compile(r"漏斗|转化率|层层筛选|逐级过滤|逐层收敛|告警收敛|降噪漏斗|线索转化", re.I),
    ),
    (
        "pyramid_tiers",
        re.compile(r"金字塔|顶层设计|塔尖|马斯洛|层级金字塔|从底座到顶层", re.I),
    ),
    (
        "venn_synergy",
        re.compile(r"维恩|交集|三位一体|双轮驱动|铁三角|三者融合|多方协同共振|深度交融", re.I),
    ),
    (
        "cycle_loop",
        re.compile(r"闭环|飞轮|循环|PDCA|周而复始|自进化|自迭代|持续进化|螺旋上升", re.I),
    ),
    (
        "hub_orbit",
        re.compile(r"中枢|一中心|一核多|中心辐射|一脑多端|底座赋能|统一调度|星型拓扑|多端协同|生态全景", re.I),
    ),
    (
        "chevron_flow",
        re.compile(r"燕尾|chevron|工序流|端到端流程|全链路流程|[三四五六]步法|[三四五]步走|流水线", re.I),
    ),
    (
        "tree_decomposition",
        re.compile(r"逻辑树|鱼骨|根因拆解|目标拆解|指标分解|体系拆解|[三四五]大抓手|[三四五]大支柱|举措分解", re.I),
    ),
]


def detect_diagram_kind(
    title: str,
    custom_prompt: str,
    bullets: Sequence[str],
) -> Optional[DiagramKind]:
    """Stage 1 (Search): Match slide intent to one of the 8 consulting diagram families."""
    if len(bullets) < 2:
        return None
    header_blob = f"{title}\n{custom_prompt}"
    full_blob = f"{header_blob}\n" + "\n".join(bullets[:6])

    # Prioritize explicit mentions in title or layout prompt first
    for kind, pat in _DIAGRAM_PATTERNS:
        if pat.search(header_blob):
            return kind

    # Also detect `A -> B -> C -> A` closed cycle or multi-arrow chain in bullets/title
    arrow_chain_hits = sum(1 for b in bullets if ("→" in b or "->" in b))
    if re.search(r"闭环|飞轮|循环", full_blob):
        return "cycle_loop"
    for kind, pat in _DIAGRAM_PATTERNS:
        if pat.search(full_blob):
            return kind
    if arrow_chain_hits >= 2 and len(bullets) >= 3:
        return "chevron_flow"
    return None


def _parse_bullet_to_node(raw: str, idx: int) -> DiagramNode:
    cleaned = re.sub(r"^\s*(?:[-*•·]+|\d+[.)、]|【[^】]{1,8}】)\s*", "", (raw or "").strip())
    cleaned = cleaned.replace("**", "").strip()
    m_metric = _METRIC_TOKEN_RE.search(cleaned)
    metric = m_metric.group(1).strip() if m_metric else ""

    parts = re.split(r"\s*[：:|｜—]+\s*", cleaned, maxsplit=1)
    if len(parts) == 2 and 1 <= len(parts[0]) <= 18:
        n_title = parts[0].strip()
        n_detail = parts[1].strip()
    else:
        # Split on first comma/semicolon if sentence is long
        sub = re.split(r"[，,；;]\s*", cleaned, maxsplit=1)
        if len(sub) == 2 and len(sub[0]) <= 16:
            n_title, n_detail = sub[0].strip(), sub[1].strip()
        else:
            n_title = cleaned[:15]
            n_detail = cleaned[15:].strip() if len(cleaned) > 15 else ""

    return DiagramNode(
        badge=f"{idx + 1:02d}",
        title=n_title or f"核心节点 {idx + 1}",
        detail=n_detail,
        metric=metric,
    )


def _distill_center_label(title: str, kind: DiagramKind) -> tuple[str, str]:
    clean = (title or "").replace("**", "").strip()
    head = re.split(r"[：:——｜|，,]", clean)[0].strip()
    defaults = {
        "cycle_loop": ("智能闭环", "持续自进化"),
        "hub_orbit": ("核心中枢", "统一调度赋能"),
        "venn_synergy": ("协同价值", "深度融合"),
        "tree_decomposition": ("核心总目标", "体系化拆解"),
    }
    def_t, def_sub = defaults.get(kind, ("核心体系", ""))
    if 2 <= len(head) <= 10:
        return head, def_sub
    return def_t, (head[:12] if head else def_sub)


def populate_diagram_spec(
    kind: DiagramKind,
    title: str,
    bullets: Sequence[str],
    *,
    custom_prompt: str = "",
) -> DiagramSpec:
    """Stage 2 (Populate): Fill structured `DiagramSpec` slots deterministically from slide text."""
    max_nodes = {
        "quadrant_2x2": 4,
        "venn_synergy": 3,
        "pyramid_tiers": 5,
        "funnel_stages": 5,
        "tree_decomposition": 5,
        "cycle_loop": 6,
        "hub_orbit": 6,
        "chevron_flow": 6,
    }[kind]
    min_nodes = 4 if kind == "quadrant_2x2" else (2 if kind == "venn_synergy" else 3)

    core_lines: list[str] = []
    explicit_center = ""
    for b in bullets:
        if re.match(r"^(?:中心|中枢|核心目标|交集核心|飞轮核心)\s*[：:]", b):
            explicit_center = re.split(r"[：:]\s*", b, maxsplit=1)[1].strip()[:14]
        else:
            core_lines.append(b)

    # If a single bullet contains an arrow chain `感知 -> 研判 -> 调度 -> 闭环` and total lines < 3, unpack it!
    if len(core_lines) <= 2:
        for b in list(core_lines):
            steps = [s.strip() for s in re.split(r"\s*(?:→|->|⇒|➔)\s*", b) if s.strip()]
            if len(steps) >= 3:
                core_lines = steps
                break

    nodes = [_parse_bullet_to_node(b, i) for i, b in enumerate(core_lines[:max_nodes])]
    while len(nodes) < min_nodes:
        idx = len(nodes)
        nodes.append(
            DiagramNode(
                badge=f"{idx + 1:02d}",
                title=f"关键要素 {idx + 1}",
                detail="点击右侧面板补充该节点说明",
            )
        )

    c_title, c_sub = _distill_center_label(title, kind)
    if explicit_center:
        c_title = explicit_center

    spec = DiagramSpec(
        kind=kind,
        center_title=c_title,
        center_subtitle=c_sub,
        nodes=nodes,
    )
    if kind == "quadrant_2x2" and "SWOT" in f"{title} {custom_prompt}".upper():
        swot_badges = ["S · 优势", "W · 劣势", "O · 机会", "T · 威胁"]
        for i, nd in enumerate(spec.nodes[:4]):
            nd.badge = swot_badges[i]
        spec.x_axis_left = "内部要素"
        spec.x_axis_right = "外部环境"
        spec.y_axis_bottom = "风险挑战"
        spec.y_axis_top = "正向驱动"
    return spec


def infer_diagram_spec(
    title: str,
    custom_prompt: str,
    bullets: Sequence[str],
) -> Optional[DiagramSpec]:
    kind = detect_diagram_kind(title, custom_prompt, bullets)
    if kind is None:
        return None
    return populate_diagram_spec(kind, title, bullets, custom_prompt=custom_prompt)


# ---------------------------------------------------------------------------
# 8 Parametric Geometry Renderers (Pure PowerPoint-Compatible Vector SVG)
# ---------------------------------------------------------------------------


def _render_cycle_loop(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:6]
    n = max(3, len(nodes))
    cx = vx + vw * 0.50
    cy = vy + vh * 0.50
    ring_r = min(vw * 0.175, vh * 0.34)
    core_r = ring_r * 0.52
    node_r = 34.0

    # Outer subtle halo & dashed orbit track
    els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{ring_r + 22:.1f}" fill="{t["tint_main"]}" fill-opacity="0.38" />')
    els.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{ring_r:.1f}" fill="none" '
        f'stroke="{t["main"]}" stroke-width="4" stroke-dasharray="12 8" stroke-opacity="0.55" />'
    )

    # Center flywheel core
    els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{core_r:.1f}" fill="{t["main"]}" stroke="{t["accent"]}" stroke-width="4" />')
    ct_lines = _wrap_cjk_lines(spec.center_title or "核心闭环", 6.5, 2)
    els.append(
        _svg_multiline_text(
            cx,
            cy - (10.0 if len(ct_lines) > 1 else -7.0) - (10.0 if spec.center_subtitle else 0.0),
            ct_lines,
            font_size=24.0,
            fill=t["on_main"],
            font_weight="700",
            anchor="middle",
        )
    )
    if spec.center_subtitle:
        els.append(
            _svg_multiline_text(
                cx,
                cy + core_r * 0.46,
                [_wrap_cjk_lines(spec.center_subtitle, 8.0, 1)[0]],
                font_size=15.0,
                fill=t["on_main"],
                font_weight="600",
                anchor="middle",
            )
        )

    # Directional arrowheads on the orbit midpoints + radial nodes + side callout cards
    card_w = min(460.0, vw * 0.275)
    card_h = min(132.0, (vh - 36.0) / max(2.2, math.ceil(n / 2) + 0.25))

    for i in range(n):
        nd = nodes[i] if i < len(nodes) else DiagramNode(badge=f"{i + 1:02d}", title=f"阶段 {i + 1}")
        ang = -math.pi / 2 + (2 * math.pi * i) / n
        mid_ang = ang + math.pi / n
        # Tangent clockwise arrow at midpoint along ring
        ax = cx + ring_r * math.cos(mid_ang)
        ay = cy + ring_r * math.sin(mid_ang)
        els.append(_arrow_head_polygon(ax, ay, mid_ang + math.pi / 2, 18.0, t["accent"]))

        nx = cx + ring_r * math.cos(ang)
        ny = cy + ring_r * math.sin(ang)
        col = t["main"] if i % 2 == 0 else t["accent"]
        on_col = t["on_main"] if i % 2 == 0 else t["on_accent"]

        # Place callout card cleanly on left or right side so labels never collide with ring
        cos_a = math.cos(ang)
        is_right = cos_a >= -0.05
        card_x = (vx + vw - card_w - 16.0) if is_right else (vx + 16.0)
        card_y = max(vy + 8.0, min(vy + vh - card_h - 8.0, ny - card_h * 0.5))
        anchor_x = card_x if is_right else (card_x + card_w)
        edge_x = nx + (node_r + 4.0 if is_right else -(node_r + 4.0))

        els.append(
            f'<line x1="{edge_x:.1f}" y1="{ny:.1f}" x2="{anchor_x:.1f}" y2="{card_y + card_h * 0.5:.1f}" '
            f'stroke="{col}" stroke-width="2.5" stroke-dasharray="6 5" />'
        )
        els.append(f'<circle cx="{nx:.1f}" cy="{ny:.1f}" r="{node_r:.1f}" fill="{col}" stroke="{t["card_alt"]}" stroke-width="4" />')
        els.append(
            f'<text x="{nx:.1f}" y="{ny + 7:.1f}" font-size="20" font-weight="700" fill="{on_col}" text-anchor="middle">'
            f'{_xml_esc((nd.badge or f"{i + 1:02d}")[:4])}</text>'
        )

        els.append(
            f'<rect x="{card_x:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" height="{card_h:.1f}" rx="16" '
            f'fill="{t["card"]}" stroke="{t["border"]}" stroke-width="2" />'
        )
        els.append(
            f'<rect x="{card_x:.1f}" y="{card_y + 18:.1f}" width="8" height="{card_h - 36:.1f}" rx="4" fill="{col}" />'
        )
        title_str = f"{nd.title}  ({nd.metric})" if nd.metric and nd.metric not in nd.title else nd.title
        els.append(
            _svg_multiline_text(
                card_x + 26.0,
                card_y + 40.0,
                _wrap_cjk_lines(title_str, (card_w - 44.0) / 23.0, 1),
                font_size=22.0,
                fill=t["ink"],
                font_weight="700",
            )
        )
        if nd.detail:
            els.append(
                _svg_multiline_text(
                    card_x + 26.0,
                    card_y + 74.0,
                    _wrap_cjk_lines(nd.detail, (card_w - 44.0) / 18.0, 2),
                    font_size=17.0,
                    fill=t["muted"],
                )
            )
    return els


def _render_hub_orbit(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:6]
    n = max(3, len(nodes))
    cx = vx + vw * 0.50
    cy = vy + vh * 0.50

    left_nodes = nodes[: math.ceil(n / 2)]
    right_nodes = nodes[math.ceil(n / 2) :]

    hub_w = min(330.0, vw * 0.21)
    hub_h = min(220.0, vh * 0.34)
    hx = cx - hub_w / 2
    hy = cy - hub_h / 2

    # Outer radar rings behind central hub
    els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{min(vw, vh) * 0.33:.1f}" fill="{t["tint_main"]}" fill-opacity="0.30" />')
    els.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{min(vw, vh) * 0.25:.1f}" fill="none" '
        f'stroke="{t["accent"]}" stroke-width="2.5" stroke-dasharray="8 8" stroke-opacity="0.55" />'
    )

    card_w = min(510.0, vw * 0.305)

    def _draw_column(col_nodes: list[DiagramNode], is_right: bool, offset_idx: int) -> None:
        cnt = max(1, len(col_nodes))
        gap = 24.0
        card_h = min(156.0, (vh - gap * (cnt + 1)) / cnt)
        total_h = cnt * card_h + (cnt - 1) * gap
        start_y = vy + (vh - total_h) / 2
        card_x = (vx + vw - card_w - 18.0) if is_right else (vx + 18.0)

        for idx_c, nd in enumerate(col_nodes):
            g_idx = offset_idx + idx_c
            cy_card = start_y + idx_c * (card_h + gap)
            mid_y = cy_card + card_h / 2
            col = t["main"] if g_idx % 2 == 0 else t["accent"]
            on_col = t["on_main"] if g_idx % 2 == 0 else t["on_accent"]

            hub_anchor_x = (hx + hub_w) if is_right else hx
            card_anchor_x = card_x if is_right else (card_x + card_w)
            els.append(
                f'<line x1="{hub_anchor_x:.1f}" y1="{cy:.1f}" x2="{card_anchor_x:.1f}" y2="{mid_y:.1f}" '
                f'stroke="{col}" stroke-width="3" />'
            )
            els.append(f'<circle cx="{card_anchor_x:.1f}" cy="{mid_y:.1f}" r="8" fill="{col}" />')

            els.append(
                f'<rect x="{card_x:.1f}" y="{cy_card:.1f}" width="{card_w:.1f}" height="{card_h:.1f}" rx="16" '
                f'fill="{t["card"]}" stroke="{t["border"]}" stroke-width="2" />'
            )
            badge_x = card_x + 20.0
            badge_y = cy_card + 20.0
            els.append(f'<rect x="{badge_x:.1f}" y="{badge_y:.1f}" width="60" height="32" rx="10" fill="{col}" />')
            els.append(
                f'<text x="{badge_x + 30:.1f}" y="{badge_y + 22:.1f}" font-size="16" font-weight="700" '
                f'fill="{on_col}" text-anchor="middle">{_xml_esc((nd.badge or f"0{g_idx + 1}")[:4])}</text>'
            )
            els.append(
                _svg_multiline_text(
                    badge_x + 74.0,
                    badge_y + 24.0,
                    _wrap_cjk_lines(nd.title, (card_w - 114.0) / 23.0, 1),
                    font_size=22.0,
                    fill=t["ink"],
                    font_weight="700",
                )
            )
            if nd.detail:
                els.append(
                    _svg_multiline_text(
                        card_x + 22.0,
                        cy_card + 82.0,
                        _wrap_cjk_lines(nd.detail, (card_w - 44.0) / 17.5, 2),
                        font_size=17.0,
                        fill=t["muted"],
                    )
                )

    _draw_column(left_nodes, False, 0)
    _draw_column(right_nodes, True, len(left_nodes))

    # Central Hub Core Card drawn on top of connector origins
    els.append(
        f'<rect x="{hx:.1f}" y="{hy:.1f}" width="{hub_w:.1f}" height="{hub_h:.1f}" rx="28" '
        f'fill="{t["main"]}" stroke="{t["accent"]}" stroke-width="5" />'
    )
    els.append(
        f'<rect x="{cx - 64:.1f}" y="{hy + 22:.1f}" width="128" height="28" rx="14" fill="{t["accent"]}" />'
    )
    els.append(
        f'<text x="{cx:.1f}" y="{hy + 41:.1f}" font-size="14" font-weight="700" fill="{t["on_accent"]}" text-anchor="middle">CORE HUB</text>'
    )
    els.append(
        _svg_multiline_text(
            cx,
            cy + 4.0,
            _wrap_cjk_lines(spec.center_title or "核心调度中枢", 9.0, 2),
            font_size=28.0,
            fill=t["on_main"],
            font_weight="700",
            anchor="middle",
        )
    )
    if spec.center_subtitle:
        els.append(
            _svg_multiline_text(
                cx,
                hy + hub_h - 28.0,
                _wrap_cjk_lines(spec.center_subtitle, 13.0, 1),
                font_size=16.0,
                fill=t["on_main"],
                anchor="middle",
            )
        )
    return els


def _render_quadrant_2x2(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    pad_x = 120.0
    pad_y = 48.0
    gx = vx + pad_x
    gy = vy + pad_y
    gw = vw - pad_x * 2
    gh = vh - pad_y * 2
    cx = gx + gw / 2
    cy = gy + gh / 2
    gap = 28.0
    qw = (gw - gap * 2) / 2
    qh = (gh - gap * 2) / 2

    quad_positions = [
        (cx + gap, gy),          # Q1 Top-Right (Star / High-High)
        (gx, gy),                # Q2 Top-Left
        (gx, cy + gap),          # Q3 Bottom-Left
        (cx + gap, cy + gap),    # Q4 Bottom-Right
    ]
    nodes = list(spec.nodes[:4])
    while len(nodes) < 4:
        nodes.append(DiagramNode(badge=f"Q{len(nodes) + 1}", title=f"象限 {len(nodes) + 1}"))

    for qi, (qx, qy) in enumerate(quad_positions):
        nd = nodes[qi]
        is_prime = qi == 0
        bg_fill = t["tint_accent"] if is_prime else (t["tint_main"] if qi == 1 else t["card"])
        b_col = t["accent"] if is_prime else (t["main"] if qi in (1, 3) else t["border"])
        pill_col = t["accent"] if is_prime else t["main"]
        on_pill = t["on_accent"] if is_prime else t["on_main"]

        els.append(
            f'<rect x="{qx:.1f}" y="{qy:.1f}" width="{qw:.1f}" height="{qh:.1f}" rx="20" '
            f'fill="{bg_fill}" stroke="{b_col}" stroke-width="{3 if is_prime else 2}" />'
        )
        els.append(f'<rect x="{qx + 24:.1f}" y="{qy + 22:.1f}" width="108" height="34" rx="10" fill="{pill_col}" />')
        els.append(
            f'<text x="{qx + 78:.1f}" y="{qy + 45:.1f}" font-size="16" font-weight="700" '
            f'fill="{on_pill}" text-anchor="middle">{_xml_esc((nd.badge or f"Q{qi + 1}")[:7])}</text>'
        )
        els.append(
            _svg_multiline_text(
                qx + 148.0,
                qy + 47.0,
                _wrap_cjk_lines(nd.title, (qw - 172.0) / 24.0, 1),
                font_size=24.0,
                fill=t["ink"],
                font_weight="700",
            )
        )
        if nd.detail:
            els.append(
                _svg_multiline_text(
                    qx + 26.0,
                    qy + 96.0,
                    _wrap_cjk_lines(nd.detail, (qw - 52.0) / 19.0, 3),
                    font_size=18.5,
                    fill=t["muted"],
                )
            )

    # Orthogonal X & Y Axes with arrowheads and pole pills
    els.append(f'<line x1="{gx - 28:.1f}" y1="{cy:.1f}" x2="{gx + gw + 28:.1f}" y2="{cy:.1f}" stroke="{t["main"]}" stroke-width="4" />')
    els.append(_arrow_head_polygon(gx + gw + 36.0, cy, 0.0, 18.0, t["main"]))
    els.append(f'<line x1="{cx:.1f}" y1="{gy + gh + 22:.1f}" x2="{cx:.1f}" y2="{gy - 22:.1f}" stroke="{t["main"]}" stroke-width="4" />')
    els.append(_arrow_head_polygon(cx, gy - 30.0, -math.pi / 2, 18.0, t["main"]))

    # Axis Labels
    els.append(
        f'<text x="{cx:.1f}" y="{vy + 22:.1f}" font-size="18" font-weight="700" fill="{t["main"]}" text-anchor="middle">'
        f'▲ {_xml_esc(spec.y_axis_top)}</text>'
    )
    els.append(
        f'<text x="{cx:.1f}" y="{vy + vh - 6:.1f}" font-size="17" font-weight="600" fill="{t["muted"]}" text-anchor="middle">'
        f'{_xml_esc(spec.y_axis_bottom)}</text>'
    )
    els.append(
        f'<text x="{vx + 8:.1f}" y="{cy + 6:.1f}" font-size="17" font-weight="600" fill="{t["muted"]}">'
        f'{_xml_esc(spec.x_axis_left)}</text>'
    )
    els.append(
        f'<text x="{vx + vw - 8:.1f}" y="{cy + 6:.1f}" font-size="18" font-weight="700" fill="{t["main"]}" text-anchor="end">'
        f'{_xml_esc(spec.x_axis_right)} ▶</text>'
    )
    return els


def _render_pyramid_or_funnel(
    spec: DiagramSpec,
    t: dict[str, Any],
    vx: float,
    vy: float,
    vw: float,
    vh: float,
    *,
    is_funnel: bool,
) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:5]
    n = max(3, len(nodes))

    shape_cx = vx + vw * 0.30
    max_w = vw * 0.44
    min_w = vw * 0.14
    top_y = vy + 24.0
    avail_h = vh - 48.0
    gap = 12.0
    tier_h = (avail_h - gap * (n - 1)) / n

    card_x = vx + vw * 0.57
    card_w = vw * 0.41

    for i in range(n):
        nd = nodes[i] if i < len(nodes) else DiagramNode(badge=f"0{i + 1}", title=f"层级 {i + 1}")
        y0 = top_y + i * (tier_h + gap)
        y1 = y0 + tier_h

        if is_funnel:
            w_top = max_w - (max_w - min_w) * (i / n)
            w_bot = max_w - (max_w - min_w) * ((i + 1) / n)
        else:
            w_top = (min_w * 0.45 if i == 0 else min_w + (max_w - min_w) * (i / n))
            w_bot = min_w + (max_w - min_w) * ((i + 1) / n)

        p1 = f"{shape_cx - w_top / 2:.1f},{y0:.1f}"
        p2 = f"{shape_cx + w_top / 2:.1f},{y0:.1f}"
        p3 = f"{shape_cx + w_bot / 2:.1f},{y1:.1f}"
        p4 = f"{shape_cx - w_bot / 2:.1f},{y1:.1f}"

        blend = i / max(1, n - 1)
        tier_col = _mix(t["accent"], t["main"], blend if not is_funnel else (1.0 - blend * 0.75))
        on_tier = "#FFFFFF" if _lum(tier_col) < 0.62 else "#0F172A"

        els.append(f'<polygon points="{p1} {p2} {p3} {p4}" fill="{tier_col}" />')
        mid_y = (y0 + y1) / 2
        short_lbl = nd.metric if (is_funnel and nd.metric) else (nd.title[:8] if len(nd.title) <= 8 else f"L{i + 1} {nd.title[:5]}")
        els.append(
            f'<text x="{shape_cx:.1f}" y="{mid_y + 8:.1f}" font-size="22" font-weight="700" '
            f'fill="{on_tier}" text-anchor="middle">{_xml_esc(short_lbl)}</text>'
        )

        # Leader line + right detail card
        right_edge_x = shape_cx + (w_top + w_bot) / 4 + 8.0
        els.append(
            f'<line x1="{right_edge_x:.1f}" y1="{mid_y:.1f}" x2="{card_x - 8:.1f}" y2="{mid_y:.1f}" '
            f'stroke="{tier_col}" stroke-width="2.5" stroke-dasharray="6 4" />'
        )
        els.append(f'<circle cx="{card_x - 8:.1f}" cy="{mid_y:.1f}" r="6" fill="{tier_col}" />')

        ch = max(72.0, tier_h)
        els.append(
            f'<rect x="{card_x:.1f}" y="{y0:.1f}" width="{card_w:.1f}" height="{ch:.1f}" rx="14" '
            f'fill="{t["card"]}" stroke="{t["border"]}" stroke-width="2" />'
        )
        els.append(f'<rect x="{card_x:.1f}" y="{y0 + 14:.1f}" width="8" height="{ch - 28:.1f}" rx="4" fill="{tier_col}" />')

        hdr = f"{nd.badge or f'0{i + 1}'} · {nd.title}"
        if nd.metric and nd.metric not in hdr:
            hdr = f"{hdr}（{nd.metric}）"
        if nd.detail and ch >= 96.0:
            els.append(
                _svg_multiline_text(
                    card_x + 26.0,
                    y0 + 36.0,
                    _wrap_cjk_lines(hdr, (card_w - 44.0) / 22.0, 1),
                    font_size=21.0,
                    fill=t["ink"],
                    font_weight="700",
                )
            )
            els.append(
                _svg_multiline_text(
                    card_x + 26.0,
                    y0 + 68.0,
                    _wrap_cjk_lines(nd.detail, (card_w - 44.0) / 17.5, 2),
                    font_size=17.0,
                    fill=t["muted"],
                )
            )
        else:
            combined = f"{hdr}：{nd.detail}" if nd.detail else hdr
            els.append(
                _svg_multiline_text(
                    card_x + 26.0,
                    mid_y + 7.0,
                    _wrap_cjk_lines(combined, (card_w - 44.0) / 19.5, 1),
                    font_size=19.0,
                    fill=t["ink"],
                    font_weight="700",
                )
            )
    return els


def _render_chevron_flow(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:6]
    n = max(3, len(nodes))
    gap = 16.0
    tip = 26.0
    step_w = (vw - gap * (n - 1)) / n
    chev_y = vy + 22.0
    chev_h = 128.0
    card_y = chev_y + chev_h + 26.0
    card_h = max(220.0, vh - chev_h - 76.0)

    for i in range(n):
        nd = nodes[i] if i < len(nodes) else DiagramNode(badge=f"0{i + 1}", title=f"工序 {i + 1}")
        x0 = vx + i * (step_w + gap)
        x1 = x0 + step_w
        ym = chev_y + chev_h / 2

        if i == 0:
            pts = [
                (x0, chev_y),
                (x1 - tip, chev_y),
                (x1, ym),
                (x1 - tip, chev_y + chev_h),
                (x0, chev_y + chev_h),
            ]
        else:
            pts = [
                (x0 - tip * 0.45, chev_y),
                (x1 - tip, chev_y),
                (x1, ym),
                (x1 - tip, chev_y + chev_h),
                (x0 - tip * 0.45, chev_y + chev_h),
                (x0 + tip * 0.55, ym),
            ]
        pts_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        col = _mix(t["main"], t["accent"], (i / max(1, n - 1)) * 0.65)
        on_col = "#FFFFFF" if _lum(col) < 0.62 else "#0F172A"
        els.append(f'<polygon points="{pts_str}" fill="{col}" />')

        tx_center = (x0 + x1 - tip * 0.3) / 2
        els.append(
            f'<text x="{tx_center:.1f}" y="{chev_y + 42:.1f}" font-size="15" font-weight="700" '
            f'fill="{on_col}" text-anchor="middle">STEP {_xml_esc((nd.badge or f"{i + 1:02d}")[:4])}</text>'
        )
        els.append(
            _svg_multiline_text(
                tx_center,
                chev_y + 84.0,
                _wrap_cjk_lines(nd.title, (step_w - tip - 24.0) / 23.0, 1),
                font_size=22.0,
                fill=on_col,
                font_weight="700",
                anchor="middle",
            )
        )

        # Deliverable detail column card underneath each chevron
        els.append(
            f'<rect x="{x0:.1f}" y="{card_y:.1f}" width="{step_w - tip * 0.4:.1f}" height="{card_h:.1f}" rx="16" '
            f'fill="{t["card"]}" stroke="{t["border"]}" stroke-width="2" />'
        )
        els.append(
            f'<rect x="{x0 + 20:.1f}" y="{card_y + 20:.1f}" width="52" height="6" rx="3" fill="{col}" />'
        )
        if nd.metric:
            els.append(
                f'<text x="{x0 + 22:.1f}" y="{card_y + 66:.1f}" font-size="26" font-weight="700" fill="{col}">'
                f'{_xml_esc(nd.metric[:12])}</text>'
            )
        detail_y = card_y + (108.0 if nd.metric else 62.0)
        body_txt = nd.detail or f"{nd.title}核心动作与交付标准"
        els.append(
            _svg_multiline_text(
                x0 + 22.0,
                detail_y,
                _wrap_cjk_lines(body_txt, (step_w - tip * 0.4 - 44.0) / 18.5, 5),
                font_size=18.0,
                fill=t["muted"],
                line_height=1.45,
            )
        )
    return els


def _render_venn_synergy(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:3]
    n = 2 if len(nodes) == 2 else 3
    while len(nodes) < n:
        nodes.append(DiagramNode(badge=f"0{len(nodes) + 1}", title=f"协同要素 {len(nodes) + 1}"))

    cx = vx + vw * 0.50
    cy = vy + vh * 0.52
    r = min(vw * 0.145, vh * 0.30)
    colors = [t["main"], t["accent"], _mix(t["main"], "#10B981", 0.52)]

    if n == 2:
        centers = [(cx - r * 0.62, cy), (cx + r * 0.62, cy)]
        card_coords = [(vx + 28.0, cy - 95.0), (vx + vw - 468.0, cy - 95.0)]
    else:
        offset = r * 0.58
        centers = [
            (cx, cy - offset * 0.92),
            (cx - offset, cy + offset * 0.68),
            (cx + offset, cy + offset * 0.68),
        ]
        card_coords = [
            (vx + 28.0, vy + 24.0),
            (vx + 28.0, vy + vh - 196.0),
            (vx + vw - 478.0, vy + vh - 196.0),
        ]

    for i, (ccx, ccy) in enumerate(centers):
        col = colors[i % len(colors)]
        els.append(
            f'<circle cx="{ccx:.1f}" cy="{ccy:.1f}" r="{r:.1f}" fill="{col}" fill-opacity="0.20" '
            f'stroke="{col}" stroke-width="4" />'
        )

    # Central intersection core badge
    els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="66" fill="{t["main"]}" stroke="#FFFFFF" stroke-width="4" />')
    els.append(
        _svg_multiline_text(
            cx,
            cy + 6.0,
            _wrap_cjk_lines(spec.center_title or "协同共振", 5.5, 2),
            font_size=20.0,
            fill=t["on_main"],
            font_weight="700",
            anchor="middle",
        )
    )

    card_w = 450.0
    card_h = 168.0
    for i, nd in enumerate(nodes[:n]):
        col = colors[i % len(colors)]
        ccx, ccy = centers[i]
        kx, ky = card_coords[i]
        is_right = kx > cx
        anchor_x = kx if is_right else (kx + card_w)
        els.append(
            f'<line x1="{ccx:.1f}" y1="{ccy:.1f}" x2="{anchor_x:.1f}" y2="{ky + card_h / 2:.1f}" '
            f'stroke="{col}" stroke-width="2.5" stroke-dasharray="6 5" />'
        )
        els.append(
            f'<rect x="{kx:.1f}" y="{ky:.1f}" width="{card_w:.1f}" height="{card_h:.1f}" rx="16" '
            f'fill="{t["card"]}" stroke="{col}" stroke-width="2.5" />'
        )
        els.append(
            _svg_multiline_text(
                kx + 24.0,
                ky + 44.0,
                _wrap_cjk_lines(f"{nd.badge or f'0{i + 1}'} · {nd.title}", (card_w - 48.0) / 23.0, 1),
                font_size=22.0,
                fill=t["ink"],
                font_weight="700",
            )
        )
        if nd.detail:
            els.append(
                _svg_multiline_text(
                    kx + 24.0,
                    ky + 84.0,
                    _wrap_cjk_lines(nd.detail, (card_w - 48.0) / 18.0, 2),
                    font_size=17.5,
                    fill=t["muted"],
                )
            )
    return els


def _render_tree_decomposition(spec: DiagramSpec, t: dict[str, Any], vx: float, vy: float, vw: float, vh: float) -> list[str]:
    els: list[str] = []
    nodes = spec.nodes[:5]
    n = max(3, len(nodes))

    root_w = min(360.0, vw * 0.22)
    root_h = min(210.0, vh * 0.34)
    root_x = vx + 24.0
    root_y = vy + (vh - root_h) / 2
    root_mid_y = root_y + root_h / 2

    bus_x = root_x + root_w + 68.0
    branch_x = bus_x + 68.0
    branch_w = vx + vw - branch_x - 24.0

    gap = 18.0
    card_h = min(136.0, (vh - 24.0 - gap * (n - 1)) / n)
    total_h = n * card_h + (n - 1) * gap
    start_y = vy + (vh - total_h) / 2

    first_mid_y = start_y + card_h / 2
    last_mid_y = start_y + (n - 1) * (card_h + gap) + card_h / 2

    # Orthogonal trunk lines
    els.append(
        f'<line x1="{root_x + root_w:.1f}" y1="{root_mid_y:.1f}" x2="{bus_x:.1f}" y2="{root_mid_y:.1f}" '
        f'stroke="{t["main"]}" stroke-width="4" />'
    )
    els.append(
        f'<line x1="{bus_x:.1f}" y1="{first_mid_y:.1f}" x2="{bus_x:.1f}" y2="{last_mid_y:.1f}" '
        f'stroke="{t["main"]}" stroke-width="4" />'
    )

    # Left Root Card
    els.append(
        f'<rect x="{root_x:.1f}" y="{root_y:.1f}" width="{root_w:.1f}" height="{root_h:.1f}" rx="22" '
        f'fill="{t["main"]}" stroke="{t["accent"]}" stroke-width="4" />'
    )
    els.append(
        f'<rect x="{root_x + 24:.1f}" y="{root_y + 22:.1f}" width="110" height="28" rx="14" fill="{t["accent"]}" />'
    )
    els.append(
        f'<text x="{root_x + 79:.1f}" y="{root_y + 41:.1f}" font-size="14" font-weight="700" '
        f'fill="{t["on_accent"]}" text-anchor="middle">核心总纲</text>'
    )
    els.append(
        _svg_multiline_text(
            root_x + 24.0,
            root_y + 96.0,
            _wrap_cjk_lines(spec.center_title or "总体目标拆解", (root_w - 48.0) / 27.0, 2),
            font_size=26.0,
            fill=t["on_main"],
            font_weight="700",
        )
    )

    # Right Branch Cards
    for i in range(n):
        nd = nodes[i] if i < len(nodes) else DiagramNode(badge=f"0{i + 1}", title=f"关键抓手 {i + 1}")
        by = start_y + i * (card_h + gap)
        b_mid = by + card_h / 2
        col = t["main"] if i % 2 == 0 else t["accent"]
        on_col = t["on_main"] if i % 2 == 0 else t["on_accent"]

        els.append(
            f'<line x1="{bus_x:.1f}" y1="{b_mid:.1f}" x2="{branch_x:.1f}" y2="{b_mid:.1f}" '
            f'stroke="{col}" stroke-width="3.5" />'
        )
        els.append(_arrow_head_polygon(branch_x, b_mid, 0.0, 15.0, col))

        els.append(
            f'<rect x="{branch_x:.1f}" y="{by:.1f}" width="{branch_w:.1f}" height="{card_h:.1f}" rx="16" '
            f'fill="{t["card"]}" stroke="{t["border"]}" stroke-width="2" />'
        )
        els.append(
            f'<rect x="{branch_x + 20:.1f}" y="{b_mid - 20:.1f}" width="64" height="40" rx="12" fill="{col}" />'
        )
        els.append(
            f'<text x="{branch_x + 52:.1f}" y="{b_mid + 7:.1f}" font-size="18" font-weight="700" '
            f'fill="{on_col}" text-anchor="middle">{_xml_esc((nd.badge or f"0{i + 1}")[:4])}</text>'
        )

        title_txt = f"{nd.title}（{nd.metric}）" if nd.metric and nd.metric not in nd.title else nd.title
        if nd.detail and card_h >= 104.0:
            els.append(
                _svg_multiline_text(
                    branch_x + 104.0,
                    by + 44.0,
                    _wrap_cjk_lines(title_txt, (branch_w - 130.0) / 23.0, 1),
                    font_size=22.0,
                    fill=t["ink"],
                    font_weight="700",
                )
            )
            els.append(
                _svg_multiline_text(
                    branch_x + 104.0,
                    by + 82.0,
                    _wrap_cjk_lines(nd.detail, (branch_w - 130.0) / 18.0, 2),
                    font_size=17.5,
                    fill=t["muted"],
                )
            )
        else:
            merged = f"{title_txt}：{nd.detail}" if nd.detail else title_txt
            els.append(
                _svg_multiline_text(
                    branch_x + 104.0,
                    b_mid + 8.0,
                    _wrap_cjk_lines(merged, (branch_w - 130.0) / 20.0, 1),
                    font_size=20.0,
                    fill=t["ink"],
                    font_weight="700",
                )
            )
    return els


def render_diagram_svg(
    spec: DiagramSpec,
    *,
    palette: Optional[ColorPalette] = None,
    viewport: tuple[float, float, float, float] = (0.0, 0.0, 1728.0, 700.0),
    full_slide_viewbox: bool = False,
    slide_vb_size: tuple[float, float] = (1920.0, 1080.0),
) -> str:
    """Render a `DiagramSpec` into pure vector SVG (100% compatible with `svg_to_pptx.py`).

    - When `full_slide_viewbox=False` (default): returns `<svg viewBox="0 0 {vw} {vh}">` for standalone/web embed.
    - When `full_slide_viewbox=True`: places the diagram inside `viewport=(vx, vy, vw, vh)` on a
      `<svg viewBox="0 0 {slide_vb_w} {slide_vb_h}">` WITHOUT a full-bleed background rect, so
      `add_svg_as_native_pptx_shapes` positions every native PowerPoint shape cleanly under the slide header!
    """
    t = _diagram_tokens(palette)
    vx, vy, vw, vh = viewport

    if spec.kind == "cycle_loop":
        elements = _render_cycle_loop(spec, t, vx, vy, vw, vh)
    elif spec.kind == "hub_orbit":
        elements = _render_hub_orbit(spec, t, vx, vy, vw, vh)
    elif spec.kind == "quadrant_2x2":
        elements = _render_quadrant_2x2(spec, t, vx, vy, vw, vh)
    elif spec.kind == "pyramid_tiers":
        elements = _render_pyramid_or_funnel(spec, t, vx, vy, vw, vh, is_funnel=False)
    elif spec.kind == "funnel_stages":
        elements = _render_pyramid_or_funnel(spec, t, vx, vy, vw, vh, is_funnel=True)
    elif spec.kind == "chevron_flow":
        elements = _render_chevron_flow(spec, t, vx, vy, vw, vh)
    elif spec.kind == "venn_synergy":
        elements = _render_venn_synergy(spec, t, vx, vy, vw, vh)
    else:
        elements = _render_tree_decomposition(spec, t, vx, vy, vw, vh)

    if full_slide_viewbox:
        vb_w, vb_h = slide_vb_size
    else:
        vb_w, vb_h = vw, vh

    body = "\n  ".join(elements)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb_w:.0f} {vb_h:.0f}">\n'
        f"  {body}\n"
        f"</svg>"
    )
