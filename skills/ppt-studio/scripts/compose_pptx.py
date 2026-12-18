#!/usr/bin/env python3
"""
compose_pptx.py — 将最新版本号效果图 + Markdown 演讲者备注一键封装为 16:9 PPTX

特性：
1. 自动按页码排序并挑选最新版本号（如 P05_v3.png 覆盖 P05_v1.png）。
2. 铺满标准宽屏 16:9 画幅（13.333 in × 7.5 in），零白边。
3. 自动从 --md-dir 匹配对应 PXX_*.md 的「## 5. 演讲者备注」章节写入 PPT 原生备注栏。
4. 可选叠加高清晰透明 PNG Logo（解决 AI 生图容易画歪企业 Logo 的痛点）。
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pptx import Presentation
from pptx.util import Inches


def collect_latest_slides(img_dir: Path) -> List[Tuple[str, Path]]:
    grouped: Dict[str, List[Tuple[int, Path]]] = {}
    for p in img_dir.glob("*.png"):
        m = re.match(r"^(P\d+)(?:_v(\d+))?\.png$", p.name, re.IGNORECASE)
        if not m:
            continue
        sid = m.group(1).upper()
        ver = int(m.group(2)) if m.group(2) else 0
        grouped.setdefault(sid, []).append((ver, p))

    results = []
    for sid in sorted(grouped.keys(), key=lambda x: int(x[1:])):
        grouped[sid].sort(key=lambda item: item[0])
        results.append((sid, grouped[sid][-1][1]))
    return results


def load_speaker_notes(md_dir: Optional[Path]) -> Dict[str, str]:
    notes_map: Dict[str, str] = {}
    if not md_dir or not md_dir.is_dir():
        return notes_map
    for p in md_dir.glob("*.md"):
        m_id = re.match(r"^(P\d+)", p.name, re.IGNORECASE)
        if not m_id:
            continue
        sid = m_id.group(1).upper()
        text = p.read_text(encoding="utf-8")
        m_note = re.search(r"(?ms)^##\s*\d+\.\s*演讲者备注[^\n]*\n(.*?)(?=^##\s|\Z)", text)
        if m_note:
            clean_note = re.sub(r"\*\*(.*?)\*\*", r"\1", m_note.group(1).strip())
            notes_map[sid] = clean_note
    return notes_map


def compose_deck(
    slides: List[Tuple[str, Path]],
    notes_map: Dict[str, str],
    out_pptx: Path,
    logo_path: Optional[Path] = None,
) -> None:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]

    notes_written = 0
    for sid, img_path in slides:
        slide = prs.slides.add_slide(blank_layout)
        slide.shapes.add_picture(
            str(img_path),
            Inches(0),
            Inches(0),
            width=prs.slide_width,
            height=prs.slide_height,
        )

        if logo_path and logo_path.is_file() and sid == "P01":
            slide.shapes.add_picture(str(logo_path), Inches(0.65), Inches(0.45), height=Inches(0.5))

        if sid in notes_map:
            notes_slide = slide.notes_slide
            notes_slide.notes_text_frame.text = notes_map[sid]
            notes_written += 1

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_pptx))
    print(f"[OK] 成功合成 {len(slides)} 页 16:9 PPTX（写入 {notes_written} 页讲稿备注）: {out_pptx}")


def main():
    parser = argparse.ArgumentParser(description="将效果图 PNG 与 MD 演讲备注合成为标准 16:9 PPTX")
    parser.add_argument("--img-dir", required=True, help="存放 P01_v1.png 等效果图的目录")
    parser.add_argument("--md-dir", default=None, help="可选：存放 P01_*.md 的目录，用于自动提取演讲者备注")
    parser.add_argument("--out", required=True, help="输出 .pptx 文件路径")
    parser.add_argument("--cover-logo", default=None, help="可选：原生透明 PNG Logo，精准叠加于封面左上清浄区")
    args = parser.parse_args()

    slides = collect_latest_slides(Path(args.img_dir))
    if not slides:
        print(f"[FATAL] 未在 {args.img_dir} 找到 P*.png 幻灯片图片", file=sys.stderr)
        sys.exit(2)

    notes_map = load_speaker_notes(Path(args.md_dir)) if args.md_dir else {}
    logo = Path(args.cover_logo) if args.cover_logo else None
    compose_deck(slides, notes_map, Path(args.out), logo_path=logo)


if __name__ == "__main__":
    main()
