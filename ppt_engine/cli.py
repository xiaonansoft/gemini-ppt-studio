"""Rich CLI (`gemini-ppt`) for headless automation, Agent calls, and launching the Web Studio."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from .config import load_settings, save_settings
from .schemas import ColorPalette, DeckOptions
from .workflow import PPTWorkflowEngine

app = typer.Typer(
    name="gemini-ppt",
    help="Gemini PPT Studio — Gemini 4 + Nano Banana 3 多模态 AI PPT 生成引擎与工作台",
    no_args_is_help=True,
)
console = Console()


def _build_engine(api_key: Optional[str] = None, data_dir: Optional[Path] = None) -> PPTWorkflowEngine:
    settings = load_settings(data_dir)
    if api_key:
        settings.gemini_api_key = api_key
    return PPTWorkflowEngine(settings)


@app.command("config")
def show_or_set_config(
    provider: Optional[str] = typer.Option(None, "--provider", help="服务商: gemini | volcengine"),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="保存 GEMINI_API_KEY 到本地配置"),
    ark_api_key: Optional[str] = typer.Option(None, "--ark-api-key", help="保存火山方舟 ARK_API_KEY 到本地配置"),
    base_url: Optional[str] = typer.Option(None, "--base-url", help="可选自定义 Gemini API Base URL"),
    text_model: Optional[str] = typer.Option(None, "--text-model", help="文本/大纲模型 (默认 gemini-4-hydrogen)"),
    vision_model: Optional[str] = typer.Option(None, "--vision-model", help="快速视觉定位模型 (默认 gemini-3.5-flash-lite)"),
    image_model: Optional[str] = typer.Option(None, "--image-model", help="生图/硬蒙版修图模型 (默认 gemini-nano-banana-3)"),
) -> None:
    """查看或更新本地 Gemini / 火山方舟 API 与模型配置。"""
    settings = load_settings()
    changed = False
    if provider is not None:
        if provider not in ("gemini", "volcengine"):
            console.print(f"[red]不支持的 provider: {provider}（可选: gemini | volcengine）[/red]")
            raise typer.Exit(code=2)
        settings.provider = provider  # type: ignore[assignment]
        changed = True
    if api_key is not None:
        settings.gemini_api_key = api_key.strip()
        changed = True
    if ark_api_key is not None:
        settings.ark_api_key = ark_api_key.strip()
        changed = True
    if base_url is not None:
        settings.gemini_base_url = base_url.strip()
        changed = True
    if text_model:
        settings.text_model = text_model.strip()
        changed = True
    if vision_model:
        settings.vision_model = vision_model.strip()
        changed = True
    if image_model:
        settings.image_model = image_model.strip()
        changed = True
    if changed:
        save_settings(settings)
        console.print("[green]配置已保存！[/green]")
    console.print_json(data=settings.masked_dict())


@app.command("projects")
def list_projects() -> None:
    """列出本地所有 PPT 项目。"""
    engine = _build_engine()
    projects = engine.store.list_projects()
    if not projects:
        console.print("[dim]暂无项目。使用 `gemini-ppt pipeline` 或 `gemini-ppt serve` 开始创作。[/dim]")
        return
    tbl = Table(title="Gemini PPT Studio 项目列表")
    tbl.add_column("Project ID", style="cyan")
    tbl.add_column("名称", style="bold")
    tbl.add_column("总页数", justify="right")
    tbl.add_column("已生图", justify="right", style="green")
    tbl.add_column("风格", style="magenta")
    for p in projects:
        done = sum(1 for s in p.pages if s.generated_image_path)
        tbl.add_row(p.id, p.name, str(len(p.pages)), str(done), p.options.preset_style)
    console.print(tbl)


@app.command("outline")
def cmd_outline(
    theme: str = typer.Argument(..., help="演示主题"),
    pages: int = typer.Option(10, "--pages", "-n", help="生成页数"),
    requirements: str = typer.Option("", "--req", "-r", help="内容要求或大纲约束"),
    style: str = typer.Option("简洁商务", "--style", "-s", help="预设风格"),
    search: bool = typer.Option(True, "--search/--no-search", help="启用 Google Search 联网检索"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """步骤 1：根据主题生成结构化大纲和页面提示词。"""
    engine = _build_engine(api_key)
    opts = DeckOptions(preset_style=style, use_google_search=search)
    with console.status("[cyan]Gemini 正在构思大纲与页面视觉建议…[/cyan]"):
        proj = engine.create_from_outline(theme, page_count=pages, requirements=requirements, options=opts)
    console.print(f"[green]已创建项目:[/green] {proj.id} ({proj.name})，共 {len(proj.pages)} 页")
    for idx, s in enumerate(proj.pages, 1):
        console.print(f"  {idx:02d}. [{s.page_role}] [bold]{s.title}[/bold]")


@app.command("split")
def cmd_split(
    input_file: Path = typer.Argument(..., exists=True, help="Markdown / 文本 / Word(.docx) 文件路径"),
    style: str = typer.Option("简洁商务", "--style", "-s"),
    apply_layers: bool = typer.Option(False, "--apply-layers", help="自动将每页切换为 AI 推荐的原生分层渲染模式"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """导入长文本 / Markdown / Word(.docx) 并无损拆分为成套 PPT 页面卡片（含 AI 主动分层规划）。"""
    engine = _build_engine(api_key)
    opts = DeckOptions(preset_style=style)
    raw = input_file.read_bytes()
    is_docx = input_file.suffix.lower() == ".docx"
    text_payload: Optional[str] = None
    if not is_docx:
        try:
            text_payload = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text_payload = raw.decode("gb18030")
            except UnicodeDecodeError as exc:
                console.print(f"[red]无法解码文本文件编码（请转为 UTF-8）: {exc}[/red]")
                raise typer.Exit(code=2) from exc
    with console.status("[cyan]Gemini 正在无损拆分文稿并规划每页分层策略…[/cyan]"):
        proj = engine.create_from_text_or_word(
            docx_bytes=raw if is_docx else None,
            text=text_payload,
            project_name=input_file.stem,
            options=opts,
        )
        if apply_layers:
            proj = engine.apply_recommended_layer_modes(proj.id)
    console.print(f"[green]已创建项目:[/green] {proj.id} ({proj.name})，拆分为 {len(proj.pages)} 页")
    for idx, s in enumerate(proj.pages, 1):
        rec = s.layer_plan.recommended_mode if s.layer_plan else "raster_editable"
        console.print(f"  {idx:02d}. [{s.page_role} | 推荐:{rec}] [bold]{s.title}[/bold]")


@app.command("import-pdf")
def cmd_import_pdf(
    pdf_file: Path = typer.Argument(..., exists=True, help="原稿 PDF 文件路径"),
    style: str = typer.Option("简洁商务", "--style", "-s"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """导入 PDF 原稿，准备双通保图无损美化。"""
    engine = _build_engine(api_key)
    opts = DeckOptions(preset_style=style)
    proj = engine.create_from_pdf_or_images(
        pdf_bytes=pdf_file.read_bytes(),
        project_name=pdf_file.stem,
        options=opts,
    )
    console.print(f"[green]已导入 PDF 原稿项目:[/green] {proj.id}，共 {len(proj.pages)} 页")


@app.command("clone-style")
def cmd_clone_style(
    project_id: str = typer.Argument(..., help="目标项目 ID"),
    reference_file: Path = typer.Argument(..., exists=True, help="参考风格图片或参考 PDF 路径"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """解析参考图片/PDF，提取视觉基因、色板与分角色页面切片并绑定到项目。"""
    engine = _build_engine(api_key)
    with console.status("[cyan]Gemini 正在提取参考图视觉基因、色板与页型切片…[/cyan]"):
        gene = engine.analyze_style_reference(
            project_id,
            file_bytes=reference_file.read_bytes(),
            filename=reference_file.name,
        )
    console.print(f"[green]风格克隆已启用:[/green] 背景={gene.background_tone}, 识别区域={len(gene.regions)}, 色板={gene.palette}")


@app.command("generate")
def cmd_generate(
    project_id: str = typer.Argument(..., help="项目 ID"),
    regenerate: bool = typer.Option(False, "--regenerate", help="强制重新生成已有图片的页面"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """步骤 2：批量渲染成套 2K 幻灯片（支持统一视觉基因、章节母版复用与原稿双通保图）。"""
    engine = _build_engine(api_key)

    def _on_progress(msg: str, done: int, total: int) -> None:
        console.print(f"  [{done}/{total}] {msg}")

    proj = engine.generate_slides(project_id, regenerate_existing=regenerate, progress_cb=_on_progress)
    ok = sum(1 for p in proj.pages if p.status == "done")
    err = sum(1 for p in proj.pages if p.status == "error")
    console.print(f"[green]生图完成:[/green] 成功 {ok} 页，失败 {err} 页。")


@app.command("export")
def cmd_export(
    project_id: str = typer.Argument(..., help="项目 ID"),
    mode: str = typer.Option(
        "editable_pptx",
        "--mode",
        "-m",
        help="native_layered_pptx | editable_pptx | reconstruct_pptx | image_pptx | pdf",
    ),
    local_erase_only: bool = typer.Option(False, "--local-erase", help="仅使用本地梯度擦字（跳过 AI 擦字调用）"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """步骤 3：导出真·原生分层 PPTX / 擦字可编辑 PPTX / 图片版 PPTX / PDF。"""
    engine = _build_engine(api_key)

    def _cb(done: int, total: int, msg: str) -> None:
        console.print(f"  [{done}/{total}] {msg}")

    out_path = engine.export_project(
        project_id,
        mode=mode,  # type: ignore[arg-type]
        use_ai_inpaint=not local_erase_only,
        progress_cb=_cb,
    )
    console.print(f"[bold green]导出成功:[/bold green] {out_path}")


@app.command("pipeline")
def cmd_pipeline(
    theme: str = typer.Argument(..., help="演示主题"),
    pages: int = typer.Option(6, "--pages", "-n", help="页数"),
    style: str = typer.Option("简洁商务", "--style", "-s", help="风格预设"),
    requirements: str = typer.Option("", "--req", "-r", help="内容要求"),
    reference: Optional[Path] = typer.Option(None, "--ref", help="可选参考风格图/PDF"),
    export_mode: str = typer.Option(
        "editable_pptx",
        "--mode",
        "-m",
        help="native_layered_pptx | editable_pptx | reconstruct_pptx | image_pptx | pdf",
    ),
    apply_layers: bool = typer.Option(False, "--apply-layers", help="自动启用 AI 推荐的原生分层渲染模式"),
    main_color: Optional[str] = typer.Option(None, "--main-color", help="指定主色 #RRGGBB"),
    bg_color: Optional[str] = typer.Option(None, "--bg-color", help="指定背景色 #RRGGBB"),
    accent_color: Optional[str] = typer.Option(None, "--accent-color", help="指定强调色 #RRGGBB"),
    api_key: Optional[str] = typer.Option(None, "--api-key"),
) -> None:
    """端到端一键流水线：大纲构思 -> (可选风格克隆) -> 批量生图 -> 导出可编辑 PPTX。"""
    engine = _build_engine(api_key)
    opts = DeckOptions(preset_style=style)
    color_flags = (main_color, bg_color, accent_color)
    if any(color_flags):
        if not all(color_flags):
            console.print("[red]请同时指定 --main-color、--bg-color 和 --accent-color。[/red]")
            raise typer.Exit(code=2)
        opts.use_smart_color = False
        opts.color_palette = ColorPalette(main=main_color, secondary=bg_color, accent=accent_color)  # type: ignore[arg-type]

    if reference is not None and not reference.exists():
        console.print(f"[red]参考文件不存在: {reference}[/red]")
        raise typer.Exit(code=2)

    console.print(f"[bold cyan]1/3 构思 {pages} 页大纲与排版建议…[/bold cyan]")
    proj = engine.create_from_outline(theme, page_count=pages, requirements=requirements, options=opts)
    if apply_layers:
        proj = engine.apply_recommended_layer_modes(proj.id)
    console.print(f"    项目 ID: [cyan]{proj.id}[/cyan] ({proj.name})")

    if reference:
        console.print(f"[bold cyan]    解析参考风格: {reference.name}…[/bold cyan]")
        engine.analyze_style_reference(proj.id, file_bytes=reference.read_bytes(), filename=reference.name)

    console.print("[bold cyan]2/3 Nano Banana 3 渲染成套 2K 幻灯片…[/bold cyan]")
    engine.generate_slides(proj.id, progress_cb=lambda msg, d, t: console.print(f"    [{d}/{t}] {msg}"))

    console.print(f"[bold cyan]3/3 导出 {export_mode}…[/bold cyan]")
    out_path = engine.export_project(
        proj.id,
        mode=export_mode,  # type: ignore[arg-type]
        progress_cb=lambda d, t, msg: console.print(f"    [{d}/{t}] {msg}"),
    )
    console.print(f"\n[bold green]全部完成！输出文件：[/bold green]{out_path}")


@app.command("serve")
def cmd_serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port", "-p"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """启动本地 FastAPI 后端与 Web Studio 工作台。"""
    console.print(f"[bold green]启动 Gemini PPT Studio：[/bold green]http://{host}:{port}")
    uvicorn.run("server:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
