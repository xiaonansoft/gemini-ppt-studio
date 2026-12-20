#!/usr/bin/env python3
"""
WorkBuddy Bridge Script for Local Gemini PPT Studio.

Supports two execution modes:
  1. `--only-import`: Instantly parses a structured PPT Prompt `.md` file into Gemini PPT Studio
     so it immediately appears in the Web Studio UI (`http://127.0.0.1:8765`).
  2. `--generate [--export editable_pptx|image_pptx|pdf]`: Generates 2K slides via Nano Banana 3
     (optionally subsetted via `--pages 1,2,4` for fast preview) and exports Editable PPTX!
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def _detect_default_studio_root() -> Path:
    env_root = os.environ.get("GEMINI_PPT_STUDIO_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser()
    # When invoked directly from `<repo>/workbuddy-skills/gemini-ppt-studio/scripts/build_ppt.py`
    repo_candidate = Path(__file__).resolve().parents[3]
    if (repo_candidate / "ppt_engine").is_dir():
        return repo_candidate
    return Path.home() / "gemini-ppt-studio"


DEFAULT_STUDIO_ROOT = _detect_default_studio_root()


def _reexec_in_studio_venv(studio_root: Path) -> None:
    venv_py = studio_root / ".venv" / "bin" / "python"
    if not venv_py.exists():
        sys.stderr.write(f"[错误] 未找到本地 Gemini PPT Studio 虚拟环境: {venv_py}\n")
        sys.exit(1)
    if Path(sys.executable).resolve() != venv_py.resolve():
        os.execv(str(venv_py), [str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]])


def main() -> None:
    parser = argparse.ArgumentParser(description="将 PPT 提示词 Markdown 导入本地 Gemini PPT Studio 并生成可编辑 PPTX")
    parser.add_argument("--md", required=True, help="PPT 提示词 Markdown (.md) 文件路径")
    parser.add_argument("--name", default=None, help="自定义项目名称（默认读取 YAML title 或封面标题）")
    parser.add_argument("--studio-root", default=str(DEFAULT_STUDIO_ROOT), help="Gemini PPT Studio 项目根目录")
    parser.add_argument("--bg-template", default=None, help="可选：固定企业母版底图路径 (PNG/JPG)")
    parser.add_argument("--style-ref", default=None, help="可选：风格参考图或参考 PDF 路径")
    parser.add_argument("--only-import", action="store_true", help="仅极速拆页并创建项目到 Web Studio，不立即调用生图")
    parser.add_argument("--apply-layers", action="store_true", help="将未显式指定模式的页面自动设为 AI 推荐的真·原生分层模式")
    parser.add_argument("--generate", action="store_true", help="调用 Nano Banana 3 / 混合分层引擎生成幻灯片")
    parser.add_argument("--pages", default=None, help="可选：仅生成/导出指定页码（从1开始，逗号分隔，如 1,2,4）")
    parser.add_argument(
        "--export",
        default=None,
        choices=["native_layered_pptx", "editable_pptx", "image_pptx", "pdf"],
        help="生成后自动导出格式（首选 native_layered_pptx 真·原生分层 PPTX）",
    )
    args = parser.parse_args()

    studio_root = Path(args.studio_root).expanduser().resolve()
    _reexec_in_studio_venv(studio_root)
    sys.path.insert(0, str(studio_root))

    from ppt_engine.config import load_settings
    from ppt_engine.storage import ProjectStore
    from ppt_engine.workflow import PPTWorkflowEngine

    md_path = Path(args.md).expanduser().resolve()
    if not md_path.exists():
        sys.stderr.write(f"[错误] 找不到 Markdown 文件: {md_path}\n")
        sys.exit(1)

    settings = load_settings(studio_root / "data")
    store = ProjectStore(settings.data_dir)
    engine = PPTWorkflowEngine(settings, store=store)

    md_text = md_path.read_text(encoding="utf-8")
    project = engine.create_from_text_or_word(text=md_text, project_name=args.name)
    if args.apply_layers:
        for pg in project.pages:
            if pg.type == "text" and pg.render_mode == "auto" and pg.layer_plan:
                pg.render_mode = pg.layer_plan.recommended_mode
        project = store.save_project(project)

    if args.bg_template:
        bg_p = Path(args.bg_template).expanduser().resolve()
        if not bg_p.exists():
            sys.stderr.write(f"[错误] 找不到母版底图: {bg_p}\n")
            sys.exit(1)
        saved_bg = store.save_unique_bytes(
            project.id, "assets", "global_bg", bg_p.suffix.lstrip(".") or "png", bg_p.read_bytes()
        )
        project.options.bg_image_path = str(saved_bg)
        store.save_project(project)

    if args.style_ref:
        ref_p = Path(args.style_ref).expanduser().resolve()
        if not ref_p.exists():
            sys.stderr.write(f"[错误] 找不到风格参考文件: {ref_p}\n")
            sys.exit(1)
        print(f"正在提取参考视觉基因: {ref_p.name} ...", flush=True)
        engine.analyze_style_reference(project.id, file_bytes=ref_p.read_bytes(), filename=ref_p.name)
        project = store.load_project(project.id) or project

    print(f"✅ 已导入项目: {project.name} (ID: {project.id}, 共 {len(project.pages)} 页)")
    for idx, pg in enumerate(project.pages, 1):
        rec = pg.layer_plan.recommended_mode if pg.layer_plan else "raster_editable"
        mode_tag = pg.render_mode if pg.render_mode != "auto" else f"auto→{rec}"
        hint_preview = f" | 排版建议: {pg.custom_prompt[:28]}..." if pg.custom_prompt else ""
        print(f"   P{idx:02d} [{pg.page_role} | {mode_tag}] {pg.title}{hint_preview}")

    if args.only_import or (not args.generate and not args.export):
        print("\n👉 打开本地 Web Studio 即可可视化查看与微调: http://127.0.0.1:8765")
        return

    selected_ids = None
    if args.pages:
        nums = [int(x.strip()) for x in args.pages.split(",") if x.strip().isdigit()]
        selected_ids = [project.pages[n - 1].id for n in nums if 1 <= n <= len(project.pages)]

    if args.generate:
        print("\n🎨 开始按分层策略生成高清幻灯片...", flush=True)
        project = engine.generate_slides(
            project.id,
            target_page_ids=selected_ids,
            regenerate_existing=True,
            progress_cb=lambda m, d, t: print(f"  [{d}/{t}] {m}", flush=True),
        )

    if args.export:
        print(f"\n📦 开始导出 ({args.export})...", flush=True)
        out_file = engine.export_project(
            project.id,
            mode=args.export,
            page_ids=selected_ids,
            progress_cb=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True),
        )
        print(f"\n🎉 导出完成: {out_file}")


if __name__ == "__main__":
    main()
