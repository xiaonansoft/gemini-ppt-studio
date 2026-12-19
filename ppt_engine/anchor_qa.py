"""Anchor Lock (2-page pilot), Cost Estimator, and Deck QA Contact-Sheet Auditor."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .models_v2 import CostEstimate, DeckQAIssue, DeckQAReport
from .render_router import resolve_render_mode


def select_anchor_pages(pages: Sequence[Any], max_anchors: int = 2) -> list[str]:
    """Pick the best 2 pilot pages: P1 Cover + first substantive content page."""
    if not pages:
        return []
    chosen: list[str] = [pages[0].id]
    if len(pages) == 1 or max_anchors <= 1:
        return chosen

    # Prefer the first non-cover, non-toc, non-transition page
    skip_roles = {"cover", "封面", "封面页", "目录", "toc", "目录页", "过渡", "过渡页", "章节页"}
    for p in pages[1:]:
        role = (getattr(p, "page_role", None) or "").strip().lower()
        if not any(k in role for k in skip_roles):
            chosen.append(p.id)
            break
    if len(chosen) < 2 and len(pages) >= 2:
        chosen.append(pages[1].id)
    return chosen[:max_anchors]


def estimate_generation_cost(
    pages: Sequence[Any],
    *,
    stage: str = "draft",  # "draft" | "final_4k"
    text_provider: str = "gemini",
    image_provider: str = "gemini",
    max_concurrency: int = 3,
    stagger_seconds: float = 1.0,
) -> CostEstimate:
    """Compute pre-flight API call count and realistic wall-clock estimate."""
    mode_breakdown: dict[str, int] = {}
    image_calls = 0
    vision_calls = 0
    upscale_calls = 0

    for p in pages:
        lp = getattr(p, "layer_plan", None)
        tp = getattr(p, "transparent_asset_prompt", "") or (getattr(lp, "transparent_asset_prompt", "") if lp else "")
        has_ref_photo = bool(getattr(p, "extracted_assets", None) or getattr(p, "asset_paths", None))
        decision = resolve_render_mode(
            requested_mode=getattr(p, "render_mode", "auto"),
            page_role=getattr(p, "page_role", None),
            title=getattr(p, "title", ""),
            content=getattr(p, "content", ""),
            transparent_asset_prompt=tp,
            has_reference_photo=has_ref_photo,
        )
        mode_breakdown[decision.mode] = mode_breakdown.get(decision.mode, 0) + 1
        if decision.mode == "vector_svg":
            image_calls += 1
        elif decision.mode == "hybrid_layered":
            vision_calls += 1
            if tp:
                image_calls += 1
        else:
            image_calls += 1
            if stage == "final_4k":
                vision_calls += 1  # reconstruct-layer OCR/box detection

        if stage == "final_4k" and decision.mode != "vector_svg":
            upscale_calls += 1

    eff_conc = max(1, max_concurrency)
    per_batch_sec = 14 if stage == "draft" else 22
    est_sec = int(math.ceil(max(image_calls, 1) / eff_conc) * per_batch_sec + image_calls * stagger_seconds)
    if upscale_calls:
        est_sec += int(math.ceil(upscale_calls / eff_conc) * 10)

    tips: list[str] = []
    if len(pages) >= 6 and stage == "draft":
        tips.append("建议先用「试跑 2 页锚点」锁定视觉基因，再批量生成剩余页面，可避免整套返工。")
    if stage == "draft":
        tips.append("当前为草案阶段（2K），定稿满意后再批量 4K 超分导出，预计节省 50%+ 生图耗时。")
    if mode_breakdown.get("vector_svg", 0) > 0:
        tips.append(f"已自动将 {mode_breakdown['vector_svg']} 页高密度内容路由至矢量/原生模式，既省图又防小字模糊。")

    return CostEstimate(
        page_count=len(pages),
        image_calls=image_calls,
        vision_calls=vision_calls,
        upscale_calls=upscale_calls,
        estimated_seconds=max(5, est_sec),
        provider_plan={"text_vision": text_provider, "image": image_provider},
        mode_breakdown=mode_breakdown,
        tips=tips,
    )


def build_qa_contact_sheet(
    slide_image_paths: Sequence[tuple[int, str]],
    output_path: Path,
    cols: int = 4,
    thumb_size: tuple[int, int] = (480, 270),
) -> Path:
    """Stitch all slide thumbnails into one numbered contact sheet for single-call Vision QA."""
    valid_items = [(pnum, Path(p)) for pnum, p in slide_image_paths if p and Path(p).exists()]
    if not valid_items:
        raise ValueError("No rendered slide images available for QA contact sheet.")

    cols = max(1, int(cols))
    rows = math.ceil(len(valid_items) / cols)
    pad = 16
    label_h = 28
    tw, th = thumb_size
    sheet_w = cols * tw + (cols + 1) * pad
    sheet_h = rows * (th + label_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (sheet_w, sheet_h), color=(241, 245, 249))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    for idx, (pnum, img_path) in enumerate(valid_items):
        r, c = divmod(idx, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + label_h + pad)

        draw.rectangle([x, y, x + tw, y + label_h], fill=(15, 23, 42))
        draw.text((x + 10, y + 7), f"P{pnum:02d}", fill=(255, 255, 255), font=font)

        with Image.open(img_path) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((tw, th), Image.Resampling.LANCZOS)
            # Center inside slot
            ox = x + (tw - im_rgb.width) // 2
            oy = y + label_h + (th - im_rgb.height) // 2
            canvas.paste(im_rgb, (ox, oy))
            draw.rectangle([x, y + label_h, x + tw, y + label_h + th], outline=(203, 213, 225), width=2)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, format="JPEG", quality=88)
    return output_path


DECK_QA_SYSTEM_PROMPT = """你是一位资深演示文稿视觉质检总监。
你会收到一张拼合了整套 PPT 缩略图的 Contact Sheet（每页左上角标有 P01、P02...）。
请严格检查以下 5 项缺陷并仅返回 JSON：
1. color_drift：单页配色明显偏离整体色板
2. text_garbled：中文乱码、重影、错别字或字符粘连
3. layout_overflow：文字贴边溢出、卡片重叠或留白严重失衡
4. style_inconsistency：插画画风或字体体系与锚点页割裂
5. low_contrast：浅字配浅底或深字配深底导致可读性差

JSON Schema:
{
  "overall_score": 0-100,
  "summary": "一句话总结整套视觉一致性",
  "issues": [
    {
      "page_num": 3,
      "severity": "warning" | "error" | "info",
      "category": "color_drift" | "text_garbled" | "layout_overflow" | "style_inconsistency" | "low_contrast",
      "summary": "具体问题描述",
      "suggested_action": "可执行修复建议"
    }
  ]
}
"""


_VALID_QA_SEVERITIES = frozenset({"info", "warning", "error"})
_VALID_QA_CATEGORIES = frozenset(
    {"color_drift", "text_garbled", "layout_overflow", "style_inconsistency", "low_contrast", "missing_asset"}
)


def parse_qa_response(
    raw_json_text: str,
    page_num_to_id: dict[int, str],
    contact_sheet_path: Optional[str] = None,
) -> DeckQAReport:
    """Parse Vision model JSON output safely into a structured DeckQAReport."""
    import re as _re

    cleaned = (raw_json_text or "").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end >= start:
        cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("QA 响应不是有效 JSON 对象")
    issues: list[DeckQAIssue] = []
    for item in data.get("issues") or []:
        if not isinstance(item, dict):
            continue
        raw_pnum = item.get("page_num", 1)
        m = _re.search(r"\d+", str(raw_pnum))
        pnum = max(1, int(m.group(0))) if m else 1
        sev = str(item.get("severity", "warning")).strip().lower()
        if sev not in _VALID_QA_SEVERITIES:
            sev = "warning"
        cat = str(item.get("category", "style_inconsistency")).strip().lower()
        if cat not in _VALID_QA_CATEGORIES:
            cat = "style_inconsistency"
        issues.append(
            DeckQAIssue(
                page_num=pnum,
                page_id=page_num_to_id.get(pnum),
                severity=sev,  # type: ignore[arg-type]
                category=cat,  # type: ignore[arg-type]
                summary=str(item.get("summary", "")),
                suggested_action=str(item.get("suggested_action", "建议对该页执行红笔精修或重绘")),
            )
        )
    try:
        score = int(round(float(data.get("overall_score", 85))))
    except (TypeError, ValueError):
        score = 85
    score = max(0, min(100, score))
    return DeckQAReport(
        overall_score=score,
        contact_sheet_path=contact_sheet_path,
        issues=issues,
        summary=str(data.get("summary", "")),
    )
