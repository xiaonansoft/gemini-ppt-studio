"""FastAPI backend server for Gemini PPT Studio (REST API + Background Jobs + Web UI)."""

from __future__ import annotations

import base64
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ppt_engine.config import BASE_DIR, EngineSettings, load_settings, save_settings
from ppt_engine.gemini_client import GeminiClientError, GeminiService
from ppt_engine.image_ops import extract_palette_local
from ppt_engine.prompts import CURATED_PALETTES, PRESET_STYLES, build_global_blueprint, infer_slide_layer_plan
from ppt_engine.schemas import ColorPalette, DeckOptions, OCRTextItem, PageRole, Project, RenderMode, SlideCard
from ppt_engine.storage import ProjectStore
from ppt_engine.workflow import PPTWorkflowEngine, create_ai_service


# ---------------------------------------------------------------------------
# Top-level Request / Response Models (required for Pydantic/FastAPI evaluation)
# ---------------------------------------------------------------------------


class JobState(BaseModel):
    id: str
    kind: str
    project_id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    done: int = 0
    total: int = 1
    message: str = "任务已提交…"
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    updated_at: float = Field(default_factory=time.time)


class SettingsUpdateReq(BaseModel):
    provider: Optional[Literal["gemini", "volcengine"]] = None
    gemini_api_key: Optional[str] = None
    gemini_base_url: Optional[str] = None
    text_model: Optional[str] = None
    vision_model: Optional[str] = None
    image_model: Optional[str] = None
    ark_api_key: Optional[str] = None
    ark_base_url: Optional[str] = None
    ark_text_model: Optional[str] = None
    ark_vision_model: Optional[str] = None
    ark_image_model: Optional[str] = None
    stagger_seconds: Optional[float] = None
    max_concurrency: Optional[int] = None


class CreateBlankReq(BaseModel):
    name: str = "未命名演示文稿"
    options: Optional[DeckOptions] = None


class ProjectPatchReq(BaseModel):
    name: Optional[str] = None
    global_blueprint: Optional[str] = None
    options: Optional[DeckOptions] = None


class OutlineReq(BaseModel):
    theme: str
    page_count: int = 10
    requirements: str = ""
    options: Optional[DeckOptions] = None


class TextSplitReq(BaseModel):
    text: str
    project_name: Optional[str] = None
    options: Optional[DeckOptions] = None


class AddPageReq(BaseModel):
    type: Literal["text", "image"] = "text"
    page_role: PageRole = "正文页"
    render_mode: RenderMode = "auto"
    title: str = "新建页面"
    content: str = ""
    custom_prompt: str = ""
    insert_index: Optional[int] = None


class PatchPageReq(BaseModel):
    page_role: Optional[PageRole] = None
    render_mode: Optional[RenderMode] = None
    title: Optional[str] = None
    content: Optional[str] = None
    custom_prompt: Optional[str] = None
    transparent_asset_prompt: Optional[str] = None
    clear_generated: bool = False


class HybridStudioReq(BaseModel):
    transparent_prompt: str = ""


class ReorderReq(BaseModel):
    page_ids: list[str]


class GenerateReq(BaseModel):
    page_ids: Optional[list[str]] = None
    regenerate_existing: bool = False


class MaskRefineReq(BaseModel):
    instruction: str
    mask_base64: Optional[str] = None
    replacement_images_base64: list[str] = Field(default_factory=list)


class RecolorReq(BaseModel):
    palette: ColorPalette


class ReplaceTextReq(BaseModel):
    items: list[OCRTextItem]


class ExportReq(BaseModel):
    mode: Literal["editable_pptx", "native_layered_pptx", "reconstruct_pptx", "image_pptx", "pdf"] = "native_layered_pptx"
    page_ids: Optional[list[str]] = None
    use_ai_inpaint: bool = False


class ReconstructStudioReq(BaseModel):
    extra_hint: str = ""


def _serialize_project(project: Project, store: ProjectStore) -> dict[str, Any]:
    data = project.model_dump()
    if data.get("options") and data["options"].get("bg_image_path"):
        data["options"]["bg_image_url"] = store.to_media_url(data["options"]["bg_image_path"])
    if data.get("style_gene") and data["style_gene"].get("reference_image_path"):
        data["style_gene"]["reference_image_url"] = store.to_media_url(
            data["style_gene"]["reference_image_path"]
        )
    for page in data.get("pages", []):
        if page.get("type") == "text" and not page.get("layer_plan"):
            page["layer_plan"] = infer_slide_layer_plan(
                title=page.get("title") or "",
                content=page.get("content") or "",
                custom_prompt=page.get("custom_prompt") or "",
                page_role=page.get("page_role"),
            ).model_dump()
        page["source_image_url"] = store.to_media_url(page.get("source_image_path"))
        page["generated_image_url"] = store.to_media_url(page.get("generated_image_path"))
        page["erased_image_url"] = store.to_media_url(page.get("erased_image_path"))
        page["svg_url"] = store.to_media_url(page.get("svg_path"))
        page["bg_image_url"] = store.to_media_url(page.get("bg_image_path"))
        page["asset_urls"] = [u for u in (store.to_media_url(p) for p in page.get("asset_paths", [])) if u]
        if page.get("reconstruct_spec"):
            page["has_reconstruct"] = True
        if page.get("hybrid_spec") and isinstance(page["hybrid_spec"], dict):
            for illus in page["hybrid_spec"].get("illustrations", []):
                if isinstance(illus, dict) and illus.get("rgba_path"):
                    illus["rgba_url"] = store.to_media_url(illus["rgba_path"])
        for asset in page.get("extracted_assets", []):
            asset["cropped_url"] = store.to_media_url(asset.get("cropped_path"))
    return data


def create_app(
    settings_override: Optional[EngineSettings] = None,
    gemini_override: Optional[GeminiService] = None,
) -> FastAPI:
    app = FastAPI(title="Gemini PPT Studio API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    state_lock = threading.Lock()
    current_settings = settings_override or load_settings()
    store = ProjectStore(current_settings.data_dir)
    jobs: dict[str, JobState] = {}

    def get_engine() -> PPTWorkflowEngine:
        with state_lock:
            s = current_settings
        ai_client = gemini_override if gemini_override is not None else create_ai_service(s)
        return PPTWorkflowEngine(s, store=store, gemini=ai_client)

    def _spawn_job(kind: str, project_id: str, total: int, worker) -> JobState:
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        job = JobState(id=job_id, kind=kind, project_id=project_id, status="running", total=max(1, total))
        with state_lock:
            jobs[job_id] = job

        def _update(msg: str, done: int, tot: int) -> None:
            with state_lock:
                if job.status == "failed" and job.message == "已取消":
                    raise RuntimeError("任务已被用户手动取消")
                job.message = msg
                job.done = done
                job.total = max(1, tot)
                job.updated_at = time.time()

        def _runner() -> None:
            try:
                res = worker(_update)
                with state_lock:
                    job.status = "completed"
                    job.done = job.total
                    job.message = "已完成"
                    job.result = res
                    job.updated_at = time.time()
            except Exception as exc:
                with state_lock:
                    job.status = "failed"
                    job.error = str(exc)
                    job.message = f"失败：{exc}"
                    job.updated_at = time.time()

        threading.Thread(target=_runner, daemon=True).start()
        return job

    # -----------------------------------------------------------------------
    # Health, Meta & Settings
    # -----------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        active_key = (
            current_settings.ark_api_key
            if current_settings.provider == "volcengine"
            else current_settings.gemini_api_key
        )
        return {
            "ok": True,
            "version": "0.1.0",
            "provider": current_settings.provider,
            "has_api_key": bool(active_key),
        }

    @app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        return {
            "preset_styles": [{"name": k, "description": v} for k, v in PRESET_STYLES.items()],
            "curated_palettes": CURATED_PALETTES,
            "page_roles": ["封面页", "目录页", "章节过渡页", "正文页", "结束页"],
            "model_options": {
                "text": ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
                "vision": ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen", "gemini-4-neon", "gemini-3.1-flash-lite"],
                "image": ["gemini-nano-banana-3", "gemini-nano-banana-2.1", "gemini-3.1-flash-lite-image", "gemini-3-pro-image"],
            },
            "ark_model_options": {
                "text": [
                    "deepseek-v4-1-flash-261017",
                    "deepseek-v4-1-flash-economy-261017",
                    "doubao-seed-evolving",
                    "doubao-seed-2-1-pro-260915",
                ],
                "vision": [
                    "doubao-seed-2-1-pro-260915",
                    "doubao-seed-2-1-lite-260915",
                    "doubao-seed-evolving",
                    "deepseek-v4-1-flash-261017",
                ],
                "image": [
                    "doubao-seedream-5-5-261028",
                    "doubao-seedream-5-0-flash-260915",
                    "doubao-seedream-5-0-pro-260628",
                    "doubao-seedream-4-0-250828",
                ],
            },
            "settings": current_settings.masked_dict(),
        }

    @app.get("/api/settings")
    def read_settings() -> dict[str, Any]:
        return current_settings.masked_dict()

    @app.post("/api/settings")
    def update_settings(req: SettingsUpdateReq) -> dict[str, Any]:
        with state_lock:
            if req.provider in ("gemini", "volcengine"):
                current_settings.provider = req.provider
            if req.gemini_api_key is not None and req.gemini_api_key.strip():
                current_settings.gemini_api_key = req.gemini_api_key.strip()
            if req.gemini_base_url is not None:
                current_settings.gemini_base_url = req.gemini_base_url.strip()
            if req.text_model:
                current_settings.text_model = req.text_model.strip()
            if req.vision_model:
                current_settings.vision_model = req.vision_model.strip()
            if req.image_model:
                current_settings.image_model = req.image_model.strip()
            if req.ark_api_key is not None and req.ark_api_key.strip():
                current_settings.ark_api_key = req.ark_api_key.strip()
            if req.ark_base_url is not None and req.ark_base_url.strip():
                current_settings.ark_base_url = req.ark_base_url.strip()
            if req.ark_text_model:
                current_settings.ark_text_model = req.ark_text_model.strip()
            if req.ark_vision_model:
                current_settings.ark_vision_model = req.ark_vision_model.strip()
            if req.ark_image_model:
                current_settings.ark_image_model = req.ark_image_model.strip()
            if req.stagger_seconds is not None:
                current_settings.stagger_seconds = max(0.0, min(15.0, float(req.stagger_seconds)))
            if req.max_concurrency is not None:
                current_settings.max_concurrency = max(1, min(8, int(req.max_concurrency)))
            save_settings(current_settings)
            return current_settings.masked_dict()

    @app.post("/api/palette/extract")
    async def extract_palette_api(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        pal = extract_palette_local(raw)
        return {"palette": pal.model_dump()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        with state_lock:
            job = jobs.get(job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            return job.model_dump()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        with state_lock:
            job = jobs.get(job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            if job.status in ("running", "queued"):
                job.status = "failed"
                job.error = "已手动取消任务（已完成页面的进度已自动保存）"
                job.message = "已取消"
                job.updated_at = time.time()
            return job.model_dump()

    @app.get("/api/projects/{project_id}/active-job")
    def get_active_project_job(project_id: str) -> dict[str, Any]:
        with state_lock:
            active = [
                j
                for j in jobs.values()
                if j.project_id == project_id and j.status in ("running", "queued")
            ]
            if not active:
                return {"job": None}
            latest = max(active, key=lambda j: j.updated_at)
            return {"job": latest.model_dump()}

    # -----------------------------------------------------------------------
    # Projects CRUD & 5 Creation Modes
    # -----------------------------------------------------------------------

    def _heal_stale_generating(project: Project) -> Project:
        with state_lock:
            has_running_gen = any(
                j.project_id == project.id and j.kind == "generate" and j.status in ("running", "queued")
                for j in jobs.values()
            )
        if has_running_gen:
            return project
        dirty = False
        for p in project.pages:
            if p.status == "generating":
                p.status = "done" if p.generated_image_path else "idle"
                dirty = True
        if dirty:
            store.save_project(project)
        return project

    @app.get("/api/projects")
    def list_projects() -> list[dict[str, Any]]:
        return [_serialize_project(_heal_stale_generating(p), store) for p in store.list_projects()]

    @app.post("/api/projects")
    def create_blank_project(req: CreateBlankReq) -> dict[str, Any]:
        opts = req.options or DeckOptions()
        proj = Project(
            name=req.name.strip() or "未命名演示文稿",
            global_blueprint=build_global_blueprint(req.name, opts),
            options=opts,
            pages=[
                SlideCard(type="text", page_role="封面页", title=req.name.strip() or "演示标题", content="汇报人｜2026年"),
                SlideCard(type="text", page_role="正文页", title="核心内容", content="在此输入本页核心观点、数据或案例要点…"),
            ],
        )
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(_heal_stale_generating(proj), store)

    @app.patch("/api/projects/{project_id}")
    def patch_project(project_id: str, req: ProjectPatchReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        if req.name is not None:
            proj.name = req.name.strip() or proj.name
        if req.options is not None:
            proj.options = req.options
            if req.global_blueprint is None:
                first_title = proj.pages[0].title if proj.pages else proj.name
                proj.global_blueprint = build_global_blueprint(first_title, proj.options, proj.style_gene)
        if req.global_blueprint is not None:
            proj.global_blueprint = req.global_blueprint
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> dict[str, bool]:
        ok = store.delete_project(project_id)
        if not ok:
            raise HTTPException(status_code=404, detail="项目不存在")
        return {"deleted": True}

    @app.post("/api/projects/from-outline")
    def create_from_outline(req: OutlineReq) -> dict[str, Any]:
        if not req.theme.strip():
            raise HTTPException(status_code=400, detail="请输入演示主题")
        try:
            proj = get_engine().create_from_outline(
                req.theme.strip(),
                page_count=req.page_count,
                requirements=req.requirements,
                options=req.options,
            )
            return _serialize_project(proj, store)
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/from-text")
    def create_from_text(req: TextSplitReq) -> dict[str, Any]:
        if not req.text.strip():
            raise HTTPException(status_code=400, detail="请粘贴文本或 Markdown 内容")
        try:
            proj = get_engine().create_from_text_or_word(
                text=req.text,
                project_name=req.project_name,
                options=req.options,
            )
            return _serialize_project(proj, store)
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/from-word")
    async def create_from_word(
        file: UploadFile = File(...),
        preset_style: str = Form("简洁商务"),
    ) -> dict[str, Any]:
        raw = await file.read()
        try:
            proj = get_engine().create_from_text_or_word(
                docx_bytes=raw,
                project_name=Path(file.filename or "Word文稿").stem,
                options=DeckOptions(preset_style=preset_style),
            )
            return _serialize_project(proj, store)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/from-pdf")
    async def create_from_pdf_or_images(
        files: list[UploadFile] = File(...),
        project_name: str = Form("PPT原稿美化项目"),
        preset_style: str = Form("简洁商务"),
    ) -> dict[str, Any]:
        pdf_bytes: Optional[bytes] = None
        img_files: list[tuple[str, bytes]] = []
        inferred_name = project_name
        for f in files:
            raw = await f.read()
            fname = f.filename or "upload.png"
            if fname.lower().endswith(".pdf") or raw.startswith(b"%PDF"):
                pdf_bytes = raw
                inferred_name = Path(fname).stem or project_name
            else:
                img_files.append((fname, raw))
        try:
            proj = get_engine().create_from_pdf_or_images(
                pdf_bytes=pdf_bytes,
                image_files=img_files,
                project_name=inferred_name,
                options=DeckOptions(preset_style=preset_style),
            )
            return _serialize_project(proj, store)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # -----------------------------------------------------------------------
    # Style Reference Cloning & Global Background Canvas
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/style-reference")
    async def upload_style_reference(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            get_engine().analyze_style_reference(
                project_id,
                file_bytes=raw,
                filename=file.filename or "reference.png",
                source_type="clone",
            )
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.delete("/api/projects/{project_id}/style-reference")
    def clear_style_reference(project_id: str) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        proj.style_gene = None
        first_title = proj.pages[0].title if proj.pages else proj.name
        proj.global_blueprint = build_global_blueprint(first_title, proj.options, None)
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.post("/api/projects/{project_id}/bg-template")
    async def upload_global_bg(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        raw = await file.read()
        ext = Path(file.filename or "bg.png").suffix.lstrip(".") or "png"
        saved = store.save_unique_bytes(project_id, "assets", "global_bg", ext, raw)
        proj.options.bg_image_path = str(saved)
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.delete("/api/projects/{project_id}/bg-template")
    def clear_global_bg(project_id: str) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        proj.options.bg_image_path = None
        store.save_project(proj)
        return _serialize_project(proj, store)

    # -----------------------------------------------------------------------
    # Page CRUD, Assets & Reorder
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/pages")
    def add_page(project_id: str, req: AddPageReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        card = SlideCard(
            type=req.type,
            page_role=req.page_role,
            render_mode=req.render_mode,
            layer_plan=infer_slide_layer_plan(
                title=req.title,
                content=req.content,
                custom_prompt=req.custom_prompt,
                page_role=req.page_role,
            )
            if req.type == "text"
            else None,
            title=req.title,
            content=req.content,
            custom_prompt=req.custom_prompt,
        )
        if req.insert_index is not None and 0 <= req.insert_index <= len(proj.pages):
            proj.pages.insert(req.insert_index, card)
        else:
            proj.pages.append(card)
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.patch("/api/projects/{project_id}/pages/{page_id}")
    def patch_page(project_id: str, page_id: str, req: PatchPageReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        slide = next((p for p in proj.pages if p.id == page_id), None)
        if slide is None:
            raise HTTPException(status_code=404, detail="页面不存在")
        text_changed = False
        if req.page_role is not None:
            slide.page_role = req.page_role
            text_changed = True
        if req.render_mode is not None:
            slide.render_mode = req.render_mode
        if req.title is not None:
            slide.title = req.title
            text_changed = True
        if req.content is not None:
            slide.content = req.content
            text_changed = True
        if req.custom_prompt is not None:
            slide.custom_prompt = req.custom_prompt
            text_changed = True
        if slide.type == "text" and (slide.layer_plan is None or text_changed):
            prev_tp = slide.layer_plan.transparent_asset_prompt if slide.layer_plan else ""
            slide.layer_plan = infer_slide_layer_plan(
                title=slide.title,
                content=slide.content,
                custom_prompt=slide.custom_prompt,
                page_role=slide.page_role,
                explicit_transparent_prompt=prev_tp,
            )
        if req.transparent_asset_prompt is not None and slide.type == "text":
            if slide.layer_plan is None:
                slide.layer_plan = infer_slide_layer_plan(
                    title=slide.title, content=slide.content, custom_prompt=slide.custom_prompt, page_role=slide.page_role
                )
            slide.layer_plan.transparent_asset_prompt = req.transparent_asset_prompt
        if req.clear_generated:
            slide.generated_image_path = None
            slide.erased_image_path = None
            slide.svg_path = None
            slide.hybrid_spec = None
            slide.ocr_items = []
            slide.status = "idle"
            slide.error = None
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.delete("/api/projects/{project_id}/pages/{page_id}")
    def delete_page(project_id: str, page_id: str) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        proj.pages = [p for p in proj.pages if p.id != page_id]
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.post("/api/projects/{project_id}/pages/reorder")
    def reorder_pages(project_id: str, req: ReorderReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        by_id = {p.id: p for p in proj.pages}
        reordered = [by_id[pid] for pid in req.page_ids if pid in by_id]
        remaining = [p for p in proj.pages if p.id not in set(req.page_ids)]
        proj.pages = reordered + remaining
        store.save_project(proj)
        return _serialize_project(proj, store)

    @app.post("/api/projects/{project_id}/pages/{page_id}/assets")
    async def upload_page_asset(project_id: str, page_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        slide = next((p for p in proj.pages if p.id == page_id), None)
        if slide is None:
            raise HTTPException(status_code=404, detail="页面不存在")
        raw = await file.read()
        ext = Path(file.filename or "asset.png").suffix.lstrip(".") or "png"
        saved = store.save_unique_bytes(project_id, "assets", f"page_{page_id}", ext, raw)
        if len(slide.asset_paths) < 5:
            slide.asset_paths.append(str(saved))
        store.save_project(proj)
        return _serialize_project(proj, store)

    # -----------------------------------------------------------------------
    # Batch / Single Slide Generation (Background Job)
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/generate")
    def trigger_generate(project_id: str, req: GenerateReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        with state_lock:
            existing = next(
                (
                    j
                    for j in jobs.values()
                    if j.project_id == project_id and j.kind == "generate" and j.status in ("running", "queued")
                ),
                None,
            )
            if existing is not None:
                return existing.model_dump()
        total = len(req.page_ids) if req.page_ids else max(1, sum(1 for p in proj.pages if req.regenerate_existing or not p.generated_image_path))

        def _work(cb):
            updated = get_engine().generate_slides(
                project_id,
                target_page_ids=req.page_ids,
                regenerate_existing=req.regenerate_existing,
                progress_cb=cb,
            )
            return {"project": _serialize_project(updated, store)}

        job = _spawn_job("generate", project_id, total, _work)
        return job.model_dump()

    # -----------------------------------------------------------------------
    # Single-Page Studio Operations
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/pages/{page_id}/ocr")
    def run_page_ocr(project_id: str, page_id: str, force: bool = False) -> dict[str, Any]:
        try:
            items = get_engine().studio_ocr_slide(project_id, page_id, force=force)
            proj = store.load_project(project_id)
            assert proj is not None
            return {
                "items": [it.model_dump() for it in items],
                "project": _serialize_project(proj, store),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, GeminiClientError) as exc:
            raise HTTPException(status_code=400 if isinstance(exc, ValueError) else 502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/refine")
    def run_page_refine(project_id: str, page_id: str, req: MaskRefineReq) -> dict[str, Any]:
        def _decode_b64(s: str) -> bytes:
            payload = s.split(",", 1)[1] if "," in s else s
            return base64.b64decode(payload)

        try:
            mask_bytes = _decode_b64(req.mask_base64) if req.mask_base64 else None
            reps = [_decode_b64(r) for r in req.replacement_images_base64 if r]
            get_engine().studio_refine_with_mask(
                project_id,
                page_id,
                instruction=req.instruction,
                mask_bytes=mask_bytes,
                replacement_images=reps,
            )
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, GeminiClientError) as exc:
            raise HTTPException(status_code=400 if isinstance(exc, ValueError) else 502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/recolor")
    def run_page_recolor(project_id: str, page_id: str, req: RecolorReq) -> dict[str, Any]:
        try:
            get_engine().studio_recolor_slide(project_id, page_id, req.palette)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/replace-text")
    def run_page_replace_text(project_id: str, page_id: str, req: ReplaceTextReq) -> dict[str, Any]:
        try:
            get_engine().studio_replace_text(project_id, page_id, req.items)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/extract-bg")
    def run_extract_bg(project_id: str, page_id: str) -> dict[str, Any]:
        try:
            get_engine().studio_extract_background(project_id, page_id)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/upscale")
    def run_upscale(project_id: str, page_id: str, target_size: str = "4K") -> dict[str, Any]:
        try:
            get_engine().studio_upscale_slide(project_id, page_id, target_size=target_size)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/apply-layer-modes")
    def apply_layer_modes(project_id: str) -> dict[str, Any]:
        try:
            proj = get_engine().apply_recommended_layer_modes(project_id)
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/svg-layer")
    def run_svg_layer(project_id: str, page_id: str, set_render_mode: bool = True) -> dict[str, Any]:
        try:
            get_engine().studio_generate_svg_layer(project_id, page_id, set_render_mode=set_render_mode)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/hybrid-layer")
    def run_hybrid_layer(
        project_id: str, page_id: str, req: Optional[HybridStudioReq] = None
    ) -> dict[str, Any]:
        try:
            get_engine().studio_generate_hybrid_layer(
                project_id,
                page_id,
                transparent_prompt=(req.transparent_prompt if req else ""),
            )
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/reconstruct-layer")
    def reconstruct_layer(project_id: str, page_id: str, req: Optional[ReconstructStudioReq] = None) -> dict[str, Any]:
        """逆向重建：把效果图拆成 100% 原生可编辑的 PPT 元素（形状/表格/文本框）。"""
        try:
            slide = get_engine().studio_generate_reconstruct_layer(
                project_id, page_id, extra_hint=(req.extra_hint if req else "")
            )
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # -----------------------------------------------------------------------
    # Export Pipeline (Native Layered PPTX / Editable PPTX / Image PPTX / PDF)
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/export")
    def trigger_export(project_id: str, req: ExportReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        with state_lock:
            existing = next(
                (
                    j
                    for j in jobs.values()
                    if j.project_id == project_id and j.kind == "export" and j.status in ("running", "queued")
                ),
                None,
            )
            if existing is not None:
                return existing.model_dump()
        ready = sum(
            1
            for p in proj.pages
            if p.generated_image_path
            or (req.mode in ("editable_pptx", "native_layered_pptx") and (p.svg_path or p.hybrid_spec))
            or (req.mode == "reconstruct_pptx" and p.reconstruct_spec)
        )
        if ready == 0:
            raise HTTPException(status_code=400, detail="暂无已生成页面可供导出")

        def _work(cb):
            out_path = get_engine().export_project(
                project_id,
                mode=req.mode,
                page_ids=req.page_ids,
                use_ai_inpaint=req.use_ai_inpaint,
                progress_cb=lambda done, tot, msg: cb(msg, done, tot),
            )
            return {
                "filename": out_path.name,
                "download_url": f"/api/exports/{project_id}/{out_path.name}",
                "mode": req.mode,
            }

        job = _spawn_job("export", project_id, ready, _work)
        return job.model_dump()

    @app.get("/api/exports/{project_id}/{filename}")
    def download_export(project_id: str, filename: str):
        safe_name = Path(filename).name
        file_path = store.subdir(project_id, "exports") / safe_name
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="导出文件不存在")
        media = (
            "application/pdf"
            if safe_name.lower().endswith(".pdf")
            else "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )
        return FileResponse(path=file_path, media_type=media, filename=safe_name)

    # Mount generated media files
    current_settings.data_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(current_settings.data_dir)), name="media")

    # Mount built React SPA if present
    web_dist = BASE_DIR / "web" / "dist"
    if web_dist.exists() and (web_dist / "index.html").exists():
        assets_dir = web_dist / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            candidate = web_dist / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    return app


app = create_app()
