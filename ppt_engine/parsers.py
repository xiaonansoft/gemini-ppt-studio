"""Document parsers: Word (.docx -> Markdown), PDF -> Slide PNG/JPEG & Reference Strips, and lossless text chunking."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

import pymupdf as fitz  # PyMuPDF
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image


def _format_table_as_markdown(table: Table) -> str:
    rows_data: list[list[str]] = []
    for row in table.rows:
        cells = [cell.text.strip().replace("|", "\\|").replace("\n", "；") for cell in row.cells]
        rows_data.append(cells)
    if not rows_data:
        return ""
    col_count = max(len(r) for r in rows_data)
    if col_count == 0:
        return ""
    normalized = [r + [""] * (col_count - len(r)) for r in rows_data]
    header = normalized[0]
    body = normalized[1:] if len(normalized) > 1 else []
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for r in body:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def docx_to_markdown(source: Union[bytes, str, Path]) -> str:
    """Convert a .docx file into clean Markdown preserving heading hierarchy, lists, and tables."""
    if isinstance(source, (str, Path)):
        doc = Document(str(source))
    else:
        doc = Document(io.BytesIO(source))

    blocks: list[str] = []
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if "heading 1" in style_name or style_name == "title":
                blocks.append(f"# {text}")
            elif "heading 2" in style_name or "subtitle" in style_name:
                blocks.append(f"## {text}")
            elif "heading 3" in style_name:
                blocks.append(f"### {text}")
            elif "heading" in style_name:
                blocks.append(f"#### {text}")
            elif "list" in style_name:
                blocks.append(f"- {text}")
            else:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            md_tbl = _format_table_as_markdown(tbl)
            if md_tbl:
                blocks.append(md_tbl)

    result = "\n\n".join(blocks).strip()
    if not result:
        raise ValueError("Word 文档中未检测到可导入的文字内容。")
    return result


def pdf_to_slide_images(
    source: Union[bytes, str, Path],
    out_dir: Path,
    max_width: int = 1600,
    max_pages: int = 60,
) -> list[Path]:
    """Render each page of a PDF presentation into crisp JPEG slide images."""
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(stream=source, filetype="pdf") if isinstance(source, bytes) else fitz.open(str(source))
    saved: list[Path] = []
    try:
        count = min(len(doc), max_pages)
        for idx in range(count):
            page = doc[idx]
            rect = page.rect
            zoom = min(2.0, max_width / max(1.0, rect.width))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            out_path = out_dir / f"pdf_page_{idx + 1:03d}.jpg"
            pix.save(str(out_path), jpg_quality=88)
            saved.append(out_path)
    finally:
        doc.close()
    if not saved:
        raise ValueError("PDF 文件不包含可渲染的页面。")
    return saved


def pdf_to_reference_strip(
    source: Union[bytes, str, Path],
    max_pages: int = 10,
    max_width: int = 1200,
) -> bytes:
    """Stitch up to 10 PDF pages vertically into a single reference strip for StyleGene region analysis."""
    doc = fitz.open(stream=source, filetype="pdf") if isinstance(source, bytes) else fitz.open(str(source))
    pil_pages: list[Image.Image] = []
    try:
        count = min(len(doc), max_pages)
        for idx in range(count):
            page = doc[idx]
            rect = page.rect
            zoom = max_width / max(1.0, max(rect.width, rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            pil_pages.append(img)
    finally:
        doc.close()

    if not pil_pages:
        raise ValueError("参考 PDF 无法解析页面。")
    strip_w = max(im.width for im in pil_pages)
    strip_h = sum(im.height for im in pil_pages)
    canvas = Image.new("RGB", (strip_w, strip_h), (255, 255, 255))
    cursor_y = 0
    for im in pil_pages:
        canvas.paste(im, ((strip_w - im.width) // 2, cursor_y))
        cursor_y += im.height
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=86)
    return buf.getvalue()


def chunk_text_lossless(text: str, max_chars: int = 6000) -> list[str]:
    """Split long text/Markdown on line boundaries into <= max_chars chunks without dropping characters."""
    s = (text or "").strip()
    if not s:
        return []
    if len(s) <= max_chars:
        return [s]

    chunks: list[str] = []
    current = ""
    for line in s.splitlines(keepends=True):
        if len(line) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(line), max_chars):
                chunks.append(line[i : i + max_chars])
            continue
        if current and len(current) + len(line) > max_chars:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks


# ---------------------------------------------------------------------------
# Deterministic Structured PPT Prompt Markdown Parser
# ---------------------------------------------------------------------------

_SLIDE_HEADER_RE = re.compile(
    r"^#{1,3}\s*(?:【\s*)?(?:P|Page\s*|Slide\s*|第)\s*(\d{1,3})\s*页?"
    r"(?:\s*[｜|·:\-：/]\s*(封面页|目录页|章节过渡页|正文页|结束页))?"
    r"\s*(?:】)?\s*(?:[｜|·:\-：]\s*)?(.*)$",
    re.IGNORECASE,
)

_NON_SLIDE_FENCE_RE = re.compile(
    r"^\s*(?:<!--\s*(?:NON_SLIDE_START|以下内容不上页|不上页附录开始)\s*-->|"
    r"#{1,3}\s*附[一二三四五六七八九十\d]+[：:｜|\s].*(?:不上页|备答|核实|不得上屏|讲稿))",
    re.IGNORECASE,
)

_DESIGN_HINT_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:排版建议|配图建议|视觉建议|设计建议|画面提示|版式建议)(?:\*\*)?\s*[：:]\s*(.+)$"
)

_SPEAKER_NOTE_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:讲稿备注|演讲备注|不上屏备注|讲稿|备注)(?:\s*[（(]不上[页屏][)）])?(?:\*\*)?\s*[：:].*$"
)

_RENDER_MODE_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:渲染模式|分层模式|出片模式|render_mode)(?:\*\*)?\s*[：:]\s*(vector_svg|hybrid_layered|raster_editable|auto)\s*$",
    re.IGNORECASE,
)

_TRANSPARENT_ASSET_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*)?(?:透明插画|透明插画层|插画部件|transparent_prompt)(?:\*\*)?\s*[：:]\s*(.+)$",
    re.IGNORECASE,
)


@dataclass
class ParsedSlideSpec:
    page_num: int
    page_role: Optional[str]
    title: str
    content: str
    custom_prompt: str = ""
    render_mode: Optional[str] = None
    transparent_asset_prompt: str = ""


@dataclass
class StructuredMarkdownDeck:
    meta: dict[str, str] = field(default_factory=dict)
    cleaned_body: str = ""
    slides: list[ParsedSlideSpec] = field(default_factory=list)


def parse_structured_ppt_markdown(raw_text: str) -> StructuredMarkdownDeck:
    """
    Deterministically parse a structured PPT Prompt Markdown manuscript:
      1. Extracts optional top YAML frontmatter (`title`, `preset_style`, `aspect_ratio`,
         `image_size`, `main_color`, `secondary_color`, `accent_color`, `custom_style_prompt`).
      2. Strips `<!-- 以下内容不上页 -->` / `# 附一：...（不上页）` appendices so off-screen notes
         never turn into unintended extra slides.
      3. When >= 2 explicit slide headings (`## 【P1｜封面页】 标题`, `## P2｜目录`, `## Slide 3: ...`)
         are present, parses every slide 1-to-1 losslessly without LLM drift, routing `排版建议：` /
         `配图建议：` into `custom_prompt` and stripping `讲稿备注：` + redundant `**主标题**：` prefixes.
    """
    s = (raw_text or "").replace("\r\n", "\n").strip()
    deck = StructuredMarkdownDeck()
    if not s:
        return deck

    # 1. Optional YAML frontmatter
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
                    deck.meta[k] = v

    # 2. Truncate off-screen appendices (`<!-- 以下内容不上页 -->` or `# 附一：...（不上页）`)
    kept_lines: list[str] = []
    for line in s.splitlines():
        if _NON_SLIDE_FENCE_RE.match(line):
            break
        kept_lines.append(line)
    cleaned = "\n".join(kept_lines).strip()
    deck.cleaned_body = cleaned
    if not cleaned:
        return deck

    # 3. Scan for explicit slide headings (`## 【P1｜封面页】 ...`)
    lines = cleaned.splitlines()
    header_hits: list[tuple[int, int, Optional[str], str]] = []
    for idx, line in enumerate(lines):
        m = _SLIDE_HEADER_RE.match(line.strip())
        if m:
            pnum = int(m.group(1))
            prole = m.group(2).strip() if m.group(2) else None
            ptitle = (m.group(3) or "").strip()
            header_hits.append((idx, pnum, prole, ptitle))

    if len(header_hits) < 2:
        return deck

    for h_i, (start_line, pnum, prole, ptitle) in enumerate(header_hits):
        end_line = header_hits[h_i + 1][0] if h_i + 1 < len(header_hits) else len(lines)
        block_lines = lines[start_line + 1 : end_line]

        content_lines: list[str] = []
        prompt_parts: list[str] = []
        explicit_mode: Optional[str] = None
        transparent_prompt = ""
        in_prompt_fence = False

        for raw_ln in block_lines:
            stripped = raw_ln.strip()
            if stripped == "---":
                continue
            if stripped.startswith("```prompt") or stripped.startswith("```layout"):
                in_prompt_fence = True
                continue
            if in_prompt_fence:
                if stripped.startswith("```"):
                    in_prompt_fence = False
                elif stripped:
                    prompt_parts.append(stripped)
                continue

            if _SPEAKER_NOTE_RE.match(raw_ln):
                continue

            m_mode = _RENDER_MODE_RE.match(raw_ln)
            if m_mode:
                explicit_mode = m_mode.group(1).strip().lower()
                continue

            m_trans = _TRANSPARENT_ASSET_RE.match(raw_ln)
            if m_trans:
                transparent_prompt = m_trans.group(1).strip()
                continue

            m_hint = _DESIGN_HINT_RE.match(raw_ln)
            if m_hint:
                prompt_parts.append(m_hint.group(1).strip())
                continue

            # Clean meta-field prefixes so "主标题：" / "副标题：" labels aren't printed literally as slide text
            m_main = re.match(r"^\s*(?:\*\*)?主标题(?:\*\*)?\s*[：:]\s*(.+)$", raw_ln)
            if m_main:
                main_val = m_main.group(1).strip()
                if not ptitle:
                    ptitle = main_val
                elif main_val != ptitle:
                    content_lines.append(main_val)
                continue

            m_sub = re.match(r"^\s*(?:\*\*)?副标题(?:\*\*)?\s*[：:]\s*(.+)$", raw_ln)
            if m_sub:
                content_lines.append(m_sub.group(1).strip())
                continue

            content_lines.append(raw_ln)

        body_str = "\n".join(content_lines).strip()
        prompt_str = "\n".join(prompt_parts).strip()
        final_title = ptitle or (prole or f"第 {pnum} 页")
        deck.slides.append(
            ParsedSlideSpec(
                page_num=pnum,
                page_role=prole,
                title=final_title,
                content=body_str,
                custom_prompt=prompt_str,
                render_mode=explicit_mode,
                transparent_asset_prompt=transparent_prompt,
            )
        )

    return deck
