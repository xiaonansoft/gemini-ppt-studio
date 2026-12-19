"""Document parsers: Word (.docx -> Markdown), PDF -> Slide PNG/JPEG & Reference Strips, and lossless text chunking."""

from __future__ import annotations

import io
import re
import uuid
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
    prefix: Optional[str] = None,
) -> list[Path]:
    """Render each page of a PDF presentation into crisp JPEG slide images."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if prefix:
        safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", prefix).strip("_") or "pdf_page"
    elif (out_dir / "pdf_page_001.jpg").exists():
        safe_prefix = f"pdf_{uuid.uuid4().hex[:8]}"
    else:
        safe_prefix = "pdf_page"
    doc = fitz.open(stream=source, filetype="pdf") if isinstance(source, bytes) else fitz.open(str(source))
    saved: list[Path] = []
    try:
        count = min(len(doc), max_pages)
        for idx in range(count):
            page = doc[idx]
            rect = page.rect
            zoom = min(2.0, max_width / max(1.0, rect.width))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            out_path = out_dir / f"{safe_prefix}_{idx + 1:03d}.jpg"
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
# Deterministic Structured PPT Prompt Markdown Parser (delegated to v2 compiler)
# ---------------------------------------------------------------------------


@dataclass
class ParsedSlideSpec:
    page_num: int
    page_role: Optional[str]
    title: str
    content: str
    custom_prompt: str = ""
    render_mode: Optional[str] = None
    transparent_asset_prompt: str = ""
    speaker_notes: str = ""


@dataclass
class StructuredMarkdownDeck:
    meta: dict[str, str] = field(default_factory=dict)
    cleaned_body: str = ""
    slides: list[ParsedSlideSpec] = field(default_factory=list)


def parse_structured_ppt_markdown(raw_text: str) -> StructuredMarkdownDeck:
    """Delegate to `markdown_compiler.parse_structured_ppt_markdown` so both paths stay in sync."""
    from .markdown_compiler import parse_structured_ppt_markdown as _compile_md

    compiled = _compile_md(raw_text)
    return StructuredMarkdownDeck(
        meta=dict(compiled.meta),
        cleaned_body=compiled.cleaned_body,
        slides=[
            ParsedSlideSpec(
                page_num=s.page_num,
                page_role=s.page_role,
                title=s.title,
                content=s.content,
                custom_prompt=s.custom_prompt,
                render_mode=(None if s.render_mode == "auto" else s.render_mode),
                transparent_asset_prompt=s.transparent_asset_prompt,
                speaker_notes=s.speaker_notes,
            )
            for s in compiled.slides
        ],
    )
