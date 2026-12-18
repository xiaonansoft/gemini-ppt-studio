#!/usr/bin/env python3
"""
render_slide_images.py — 串行参考图锁定 + 单页版本化重绘 PPT 效果图生成器

核心最佳实践融合：
1. [bytedance/deer-flow] 严格串行生成：先产出 P01 作为视觉锚点，P02..PN 自动挂载参考图锁定画风。
2. [tekion-slide-generator] 单页版本化重绘：指定 --only P05 时自动递增输出 P05_v2.png，支持随时回滚。
3. [品牌预设解耦] 自动读取 references/presets/.active_preset 注入统一风格前缀与 Logo 清浄区要求。

依赖：
    pip install google-genai pillow
环境变量：
    export GEMINI_API_KEY="your_api_key"
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
PRESETS_DIR = SKILL_ROOT / "references" / "presets"


def load_style_prefix(preset_name: Optional[str] = None) -> Tuple[str, str]:
    if not preset_name:
        active_file = PRESETS_DIR / ".active_preset"
        if active_file.is_file():
            preset_name = active_file.read_text(encoding="utf-8").strip()
        else:
            preset_name = "inspur-metallurgy"
    preset_path = PRESETS_DIR / f"{preset_name}.md"
    if not preset_path.is_file():
        raise FileNotFoundError(f"找不到预设文件: {preset_path}")

    content = preset_path.read_text(encoding="utf-8")
    m = re.search(r"<!--\s*STYLE_PREFIX_START\s*-->(.*?)<!--\s*STYLE_PREFIX_END\s*-->", content, re.S)
    if not m:
        raise ValueError(f"预设文件 {preset_path} 缺少 STYLE_PREFIX_START/END 标记")
    return preset_name, m.group(1).strip()


def parse_slide_md(md_path: Path) -> Tuple[str, str, str]:
    """返回 (slide_id 如 'P01', 上屏精简文案, 效果图生成指令)。"""
    m_id = re.match(r"^(P\d+)", md_path.name, re.IGNORECASE)
    slide_id = m_id.group(1).upper() if m_id else md_path.stem.upper()
    text = md_path.read_text(encoding="utf-8")

    m_copy = re.search(r"(?ms)^##\s*2\.[^\n]*\n(.*?)(?=^##\s|\Z)", text)
    onscreen_copy = m_copy.group(1).strip() if m_copy else ""

    m_prompt = re.search(r"(?ms)^##\s*\d+\.\s*效果图生成指令[^\n]*\n(.*?)(?=^##\s|\Z)", text)
    visual_spec = m_prompt.group(1).strip() if m_prompt else ""
    visual_spec = re.sub(r"(?m)^>\s*", "", visual_spec).strip()
    return slide_id, onscreen_copy, visual_spec


def get_latest_image(out_dir: Path, slide_id: str) -> Optional[Path]:
    """查找某页最新版本号的 PNG（例如 P05_v3.png > P05_v2.png > P05_v1.png）。"""
    candidates = []
    for p in out_dir.glob(f"{slide_id}_v*.png"):
        m = re.match(rf"^{re.escape(slide_id)}_v(\d+)\.png$", p.name, re.IGNORECASE)
        if m:
            candidates.append((int(m.group(1)), p))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[-1][1]


def next_version_path(out_dir: Path, slide_id: str) -> Path:
    latest = get_latest_image(out_dir, slide_id)
    if not latest:
        return out_dir / f"{slide_id}_v1.png"
    m = re.search(r"_v(\d+)\.png$", latest.name, re.IGNORECASE)
    next_ver = int(m.group(1)) + 1 if m else 2
    return out_dir / f"{slide_id}_v{next_ver}.png"


def build_final_prompt(
    slide_id: str,
    style_prefix: str,
    onscreen_copy: str,
    visual_spec: str,
    ref_images: List[Path],
) -> str:
    ref_clause = ""
    if ref_images:
        ref_names = ", ".join(p.name for p in ref_images)
        ref_clause = (
            f"\n\n【视觉一致性铁律】请严格延续所附参考幻灯片（{ref_names}）的字体风格、配色色温、"
            "页边距留白、卡片圆角与扁平图标语言；但必须按本页构图要求变化版式结构，不要复制参考页文字。"
        )
    return (
        f"【全局风格规范】\n{style_prefix}"
        f"{ref_clause}\n\n"
        f"【当前页面】{slide_id}（16:9 横版高清幻灯片）\n\n"
        f"【构图与视觉指令】\n{visual_spec}\n\n"
        f"【必须准确无误渲染的上屏中文文案（严禁错别字、漏字或篡改数字）】\n{onscreen_copy}"
    )


def generate_with_gemini(
    model_name: str,
    prompt: str,
    ref_images: List[Path],
    output_path: Path,
    aspect_ratio: str = "16:9",
) -> None:
    try:
        from google import genai
        from google.genai import types
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("请先安装依赖: pip install google-genai pillow") from exc

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("请先设置环境变量 GEMINI_API_KEY")

    client = genai.Client(api_key=api_key)
    contents = [prompt]
    for ref in ref_images:
        contents.append(Image.open(ref))

    response = client.models.generate_content(
        model=model_name,
        contents=contents,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
        ),
    )

    saved = False
    for part in response.candidates[0].content.parts:
        if getattr(part, "inline_data", None) is not None:
            output_path.write_bytes(part.inline_data.data)
            saved = True
            break
    if not saved:
        raise RuntimeError(f"模型未返回图像数据（{output_path.name}），请检查提示词或模型配额。")


def main():
    parser = argparse.ArgumentParser(description="PPT 串行参考图锁定生图器")
    parser.add_argument("--md-dir", required=True, help="包含 P01_*.md 的设计稿目录")
    parser.add_argument("--out-dir", required=True, help="效果图 PNG 输出目录")
    parser.add_argument("--preset", default=None, help="品牌预设名称（默认读 .active_preset）")
    parser.add_argument("--only", nargs="*", help="仅生成或重绘指定页，如 --only P01 或 --only P05 P09")
    parser.add_argument(
        "--lock-mode",
        choices=["none", "anchor", "prev", "anchor_and_prev"],
        default="anchor_and_prev",
        help="视觉锁定策略：anchor=锁P01/P02，prev=锁上一页，anchor_and_prev=双参考锁定（推荐）",
    )
    parser.add_argument(
        "--model",
        default="gemini-3-pro-image-preview",
        help="Gemini 图像生成模型名（可按需切换为 gemini-2.5-flash-image 等）",
    )
    parser.add_argument("--skip-existing", action="store_true", help="已有图片的页直接跳过（断点续传）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印并导出组装后的 Prompt，不调用 API")
    args = parser.parse_args()

    md_dir = Path(args.md_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    preset_name, style_prefix = load_style_prefix(args.preset)
    print(f"[Preset] 已加载预设: {preset_name}")

    slide_files = sorted(
        p for p in md_dir.glob("*.md") if re.match(r"^P\d+", p.name, re.IGNORECASE)
    )
    if not slide_files:
        print(f"[FATAL] 未找到 P*.md 文件: {md_dir}", file=sys.stderr)
        sys.exit(2)

    only_set = {s.upper() for s in args.only} if args.only else None

    prev_generated_path: Optional[Path] = None
    for md_path in slide_files:
        slide_id, onscreen_copy, visual_spec = parse_slide_md(md_path)
        existing = get_latest_image(out_dir, slide_id)

        if only_set and slide_id not in only_set:
            if existing:
                prev_generated_path = existing
            continue

        if args.skip_existing and existing and not only_set:
            print(f"[SKIP] {slide_id} 已有最新版本 {existing.name}")
            prev_generated_path = existing
            continue

        ref_images: List[Path] = []
        if args.lock_mode != "none" and slide_id != "P01":
            anchor_p02 = get_latest_image(out_dir, "P02")
            anchor_p01 = get_latest_image(out_dir, "P01")
            if args.lock_mode in ("anchor", "anchor_and_prev"):
                anchor = anchor_p02 if (anchor_p02 and slide_id != "P02") else anchor_p01
                if anchor:
                    ref_images.append(anchor)
            if args.lock_mode in ("prev", "anchor_and_prev"):
                if prev_generated_path and prev_generated_path not in ref_images:
                    ref_images.append(prev_generated_path)

        out_path = next_version_path(out_dir, slide_id)
        final_prompt = build_final_prompt(slide_id, style_prefix, onscreen_copy, visual_spec, ref_images)

        if args.dry_run:
            prompt_dump = out_dir / f"{slide_id}_prompt_preview.txt"
            prompt_dump.write_text(final_prompt, encoding="utf-8")
            print(f"[DRY-RUN] {slide_id} -> {out_path.name} | refs={[r.name for r in ref_images]} | saved {prompt_dump.name}")
        else:
            print(f"[GEN] 正在串行生成 {slide_id} -> {out_path.name} | 参考图: {[r.name for r in ref_images]}")
            generate_with_gemini(args.model, final_prompt, ref_images, out_path)
            print(f"[OK ] 已保存 {out_path}")
            prev_generated_path = out_path


if __name__ == "__main__":
    main()
