#!/usr/bin/env python3
"""
make_thumbnail_grid.py — 4列视觉 QA 缩略图全景拼接器（借鉴 Anthropic 官方 pptx Skill）

自动扫描每页最新版本号的 PNG（如 P05_v3.png），拼合成带页码标签与安全边框的
全景巡检图 `qa_grid.png`，用于肉眼或 VLM 一眼排查画风漂移、文字裁切与版式雷同。
"""

import argparse
import math
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageDraw, ImageFont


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


def build_grid(slides: List[Tuple[str, Path]], out_path: Path, cols: int = 4, thumb_w: int = 640) -> None:
    thumb_h = int(thumb_w * 9 / 16)
    pad = 24
    header_h = 34
    cell_w = thumb_w + pad
    cell_h = thumb_h + header_h + pad
    rows = math.ceil(len(slides) / cols)

    canvas_w = cols * cell_w + pad
    canvas_h = rows * cell_h + pad + 44
    canvas = Image.new("RGB", (canvas_w, canvas_h), (241, 245, 249))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    draw.text(
        (pad, 14),
        f"PPT Studio Visual QA Grid  |  Total Slides: {len(slides)}  |  Check: Consistency / Cutoff / Overlap / Margins",
        fill=(15, 23, 42),
        font=font,
    )

    for idx, (sid, img_path) in enumerate(slides):
        r = idx // cols
        c = idx % cols
        x = pad + c * cell_w
        y = 44 + pad + r * cell_h

        with Image.open(img_path) as im:
            orig_w, orig_h = im.size
            resized = im.convert("RGB").resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)

        draw.rectangle([x, y, x + thumb_w, y + header_h], fill=(11, 45, 92))
        label = f"{sid}  ({img_path.name}  |  {orig_w}x{orig_h})"
        draw.text((x + 10, y + 10), label, fill=(255, 255, 255), font=font)

        canvas.paste(resized, (x, y + header_h))
        draw.rectangle([x, y, x + thumb_w, y + header_h + thumb_h], outline=(148, 163, 184), width=2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    print(f"[OK] 已生成 {len(slides)} 页全景视觉 QA 网格图: {out_path} ({canvas_w}x{canvas_h})")


def main():
    parser = argparse.ArgumentParser(description="生成 4 列 PPT 视觉 QA 缩略图全景网格")
    parser.add_argument("--img-dir", required=True, help="存放 P01_v1.png 等效果图的目录")
    parser.add_argument("--out", default=None, help="输出网格图路径（默认 <img-dir>/qa_grid.png）")
    parser.add_argument("--cols", type=int, default=4, help="每行列数（默认 4）")
    parser.add_argument("--thumb-width", type=int, default=640, help="单张缩略图宽度像素（默认 640）")
    args = parser.parse_args()

    img_dir = Path(args.img_dir)
    slides = collect_latest_slides(img_dir)
    if not slides:
        print(f"[FATAL] 在 {img_dir} 未找到 P01_v1.png 格式的幻灯片图片", file=sys.stderr)
        sys.exit(2)

    out_path = Path(args.out) if args.out else img_dir / "qa_grid.png"
    build_grid(slides, out_path, cols=args.cols, thumb_w=args.thumb_width)


if __name__ == "__main__":
    main()
