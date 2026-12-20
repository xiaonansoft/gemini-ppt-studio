"""Upgraded deterministic Markdown PPT Compiler (v2).

Fixes the P0 speaker_notes drop bug in v0.1.0:
- Captures single-line AND multi-line / blockquoted `讲稿备注：` / `演讲备注：` / `Speaker Notes:`
- Preserves exact 1-to-1 slide mapping, YAML frontmatter, design hints,
  render_mode, and transparent_asset_prompt
- Runs `resolve_render_mode()` on every parsed slide and returns structured
  validation diagnostics for the CreationHub live preview panel.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .render_router import resolve_render_mode

_NON_SLIDE_FENCE_RE = re.compile(
    r"^\s*(?:<!--\s*(?:NON_SLIDE|NON_SLIDE_START|以下内容不上页|不上页附录开始)\s*-->|"
    r"#{1,3}\s*附[一二三四五六七八九十\d]+[：:｜|\s].*(?:不上页|参考|附录|备答|核实|不得上屏|讲稿).*)$",
    re.IGNORECASE,
)
_SLIDE_HEADER_RE = re.compile(
    r"^#{1,3}\s*[【\[]?\s*(?:P|Page\s*|Slide\s*|第\s*)(\d+)\s*页?"
    r"(?:[】\]]|[｜|·\-\s：:/]\s*([^】\]\s:：]*))?\s*[】\]]?\s*(?:[｜|·:\-：]\s*)?(.*)$",
    re.IGNORECASE,
)
_SECTION_HEADER_RE = re.compile(r"^##\s*\d+\s*[\.\、]\s*.+$")
_SPEAKER_NOTE_START_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:讲稿备注|演讲备注|演讲者备注|不上屏备注|口播稿|旁白|讲稿|备注|speaker[_\s]?notes?)(?:\s*[（(]不上[页屏][)）])?(?:\*\*)?\s*[：:]\s*(.*)$",
    re.IGNORECASE,
)
_DESIGN_HINT_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:排版建议|配图建议|视觉建议|版式建议|设计建议|画面提示|layout_hint)(?:\*\*)?\s*[：:]\s*(.+)$",
    re.IGNORECASE,
)
_RENDER_MODE_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:渲染模式|分层模式|出片模式|render_mode)(?:\*\*)?\s*[：:]\s*(vector_svg|hybrid_layered|raster_editable|auto)\s*$",
    re.IGNORECASE,
)
_TRANSPARENT_ASSET_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:透明插画|透明插画层|插画部件|transparent_prompt)(?:\*\*)?\s*[：:]\s*(.+)$",
    re.IGNORECASE,
)
_MAIN_TITLE_RE = re.compile(r"^\s*(?:\*\*)?主标题(?:\*\*)?\s*[：:]\s*(.+)$")
_SUB_TITLE_RE = re.compile(r"^\s*(?:\*\*)?副标题(?:\*\*)?\s*[：:]\s*(.+)$")


_SECTION_HEADING_NUM_RE = re.compile(r"^##\s*\d+\s*[\.\、]\s*(.+)$")
_CARD_SECTION_KIND_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("layout", ("视觉布局", "版面网格", "效果图生成", "生图指令", "视觉规范", "设计规范")),
    ("notes", ("演讲者备注", "演讲备注", "讲稿备注", "Q&A")),
    ("content", ("上屏", "精简文案", "核心结论", "页面定位", "页面文案", "正文")),
]


def _detect_card_section_kind(heading_line: str) -> Optional[str]:
    for kind, keywords in _CARD_SECTION_KIND_RULES:
        if any(k in heading_line for k in keywords):
            return kind
    return None


@dataclass
class ParsedSlideSpec:
    page_num: int
    page_role: Optional[str]
    title: str
    content: str
    custom_prompt: str = ""
    render_mode: str = "auto"
    resolved_render_mode: str = "raster_editable"
    render_mode_reason: str = ""
    transparent_asset_prompt: str = ""
    speaker_notes: str = ""
    char_count: int = 0
    has_table: bool = False


@dataclass
class StructuredMarkdownDeck:
    meta: dict[str, str] = field(default_factory=dict)
    cleaned_body: str = ""
    slides: list[ParsedSlideSpec] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_preview_dict(self) -> dict[str, Any]:
        mode_counts: dict[str, int] = {}
        notes_present = 0
        for s in self.slides:
            mode_counts[s.resolved_render_mode] = mode_counts.get(s.resolved_render_mode, 0) + 1
            if s.speaker_notes.strip():
                notes_present += 1
        return {
            "is_structured": len(self.slides) >= 2,
            "meta": self.meta,
            "slide_count": len(self.slides),
            "notes_coverage": {
                "with_notes": notes_present,
                "total": len(self.slides),
                "ratio": round(notes_present / len(self.slides), 2) if self.slides else 0.0,
            },
            "mode_distribution": mode_counts,
            "warnings": self.warnings,
            "slides": [
                {
                    "page_num": s.page_num,
                    "page_role": s.page_role or "内容页",
                    "title": s.title,
                    "content_preview": s.content[:140] + ("…" if len(s.content) > 140 else ""),
                    "char_count": s.char_count,
                    "has_table": s.has_table,
                    "render_mode": s.render_mode,
                    "resolved_render_mode": s.resolved_render_mode,
                    "render_mode_reason": s.render_mode_reason,
                    "has_speaker_notes": bool(s.speaker_notes.strip()),
                    "speaker_notes_preview": s.speaker_notes[:100],
                    "has_custom_prompt": bool(s.custom_prompt.strip()),
                }
                for s in self.slides
            ],
        }


def parse_structured_ppt_markdown(raw_text: str) -> StructuredMarkdownDeck:
    """Deterministically compile structured PPT Markdown into slides with full speaker notes."""
    s = (raw_text or "").replace("\r\n", "\n").strip()
    deck = StructuredMarkdownDeck()
    if not s:
        return deck

    if s.startswith("---\n"):
        end_idx = s.find("\n---\n", 4)
        if end_idx != -1:
            fm_raw = s[4:end_idx]
            s = s[end_idx + 5 :].lstrip()
            for line in fm_raw.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k = k.strip().lower()
                v = v.strip().strip("\"'")
                if k and v:
                    if k == "prompt_skill":
                        k = "skill"
                    deck.meta[k] = v

    kept_lines: list[str] = []
    for line in s.splitlines():
        if _NON_SLIDE_FENCE_RE.match(line):
            break
        kept_lines.append(line)
    cleaned = "\n".join(kept_lines).strip()
    deck.cleaned_body = cleaned
    if not cleaned:
        return deck

    lines = cleaned.splitlines()
    header_hits: list[tuple[int, int, Optional[str], str]] = []
    for idx, line in enumerate(lines):
        m = _SLIDE_HEADER_RE.match(line.strip())
        if m:
            pnum = int(m.group(1))
            prole = (m.group(2) or "").strip() or None
            ptitle = (m.group(3) or "").strip()
            header_hits.append((idx, pnum, prole, ptitle))

    if len(header_hits) < 2:
        deck.warnings.append("未检测到 >=2 个显式分页标题（如 `## 【P1｜封面页】 标题`），提交时将回退到智能切片模式。")
        return deck

    seen_nums: set[int] = set()
    for h_i, (start_line, pnum, prole, ptitle) in enumerate(header_hits):
        is_bare_h1 = lines[start_line].lstrip().startswith("# ") and not lines[start_line].lstrip().startswith("## ")
        # Only treat a bare H1 as a non-slide document masthead when NO explicit H2/H3 slide headers exist anywhere
        has_explicit_h23 = any(
            lines[h[0]].lstrip().startswith("##") for h in header_hits
        )
        next_line_text = lines[start_line + 1].strip() if start_line + 1 < len(lines) else ""
        next_is_md_section = bool(_SECTION_HEADER_RE.match(next_line_text))
        next_is_card_section = next_is_md_section and bool(_detect_card_section_kind(next_line_text))
        if is_bare_h1 and has_explicit_h23 and next_is_md_section and not next_is_card_section:
            deck.warnings.append(f"忽略非分页一级标题：{lines[start_line][:40]}")
            continue
        if pnum in seen_nums:
            deck.warnings.append(f"检测到重复页码 P{pnum}，请检查标题编号。")
        seen_nums.add(pnum)

        end_line = header_hits[h_i + 1][0] if h_i + 1 < len(header_hits) else len(lines)
        block_lines = lines[start_line + 1 : end_line]

        content_lines: list[str] = []
        prompt_parts: list[str] = []
        notes_lines: list[str] = []
        explicit_mode: str = "auto"
        transparent_prompt = ""
        in_prompt_fence = False
        in_notes_block = False
        resolved_title = ptitle
        # Also support structured per-slide design cards (`P01_xxx.md`) with `## 1. 页面定位` ... `## 5. 演讲者备注`
        card_mode = False
        card_section: Optional[str] = None
        card_layout_lines: list[str] = []

        for raw_ln in block_lines:
            stripped = raw_ln.strip()
            if stripped == "---":
                in_notes_block = False
                continue

            m_sec_num = _SECTION_HEADING_NUM_RE.match(stripped)
            if m_sec_num:
                sec_kind = _detect_card_section_kind(stripped)
                if sec_kind:
                    card_mode = True
                    card_section = sec_kind
                    in_notes_block = False
                    continue
                if card_mode:
                    # Unrecognized `## N.` heading must not keep appending to notes/layout
                    card_section = "content"
                    in_notes_block = False
                    continue

            if card_mode:
                if card_section == "layout":
                    card_layout_lines.append(raw_ln)
                    continue
                if card_section == "notes":
                    clean = stripped.lstrip(">-* ").strip()
                    if clean:
                        notes_lines.append(clean)
                    continue
                if card_section == "content":
                    # Skip metadata fields that belong in notes/meta, keep on-screen copy
                    if re.match(r"^-?\s*\*\*(页码|所属模块)\*\*\s*[：:]", stripped):
                        continue
                    content_lines.append(raw_ln)
                    continue
                # Before reaching any recognized section (e.g. "## 1. 页面定位..."), treat as neutral
                content_lines.append(raw_ln)
                continue

            if stripped.startswith("```prompt") or stripped.startswith("```layout"):
                in_prompt_fence = True
                in_notes_block = False
                continue
            if in_prompt_fence:
                if stripped.startswith("```"):
                    in_prompt_fence = False
                elif stripped:
                    prompt_parts.append(stripped)
                continue

            m_mode = _RENDER_MODE_RE.match(raw_ln)
            if m_mode:
                explicit_mode = m_mode.group(1).strip().lower()
                in_notes_block = False
                continue

            m_trans = _TRANSPARENT_ASSET_RE.match(raw_ln)
            if m_trans:
                transparent_prompt = m_trans.group(1).strip()
                in_notes_block = False
                continue

            m_hint = _DESIGN_HINT_RE.match(raw_ln)
            if m_hint:
                prompt_parts.append(m_hint.group(1).strip())
                in_notes_block = False
                continue

            m_note = _SPEAKER_NOTE_START_RE.match(raw_ln)
            if m_note:
                in_notes_block = True
                first_note = m_note.group(1).strip()
                if first_note:
                    notes_lines.append(first_note)
                continue

            if in_notes_block:
                if not stripped:
                    in_notes_block = False
                    continue
                if stripped.startswith(">"):
                    note_cont = stripped.lstrip(">").strip()
                    if note_cont:
                        notes_lines.append(note_cont)
                    continue
                if raw_ln.startswith(("  ", "\t")):
                    notes_lines.append(stripped)
                    continue
                in_notes_block = False

            m_main = _MAIN_TITLE_RE.match(raw_ln)
            if m_main:
                main_val = m_main.group(1).strip()
                if not resolved_title:
                    resolved_title = main_val
                else:
                    content_lines.append(main_val)
                continue

            m_sub = _SUB_TITLE_RE.match(raw_ln)
            if m_sub:
                content_lines.append(m_sub.group(1).strip())
                continue

            content_lines.append(raw_ln)

        body_text = "\n".join(content_lines).strip()
        if card_mode:
            for ln in card_layout_lines:
                s_ln = ln.strip()
                if s_ln:
                    prompt_parts.append(s_ln.lstrip("> ").strip())
        notes_text = "\n".join(notes_lines).strip()
        # If H1 title was "P01 封面与战略定位", extract clean title after page number
        if resolved_title and card_mode:
            resolved_title = resolved_title.strip()
        decision = resolve_render_mode(
            requested_mode=explicit_mode,
            page_role=prole,
            title=resolved_title,
            content=body_text,
            transparent_asset_prompt=transparent_prompt,
        )

        if decision.char_count > 360:
            deck.warnings.append(
                f"P{pnum}《{resolved_title or '未命名'}》字数偏高({decision.char_count}字)，已自动路由至 {decision.mode}，建议精简至 260 字以内。"
            )

        deck.slides.append(
            ParsedSlideSpec(
                page_num=pnum,
                page_role=prole,
                title=resolved_title or f"第 {pnum} 页",
                content=body_text,
                custom_prompt="\n".join(prompt_parts).strip(),
                render_mode=explicit_mode,
                resolved_render_mode=decision.mode,
                render_mode_reason=decision.reason,
                transparent_asset_prompt=transparent_prompt,
                speaker_notes=notes_text,
                char_count=decision.char_count,
                has_table=decision.has_table,
            )
        )

    return deck
