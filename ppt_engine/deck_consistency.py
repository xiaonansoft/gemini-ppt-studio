"""Deterministic 0-Token Storyline Diagnostics & Cross-Slide Consistency Copilot.

Provides three instant (< 10ms, zero LLM calls) capabilities for solution PPT workflows:
1. `audit_deck_storyline`: detects passive/weak noun titles, trailing title punctuation/ellipsis,
   missing cover/closing beats, and >=3 consecutive identical template layouts.
2. `scan_deck_consistency`: detects cross-slide numerical metric conflicts (e.g. P2 says "总投资 680 万元"
   while P9 says "总投资 520 万元"), competing terminology variants (e.g. "机器狗" vs "轮式巡检机器人",
   "摄像头" vs "摄像机"), and builds a clickable index of key numbers across the deck.
3. `batch_replace_in_project`: overlap-safe global find-and-replace across `title`, `content`,
   `speaker_notes`, `template_spec` slots, and `ocr_items[*].new_text`.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional, Sequence

from .schemas import Project, SlideCard
from .template_engine import LAYOUT_CATALOG, infer_template_spec_from_slide

LAYOUT_NAME_MAP: dict[str, str] = {item["id"]: item["name"] for item in LAYOUT_CATALOG}

_PASSIVE_TOPIC_TITLES = {
    "项目背景",
    "背景介绍",
    "行业背景",
    "市场概况",
    "市场分析",
    "现状分析",
    "存在问题",
    "痛点分析",
    "核心痛点",
    "解决方案",
    "方案介绍",
    "总体方案",
    "系统介绍",
    "平台介绍",
    "产品介绍",
    "功能介绍",
    "核心功能",
    "核心优势",
    "方案优势",
    "技术架构",
    "总体架构",
    "系统架构",
    "实施计划",
    "推进计划",
    "投资估算",
    "预算明细",
    "效益分析",
    "总结展望",
    "未来展望",
    "工作总结",
    "下一步计划",
}

_METRIC_ANCHOR_RE = re.compile(
    r"(?P<label>总投资|总预算|项目预算|投资额|建设工期|实施周期|交付周期|投资回收期|回本周期|"
    r"识别准确率|检测准确率|准确率|巡检覆盖率|覆盖率|漏检率|误报率|节能率|利旧率|"
    r"人力成本(?:下降|降低|节约)?|响应(?:速度|时间|时效|耗时)|闭环(?:耗时|时间)|"
    r"(?:定点|纳管|固定)?(?:视频|摄像[头机])(?:数量|路数)?)"
    r"(?P<conn>[：:\s约为达至控制在不超过低于高于]{0,6})"
    r"(?P<val>[+\-<>≤≥]?\s*\d+(?:\.\d+)?\s*(?:万元|亿元|万|亿|元|%|倍|x|X|路|台|套|个|项|天|周|个月|年|小时|分钟|秒|s|ms))"
)

_KEY_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.#])([+\-<>≤≥]?\d+(?:\.\d+)?\s*(?:万元|亿元|万|亿|元|%|倍|路|台|套|个月|小时|分钟|秒|ms|s))(?![A-Za-z0-9])"
)

_BEFORE_AFTER_LINE_RE = re.compile(r"(?:从|由)\s*\d+.*?(?:至|到|降为|升至|提升|压缩|缩短)")

_TERM_SYNONYM_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("移动巡检装备称谓", ("轮式巡检机器人", "四足巡检机器人", "轮式机器狗", "四足机器人", "巡检机器人", "机器狗")),
    ("视频采集设备称谓", ("高清摄像机", "高清摄像头", "定点摄像机", "定点摄像头", "摄像机", "摄像头")),
    ("孪生底座称谓", ("三维数字孪生", "数字孪生", "三维孪生")),
    ("智能体称谓", ("工业智能体", "AI Agent", "智能体", "Agent")),
    ("大模型称谓", ("大语言模型", "多模态大模型", "大模型", "LLM")),
    ("客户方称谓", ("业主单位", "建设单位", "甲方", "客户方")),
]


def _normalize_metric_concept(raw_label: str) -> str:
    if "投资" in raw_label and "回收" not in raw_label:
        return "总投资"
    if "预算" in raw_label:
        return "项目预算"
    if "回收期" in raw_label or "回本" in raw_label:
        return "投资回收期"
    if "工期" in raw_label or "周期" in raw_label:
        return "建设周期"
    if "准确率" in raw_label:
        return "识别准确率"
    if "覆盖率" in raw_label:
        return "巡检覆盖率"
    if "摄像" in raw_label or "视频" in raw_label:
        return "视频/摄像路数"
    if "人力成本" in raw_label:
        return "人力成本降幅"
    if "响应" in raw_label:
        return "异常响应耗时"
    if "闭环" in raw_label:
        return "隐患闭环耗时"
    return raw_label.strip()


def _normalize_val_token(raw_val: str) -> str:
    return re.sub(r"\s+", "", raw_val).strip()


# ---------------------------------------------------------------------------
# 1. Storyline Structural Audit
# ---------------------------------------------------------------------------


def audit_deck_storyline(pages: Sequence[SlideCard]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    layout_sequence: list[dict[str, Any]] = []

    for idx, slide in enumerate(pages):
        role = slide.page_role or ("封面页" if idx == 0 else "正文页")
        if slide.template_spec and isinstance(slide.template_spec, dict) and slide.template_spec.get("layout_id"):
            layout_id = str(slide.template_spec["layout_id"])
        else:
            layout_id = infer_template_spec_from_slide(slide, page_index=idx).layout_id
        layout_name = LAYOUT_NAME_MAP.get(layout_id, layout_id)
        layout_sequence.append(
            {
                "page_id": slide.id,
                "page_num": idx + 1,
                "role": role,
                "title": slide.title,
                "layout_id": layout_id,
                "layout_name": layout_name,
            }
        )

        # Action / Claim Title checks for body pages
        if role == "正文页":
            clean_t = (slide.title or "").strip()
            stripped_prefix = re.sub(r"^(?:[0-9]{1,2}[\.、\s]+|[一二三四五六七八九十]+[、.\s]+)", "", clean_t).strip()
            if not stripped_prefix:
                issues.append(
                    {
                        "page_id": slide.id,
                        "page_num": idx + 1,
                        "kind": "empty_title",
                        "severity": "warning",
                        "message": f"P{idx + 1} 缺少标题",
                        "suggestion": "补充一句明确表达本页核心判断的结论型标题。",
                    }
                )
            elif stripped_prefix in _PASSIVE_TOPIC_TITLES or (
                len(stripped_prefix) <= 6 and not re.search(r"\d|[%倍升降减提破零超达压]", stripped_prefix)
            ):
                issues.append(
                    {
                        "page_id": slide.id,
                        "page_num": idx + 1,
                        "kind": "weak_title",
                        "severity": "info",
                        "message": f"P{idx + 1} 标题「{clean_t}」偏空洞名词标签",
                        "suggestion": "建议改为结论先行判断句（例如点明核心突破、量化成效或因果结论）。",
                    }
                )
            if clean_t.endswith(("...", "…", "。", ".")):
                issues.append(
                    {
                        "page_id": slide.id,
                        "page_num": idx + 1,
                        "kind": "title_punctuation",
                        "severity": "info",
                        "message": f"P{idx + 1} 标题末尾含句号或省略号截断",
                        "suggestion": "移除标题末尾的句号或省略号，保持干脆利落。",
                    }
                )

    # Check >=3 consecutive body slides sharing the exact same layout
    run_start = 0
    while run_start < len(layout_sequence):
        cur = layout_sequence[run_start]
        if cur["role"] != "正文页":
            run_start += 1
            continue
        run_end = run_start + 1
        while (
            run_end < len(layout_sequence)
            and layout_sequence[run_end]["role"] == "正文页"
            and layout_sequence[run_end]["layout_id"] == cur["layout_id"]
        ):
            run_end += 1
        run_len = run_end - run_start
        if run_len >= 3:
            p_from = layout_sequence[run_start]["page_num"]
            p_to = layout_sequence[run_end - 1]["page_num"]
            mid = layout_sequence[run_start + 1]
            issues.append(
                {
                    "page_id": mid["page_id"],
                    "page_num": mid["page_num"],
                    "kind": "layout_collision",
                    "severity": "warning",
                    "message": f"P{p_from}–P{p_to} 连续 {run_len} 页同为「{cur['layout_name']}」版式",
                    "suggestion": "建议将中间页切换为原生对比表、KPI 指标卡或流程时间轴，避免观众视觉疲劳。",
                }
            )
        run_start = run_end

    # Deck-level structural completeness check
    if len(pages) >= 5:
        roles = {item["role"] for item in layout_sequence}
        if "封面页" not in roles:
            issues.append(
                {
                    "page_id": pages[0].id,
                    "page_num": 1,
                    "kind": "missing_cover",
                    "severity": "info",
                    "message": "整套方案未标注「封面页」",
                    "suggestion": "建议将第 1 页角色设为封面页。",
                }
            )
        if "结束页" not in roles:
            issues.append(
                {
                    "page_id": pages[-1].id,
                    "page_num": len(pages),
                    "kind": "missing_closing",
                    "severity": "info",
                    "message": "整套方案缺少收尾「结束页 / 请批事项页」",
                    "suggestion": "建议在末尾补充下一步推进建议或致谢结束页。",
                }
            )

    penalty = sum(10 if x["severity"] == "warning" else 5 for x in issues)
    score = max(40, 100 - penalty)
    return {
        "health_score": score,
        "issue_count": len(issues),
        "issues": issues,
        "layout_sequence": layout_sequence,
    }


# ---------------------------------------------------------------------------
# 2. Cross-Slide Metric & Terminology Consistency Scanner
# ---------------------------------------------------------------------------


def scan_deck_consistency(pages: Sequence[SlideCard]) -> dict[str, Any]:
    # concept -> normalized_val -> list of {page_num, page_id, raw_val, snippet}
    concept_hits: dict[str, dict[str, list[dict[str, Any]]]] = {}
    # normalized_number -> {display, pages: set[int], count: int}
    number_index: dict[str, dict[str, Any]] = {}

    for idx, slide in enumerate(pages):
        pnum = idx + 1
        full_lines = [slide.title or ""] + (slide.content or "").splitlines()
        if slide.speaker_notes:
            full_lines.extend(slide.speaker_notes.splitlines())

        for raw_line in full_lines:
            line = raw_line.strip()
            if not line:
                continue

            # Index recurring key numbers for 1-click quick replace
            for nm in _KEY_NUMBER_RE.finditer(line):
                disp = nm.group(1).strip()
                norm_n = _normalize_val_token(disp)
                slot = number_index.setdefault(
                    norm_n,
                    {"value": disp, "pages": [], "count": 0},
                )
                slot["count"] += 1
                if pnum not in slot["pages"]:
                    slot["pages"].append(pnum)

            # Skip table rows & explicit "from X to Y" lines for cross-page conflict check
            if line.count("|") >= 3 or _BEFORE_AFTER_LINE_RE.search(line):
                continue

            for mm in _METRIC_ANCHOR_RE.finditer(line):
                conn = mm.group("conn") or ""
                if any(w in conn for w in ("从", "由")):
                    continue
                concept = _normalize_metric_concept(mm.group("label"))
                raw_val = mm.group("val").strip()
                norm_val = _normalize_val_token(raw_val)
                c_bucket = concept_hits.setdefault(concept, {})
                v_list = c_bucket.setdefault(norm_val, [])
                if not any(x["page_num"] == pnum for x in v_list):
                    v_list.append(
                        {
                            "page_num": pnum,
                            "page_id": slide.id,
                            "raw_val": raw_val,
                            "snippet": line[:48],
                        }
                    )

    metric_conflicts: list[dict[str, Any]] = []
    for concept, val_map in concept_hits.items():
        if len(val_map) < 2:
            continue
        variants = []
        for norm_val, occs in sorted(val_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            variants.append(
                {
                    "value": occs[0]["raw_val"],
                    "normalized": norm_val,
                    "pages": [o["page_num"] for o in occs],
                    "snippets": [f"P{o['page_num']}: {o['snippet']}" for o in occs[:3]],
                }
            )
        metric_conflicts.append(
            {
                "concept": concept,
                "variants": variants,
                "message": f"「{concept}」在不同页面出现了 {len(variants)} 种不同口径："
                + " vs ".join(f"{v['value']} (P{','.join(map(str, v['pages']))})" for v in variants),
            }
        )

    # Terminology synonym drift detection (masking longer terms first to avoid substring double-counting)
    term_variants: list[dict[str, Any]] = []
    for group_label, candidates in _TERM_SYNONYM_GROUPS:
        ordered = sorted(candidates, key=len, reverse=True)
        found_map: dict[str, list[int]] = {}
        for idx, slide in enumerate(pages):
            pnum = idx + 1
            blob = f"{slide.title or ''}\n{slide.content or ''}\n{slide.speaker_notes or ''}"
            working = blob
            for term in ordered:
                if term.isascii():
                    pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])")
                    if pat.search(working):
                        found_map.setdefault(term, []).append(pnum)
                        working = pat.sub(" " * len(term), working)
                else:
                    if term in working:
                        found_map.setdefault(term, []).append(pnum)
                        working = working.replace(term, " " * len(term))
        if len(found_map) >= 2:
            items = [
                {"term": t, "pages": pgs, "count": len(pgs)}
                for t, pgs in sorted(found_map.items(), key=lambda kv: (-len(kv[1]), -len(kv[0])))
            ]
            term_variants.append(
                {
                    "group": group_label,
                    "variants": items,
                    "recommended": items[0]["term"],
                    "message": f"{group_label}混用："
                    + " / ".join(f"「{it['term']}」(P{','.join(map(str, it['pages']))})" for it in items),
                }
            )

    tracked_numbers = sorted(
        number_index.values(),
        key=lambda item: (-len(item["pages"]), -item["count"]),
    )[:18]

    return {
        "conflict_count": len(metric_conflicts) + len(term_variants),
        "metric_conflicts": metric_conflicts,
        "term_variants": term_variants,
        "tracked_numbers": tracked_numbers,
    }


def build_full_consistency_report(project: Project) -> dict[str, Any]:
    storyline = audit_deck_storyline(project.pages)
    consistency = scan_deck_consistency(project.pages)
    return {
        "project_id": project.id,
        "page_count": len(project.pages),
        "storyline": storyline,
        "consistency": consistency,
    }


# ---------------------------------------------------------------------------
# 3. Overlap-Safe Global Linked Find & Replace
# ---------------------------------------------------------------------------


def _smart_replace_str(text: str, find_text: str, replace_text: str) -> tuple[str, int]:
    """Replace `find_text` with `replace_text` without corrupting already-replaced superstrings."""
    if not text or not find_text or find_text == replace_text:
        return text, 0
    if find_text not in text:
        return text, 0

    if find_text in replace_text:
        sentinel = f"__PPT_REPL_GUARD_{uuid.uuid4().hex}__"
        masked = text.replace(replace_text, sentinel)
        hits = masked.count(find_text)
        if hits == 0:
            return text, 0
        updated = masked.replace(find_text, replace_text).replace(sentinel, replace_text)
        return updated, hits

    hits = text.count(find_text)
    return text.replace(find_text, replace_text), hits


def _replace_in_nested(obj: Any, find_text: str, replace_text: str, *, skip_keys: set[str]) -> tuple[Any, int]:
    if isinstance(obj, str):
        return _smart_replace_str(obj, find_text, replace_text)
    if isinstance(obj, list):
        total = 0
        out_list = []
        for item in obj:
            new_item, c = _replace_in_nested(item, find_text, replace_text, skip_keys=skip_keys)
            out_list.append(new_item)
            total += c
        return out_list, total
    if isinstance(obj, dict):
        total = 0
        out_dict = {}
        for k, v in obj.items():
            if k in skip_keys:
                out_dict[k] = v
            else:
                new_v, c = _replace_in_nested(v, find_text, replace_text, skip_keys=skip_keys)
                out_dict[k] = new_v
                total += c
        return out_dict, total
    return obj, 0


def batch_replace_in_project(
    project: Project,
    find_text: str,
    replace_text: str,
    *,
    include_notes: bool = True,
    page_ids: Optional[Sequence[str]] = None,
) -> dict[str, Any]:
    needle = (find_text or "").strip()
    if not needle:
        raise ValueError("请输入需要查找的原词或数字")
    target = replace_text if replace_text is not None else ""
    if needle == target:
        return {"affected_pages": [], "total_replacements": 0}

    allowed_ids = set(page_ids) if page_ids else None
    affected_pages: list[dict[str, Any]] = []
    total_replacements = 0

    skip_spec_keys = {"layout_id", "theme_id", "asset_path", "asset_url", "placement", "kind"}
    if not include_notes:
        skip_spec_keys.add("speaker_notes")

    for idx, slide in enumerate(project.pages):
        if allowed_ids is not None and slide.id not in allowed_ids:
            continue

        page_hits = 0
        visible_hits = 0
        touched_fields: list[str] = []

        new_title, c_t = _smart_replace_str(slide.title or "", needle, target)
        if c_t:
            slide.title = new_title
            page_hits += c_t
            visible_hits += c_t
            touched_fields.append("标题")

        new_content, c_c = _smart_replace_str(slide.content or "", needle, target)
        if c_c:
            slide.content = new_content
            page_hits += c_c
            visible_hits += c_c
            touched_fields.append("正文")

        if include_notes and slide.speaker_notes:
            new_notes, c_n = _smart_replace_str(slide.speaker_notes, needle, target)
            if c_n:
                slide.speaker_notes = new_notes
                page_hits += c_n
                touched_fields.append("演讲备注")

        if slide.template_spec and isinstance(slide.template_spec, dict):
            new_spec, c_s = _replace_in_nested(
                slide.template_spec, needle, target, skip_keys=skip_spec_keys
            )
            if c_s:
                slide.template_spec = new_spec
                page_hits += c_s
                visible_hits += c_s
                touched_fields.append("原生模板")

        if slide.ocr_items:
            c_ocr_total = 0
            for item in slide.ocr_items:
                cur_txt = item.new_text if item.new_text is not None else item.original_text
                new_ocr, c_o = _smart_replace_str(cur_txt, needle, target)
                if c_o:
                    item.new_text = new_ocr
                    c_ocr_total += c_o
            if c_ocr_total:
                page_hits += c_ocr_total
                visible_hits += c_ocr_total
                touched_fields.append("OCR图层")

        if visible_hits > 0 and slide.generated_image_path:
            slide.content_dirty = True

        if page_hits > 0:
            total_replacements += page_hits
            affected_pages.append(
                {
                    "page_id": slide.id,
                    "page_num": idx + 1,
                    "title": slide.title,
                    "count": page_hits,
                    "fields": touched_fields,
                }
            )

    return {
        "affected_pages": affected_pages,
        "total_replacements": total_replacements,
    }
