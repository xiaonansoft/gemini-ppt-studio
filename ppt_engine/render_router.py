"""Smart `auto` render-mode router based on page_role and content density.

Prevents dense tables, multi-metric cards, and technical diagrams from being
baked into raster images (where small Chinese text blurs or OCR fails), while
routing hero covers, section dividers, and visual storytelling slides to
hybrid_layered or raster_editable pipelines.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .models_v2 import RenderMode, ResolvedRenderMode

_MD_TABLE_LINE_RE = re.compile(r"^\s*\|.+\|\s*$", re.MULTILINE)
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)、])\s+", re.MULTILINE)
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|万|亿|元|倍|个月|年|ms|GB|TB|kW|吨)?")

_COVER_ROLES = {"cover", "封面", "封面页", "ending", "致谢", "致谢页", "封底", "尾页"}
_SECTION_ROLES = {"section", "transition", "过渡", "过渡页", "章节", "章节页", "章节过渡", "目录", "toc", "目录页"}
_DATA_ROLES = {
    "table", "表格", "表格页", "comparison", "对比", "对比页",
    "roadmap", "路线图", "时间轴", "timeline", "kpi", "数据", "数据页",
    "architecture", "架构", "架构页", "架构图", "metrics", "指标",
}


@dataclass(frozen=True)
class RouteDecision:
    mode: ResolvedRenderMode
    reason: str
    density_score: int
    has_table: bool
    char_count: int
    bullet_count: int


def resolve_render_mode(
    requested_mode: Optional[str],
    page_role: Optional[str],
    title: str = "",
    content: str = "",
    transparent_asset_prompt: str = "",
    has_reference_photo: bool = False,
) -> RouteDecision:
    """Resolve `auto` into one of `vector_svg`, `hybrid_layered`, or `raster_editable`."""
    req: RenderMode = (requested_mode or "auto").strip().lower()  # type: ignore
    body = (content or "").strip()
    role_norm = (page_role or "").strip().lower()

    table_lines = len(_MD_TABLE_LINE_RE.findall(body))
    has_table = table_lines >= 2
    bullet_count = len(_BULLET_LINE_RE.findall(body))
    char_count = len(re.sub(r"\s+", "", body))
    num_tokens = len(_NUMBER_TOKEN_RE.findall(body))

    density_score = (
        (40 if has_table else 0)
        + min(30, bullet_count * 5)
        + min(30, char_count // 12)
        + min(15, num_tokens * 2)
    )

    if req in ("vector_svg", "hybrid_layered", "raster_editable"):
        return RouteDecision(
            mode=req,  # type: ignore
            reason=f"用户/剧本显式指定渲染模式：{req}",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    if (transparent_asset_prompt or "").strip():
        return RouteDecision(
            mode="hybrid_layered",
            reason="检测到透明插画层描述，走「背景 + 透明插画 + 原生文字」分层合成",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    if has_reference_photo:
        return RouteDecision(
            mode="raster_editable",
            reason="含原稿真实配图，走整页创意重排 + PhotoRestore 无损贴回",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    if any(k in role_norm for k in _COVER_ROLES | _SECTION_ROLES):
        return RouteDecision(
            mode="hybrid_layered",
            reason=f"页面角色（{page_role or '封面/过渡'}）偏视觉氛围，优先分层出片保证大标题清晰可编辑",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    if (
        has_table
        or any(k in role_norm for k in _DATA_ROLES)
        or char_count >= 240
        or bullet_count >= 6
        or density_score >= 65
    ):
        reasons = []
        if has_table:
            reasons.append("含 Markdown 表格")
        if char_count >= 240:
            reasons.append(f"高文本密度({char_count}字)")
        if bullet_count >= 6:
            reasons.append(f"多条目({bullet_count}条)")
        if not reasons:
            reasons.append(f"结构化角色({page_role})")
        return RouteDecision(
            mode="vector_svg",
            reason=f"{'、'.join(reasons)}，自动路由至矢量/原生排版避免位图小字模糊",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    if char_count <= 140 and bullet_count <= 4:
        return RouteDecision(
            mode="hybrid_layered",
            reason="中等精炼内容，采用分层模式兼顾视觉质感与文字原生可编辑性",
            density_score=density_score,
            has_table=has_table,
            char_count=char_count,
            bullet_count=bullet_count,
        )

    return RouteDecision(
        mode="raster_editable",
        reason="常规图文综合页，采用整页视觉设计 + 后处理可编辑层重构",
        density_score=density_score,
        has_table=has_table,
        char_count=char_count,
        bullet_count=bullet_count,
    )
