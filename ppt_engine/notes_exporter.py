"""Speaker Notes PPTX injector & pure-text Teleprompter exporter."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

from pptx import Presentation


def write_slide_notes(slide, notes_text: str) -> None:
    """Write speaker notes onto a single python-pptx Slide object safely."""
    clean = (notes_text or "").strip()
    if not clean:
        return
    notes_slide = slide.notes_slide
    tf = notes_slide.notes_text_frame
    tf.clear()
    lines = clean.splitlines()
    tf.text = lines[0]
    for extra in lines[1:]:
        p = tf.add_paragraph()
        p.text = extra


def inject_speaker_notes_to_pptx(
    pptx_path: Path,
    notes_per_slide: Sequence[str],
    output_path: Path | None = None,
) -> Path:
    """Post-process any generated `.pptx` file and populate native PowerPoint Notes."""
    prs = Presentation(str(pptx_path))
    for idx, slide in enumerate(prs.slides):
        if idx < len(notes_per_slide):
            write_slide_notes(slide, notes_per_slide[idx])
    target = output_path or pptx_path
    import os
    import tempfile

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        prs.save(str(tmp_path))
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def export_teleprompter_markdown(
    deck_title: str,
    pages: Iterable[object],
    words_per_minute: int = 210,
) -> str:
    """Generate a ready-to-read presenter cue sheet (Markdown) with pacing estimates."""
    page_list = list(pages)
    total_chars = 0
    sections: list[str] = []

    for idx, page in enumerate(page_list, start=1):
        title = getattr(page, "title", None) or f"第 {idx} 页"
        role = getattr(page, "page_role", None) or "内容页"
        notes = (getattr(page, "speaker_notes", None) or "").strip()
        if not notes:
            raw_content = (getattr(page, "content", None) or "").strip()
            notes = f"（未填写专属讲稿，可按页面要点展开）\n{raw_content[:180]}" if raw_content else "（过渡页/无备注）"
        char_len = len(notes.replace(" ", "").replace("\n", ""))
        total_chars += char_len
        sec = max(10, round((char_len / max(words_per_minute, 100)) * 60))
        sections.append(
            f"## P{idx:02d}｜{title} `[{role}]` · 约 {sec} 秒\n\n{notes}\n"
        )

    total_min = round(total_chars / max(words_per_minute, 100), 1)
    header = (
        f"# 演讲提词卡：{deck_title}\n\n"
        f"- **总页数**：{len(page_list)} 页\n"
        f"- **讲稿总字数**：约 {total_chars} 字\n"
        f"- **预计总时长**：约 {total_min} 分钟（按 {words_per_minute} 字/分钟测算）\n\n---\n\n"
    )
    return header + "\n---\n\n".join(sections)
