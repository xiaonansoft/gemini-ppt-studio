"""Multi-Source Context Basket Ingestion & 10-Second Solution Briefing Gate.

Solves the "single-file blind outline" bottleneck for real solution PPTs:
1. `ingest_context_basket`: accepts mixed uploaded reference materials (`.docx`, `.pdf`,
   `.md`, `.txt`, `.csv`) AND real visual screenshots/photos (`.png`, `.jpg`, `.webp`, `.gif`),
   extracting structured reference text + key numbers in < 50ms (0 LLM tokens).
2. `build_briefing_questions`: generates 3 domain-adaptive single-click + pre-filled
   alignment questions (stance/audience, architecture/layout focus, locked numerical anchors).
3. `compile_briefed_requirements` & `mount_basket_images_to_project`: synthesizes a rich
   requirement prompt for `create_from_outline` and automatically attaches uploaded real
   screenshots to the best-matching `screenshot_showcase` / body slides.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional, Sequence

import pymupdf as fitz

from .parsers import docx_to_markdown
from .schemas import Project
from .security import validate_raster_image_bytes
from .storage import ProjectStore

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_TEXT_EXTS = {".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".yaml", ".yml"}
_KEY_METRIC_RE = re.compile(
    r"(?<![A-Za-z0-9.#])([+\-<>≤≥]?\d+(?:\.\d+)?\s*(?:万元|亿元|万|亿|元|%|倍|路|台|套|个月|天|小时|分钟|秒|ms|s))(?![A-Za-z0-9])"
)
_UI_SLIDE_RE = re.compile(
    r"界面|平台|大屏|截图|看板|监控|系统展示|工作台|实景|现场|样机|演示|showcase|dashboard",
    re.IGNORECASE,
)


def _extract_pdf_text(raw: bytes, max_pages: int = 35, max_chars: int = 16000) -> str:
    doc = fitz.open(stream=raw, filetype="pdf")
    parts: list[str] = []
    total_len = 0
    try:
        for idx in range(min(len(doc), max_pages)):
            txt = (doc[idx].get_text("text") or "").strip()
            if not txt:
                continue
            chunk = f"[PDF 第{idx + 1}页]\n{txt}"
            parts.append(chunk)
            total_len += len(chunk)
            if total_len >= max_chars:
                break
    finally:
        doc.close()
    return "\n\n".join(parts)[:max_chars].strip()


def _decode_text_bytes(raw: bytes, max_chars: int = 16000) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)[:max_chars].strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")[:max_chars].strip()


def ingest_context_basket(
    files: Sequence[tuple[str, bytes]],
    *,
    max_total_chars: int = 24000,
) -> dict[str, Any]:
    """Parse mixed documents and real visual screenshots from a multi-file upload basket."""
    doc_summaries: list[dict[str, Any]] = []
    doc_blocks: list[str] = []
    image_files: list[tuple[str, bytes, str]] = []
    accumulated = 0

    for idx, (filename, raw) in enumerate(files):
        if not raw:
            continue
        safe_name = Path(filename or f"file_{idx + 1}").name
        ext = Path(safe_name).suffix.lower()

        if ext in _IMAGE_EXTS:
            img_ext = validate_raster_image_bytes(raw)
            image_files.append((safe_name, raw, img_ext))
            continue

        extracted = ""
        kind = "文档"
        if ext == ".docx":
            kind = "Word"
            try:
                extracted = docx_to_markdown(raw)
            except Exception as exc:
                raise ValueError(f"无法解析 Word 文档 {safe_name}：{exc}") from exc
        elif ext == ".pdf":
            kind = "PDF"
            try:
                extracted = _extract_pdf_text(raw)
            except Exception as exc:
                raise ValueError(f"无法解析 PDF 文档 {safe_name}：{exc}") from exc
        elif ext in _TEXT_EXTS or not ext:
            kind = "表格/CSV" if ext in (".csv", ".tsv") else "Markdown/文本"
            extracted = _decode_text_bytes(raw)
        else:
            # Try raster image first, otherwise fall back to plain text if readable
            try:
                img_ext = validate_raster_image_bytes(raw)
                image_files.append((safe_name, raw, img_ext))
                continue
            except ValueError as exc:
                raise ValueError(f"暂不支持的资料格式：{safe_name}（支持 .docx/.pdf/.md/.txt/.csv 与图片）") from exc

        if extracted:
            doc_summaries.append(
                {
                    "filename": safe_name,
                    "kind": kind,
                    "char_count": len(extracted),
                }
            )
            remain = max(0, max_total_chars - accumulated)
            if remain > 200:
                clipped = extracted[:remain]
                doc_blocks.append(f"### 参考资料 {len(doc_blocks) + 1}：{safe_name}（{kind}）\n{clipped}")
                accumulated += len(clipped)

    combined_text = "\n\n".join(doc_blocks).strip()

    # Extract top distinct numerical anchors from uploaded docs
    seen_nums: set[str] = set()
    extracted_numbers: list[str] = []
    for m in _KEY_METRIC_RE.finditer(combined_text):
        val = m.group(1).strip()
        norm = re.sub(r"\s+", "", val)
        if norm not in seen_nums:
            seen_nums.add(norm)
            extracted_numbers.append(val)
        if len(extracted_numbers) >= 10:
            break

    # Infer fallback title if user only dropped files without typing a theme
    inferred_theme = ""
    if combined_text:
        for ln in combined_text.splitlines():
            s = ln.strip()
            if s.startswith("### 参考资料"):
                continue
            if s.startswith("#"):
                cand = s.lstrip("#").strip()
                if 3 <= len(cand) <= 45:
                    inferred_theme = cand
                    break
    if not inferred_theme and doc_summaries:
        inferred_theme = Path(doc_summaries[0]["filename"]).stem

    return {
        "doc_summaries": doc_summaries,
        "image_count": len(image_files),
        "image_names": [x[0] for x in image_files],
        "image_files": image_files,
        "total_doc_chars": sum(d["char_count"] for d in doc_summaries),
        "combined_doc_text": combined_text,
        "extracted_numbers": extracted_numbers,
        "inferred_theme": inferred_theme,
    }


def build_briefing_questions(
    theme: str,
    requirements: str,
    basket: dict[str, Any],
) -> dict[str, Any]:
    """Generate an instant (< 30ms, 0-Token) 3-question solution briefing card."""
    blob = f"{theme}\n{requirements}\n{basket.get('combined_doc_text', '')[:3000]}"

    stance_options = [
        "乙方售前方案 / 客户投标汇报（突出痛点对标、总体架构与 ROI）",
        "甲方内部立项请示（突出业务刚需、利旧降本、预算可控与请批决策）",
        "创赛答辩 / 融资路演（突出核心创新突破、关键指标跃迁与商业闭环）",
        "阶段经营复盘 / 项目验收（突出目标达成对照表、真实截图证据与下步计划）",
    ]
    if re.search(r"立项|请示|请批|利旧|内部汇报", blob):
        default_stance = stance_options[1]
    elif re.search(r"答辩|决赛|创赛|路演|融资", blob):
        default_stance = stance_options[2]
    elif re.search(r"复盘|验收|总结|季报|年终", blob):
        default_stance = stance_options[3]
    else:
        default_stance = stance_options[0]

    structure_options = [
        "标准政企/技术解决方案（痛点对比表 + 多层总体架构图 + 预算/成效测算 + 实施路线图）",
        "平台与产品实证导向（分层架构 + 真实系统界面样机展示 + 场景闭环案例）",
        "麦肯锡高管决策摘要（SCQA 结论先行 + 关键 KPI 指标卡 + 行动建议，少字精炼）",
    ]
    default_structure = (
        structure_options[1] if basket.get("image_count", 0) >= 1 else structure_options[0]
    )

    nums = list(basket.get("extracted_numbers") or [])
    for m in _KEY_METRIC_RE.finditer(f"{theme}\n{requirements}"):
        v = m.group(1).strip()
        if v not in nums and len(nums) < 10:
            nums.append(v)
    default_anchors = "、".join(nums[:6]) if nums else ""

    return {
        "inferred_theme": theme.strip() or basket.get("inferred_theme", ""),
        "doc_summaries": basket.get("doc_summaries", []),
        "total_doc_chars": basket.get("total_doc_chars", 0),
        "image_count": basket.get("image_count", 0),
        "image_names": basket.get("image_names", []),
        "extracted_numbers": nums,
        "questions": [
            {
                "id": "stance",
                "label": "1. 汇报立场与决策诉求",
                "options": stance_options,
                "default_value": default_stance,
            },
            {
                "id": "structure_focus",
                "label": "2. 核心架构与版式侧重",
                "options": structure_options,
                "default_value": default_structure,
            },
            {
                "id": "locked_anchors",
                "label": "3. 全篇锁死的关键数字 / 预算 / 术语口径（防跨页前后打架，可自由补充）",
                "placeholder": "例如：总投资 520 万元、定点摄像机 24 路、轮式巡检机器人 2 台、回本周期 12 个月",
                "default_value": default_anchors,
            },
        ],
    }


def compile_briefed_requirements(
    *,
    user_requirements: str,
    answers: Optional[dict[str, str]],
    basket: dict[str, Any],
) -> str:
    """Assemble structured briefing constraints + multi-source digest into `create_from_outline` requirements."""
    blocks: list[str] = []
    if user_requirements.strip():
        blocks.append(f"【用户补充要求】\n{user_requirements.strip()}")

    ans = answers or {}
    brief_lines: list[str] = []
    if ans.get("stance"):
        brief_lines.append(f"- 汇报立场与受众目标：{ans['stance'].strip()}")
    if ans.get("structure_focus"):
        brief_lines.append(f"- 版式与结构重点：{ans['structure_focus'].strip()}")
        if "多层总体架构图" in ans["structure_focus"] or "分层架构" in ans["structure_focus"]:
            brief_lines.append(
                "- 必须专门规划 1 页《总体架构》页，正文按 `层名：模块1 + 模块2 + 模块3` 列出 3~5 层清晰架构，以便原生多层架构栈引擎精准渲染。"
            )
    if ans.get("locked_anchors") and ans["locked_anchors"].strip():
        brief_lines.append(
            f"- 【全篇硬口径红线（严禁前后矛盾或篡改）】：{ans['locked_anchors'].strip()}"
        )
    if basket.get("image_count", 0) > 0:
        img_names = "、".join(basket.get("image_names", [])[:6])
        brief_lines.append(
            f"- 用户已附带 {basket['image_count']} 张真实配图/系统截图（{img_names}），请至少规划 1 页《平台界面/系统实景展示》正文页用于承载真实截图。"
        )
    if brief_lines:
        blocks.append("【方案 3 问对齐锁定约束】\n" + "\n".join(brief_lines))

    doc_text = (basket.get("combined_doc_text") or "").strip()
    if doc_text:
        blocks.append(
            "【多源参考资料摘录（所有事实、参数、金额、专有名词优先忠于以下原始资料，严禁凭空捏造冲突数字）】\n"
            + doc_text
        )
    return "\n\n".join(blocks).strip()


def mount_basket_images_to_project(
    project: Project,
    store: ProjectStore,
    image_files: Sequence[tuple[str, bytes, str]],
) -> int:
    """Save uploaded real screenshots/photos into project assets and bind them to showcase/body slides."""
    if not image_files or not project.pages:
        return 0

    saved_paths: list[str] = []
    for idx, (fname, raw, ext) in enumerate(image_files[:8]):
        stem = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fa5-]+", "_", Path(fname).stem).strip("_")[:24] or f"shot{idx + 1}"
        out = store.save_unique_bytes(project.id, "assets", f"basket_{idx + 1}_{stem}", ext, raw)
        saved_paths.append(str(out))

    # Candidate target slides: prefer UI/platform showcase pages first, then general body pages without tables
    showcase_slides = [
        p
        for p in project.pages
        if (p.page_role or "正文页") == "正文页"
        and _UI_SLIDE_RE.search(f"{p.title}\n{p.custom_prompt}")
    ]
    fallback_body_slides = [
        p
        for p in project.pages
        if (p.page_role or "正文页") == "正文页"
        and p not in showcase_slides
        and "|" not in (p.content or "")
    ]

    targets = showcase_slides or fallback_body_slides or [project.pages[-1]]
    if len(targets) == 1:
        # Put up to 4 screenshots on the dedicated showcase slide (renders 2x2 command-screen grid!)
        targets[0].asset_paths.extend(saved_paths[:4])
        targets[0].template_spec = None
    else:
        # Group up to 2 screenshots on first showcase slide if >=3 images, otherwise 1-per-target
        cursor = 0
        for ti, slide in enumerate(targets):
            if cursor >= len(saved_paths):
                break
            take = 2 if (ti == 0 and len(saved_paths) - cursor >= 2 and slide in showcase_slides) else 1
            slide.asset_paths.extend(saved_paths[cursor : cursor + take])
            slide.template_spec = None
            cursor += take
        if cursor < len(saved_paths):
            targets[0].asset_paths = (targets[0].asset_paths + saved_paths[cursor:])[:5]
            targets[0].template_spec = None

    store.save_project(project)
    return len(saved_paths)
