"""FastAPI backend server for Gemini PPT Studio (REST API + Background Jobs + Web UI)."""

from __future__ import annotations

import base64
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ppt_engine.config import BASE_DIR, EngineSettings, load_settings, save_settings
from ppt_engine.gemini_client import GeminiClientError, GeminiService
from ppt_engine.image_ops import extract_palette_local
from ppt_engine.job_stream import JobEventBus
from ppt_engine.models_v2 import SlideComment
from ppt_engine.prompts import CURATED_PALETTES, PRESET_STYLES, build_global_blueprint, infer_slide_layer_plan
from ppt_engine.skill_registry import get_prompt_skill, list_prompt_skill_summaries
from ppt_engine.routes_v2 import create_v2_router
from ppt_engine.schemas import ColorPalette, DeckOptions, OCRTextItem, PageRole, Project, RenderMode, SlideCard
from ppt_engine.security import (
    ALLOWED_MEDIA_SERVE_EXTS,
    ALLOWED_PROJECT_MEDIA_DIRS,
    MAX_DOC_UPLOAD_BYTES,
    MAX_IMAGE_UPLOAD_BYTES,
    is_within_dir,
    validate_external_url,
    validate_raster_image_bytes,
    validate_safe_id,
)
from ppt_engine.storage import ProjectStore
from ppt_engine.workflow import PPTWorkflowEngine, create_ai_service, is_slide_exportable


_LOOPBACK_ORIGIN_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?$", re.IGNORECASE)


def _extra_allowed_origins() -> set[str]:
    raw = os.getenv("CORS_ALLOWED_ORIGINS", "")
    return {item.strip().rstrip("/") for item in raw.split(",") if item.strip()}


def _is_origin_allowed(origin: str) -> bool:
    norm = (origin or "").strip().rstrip("/")
    if not norm:
        return True
    if _LOOPBACK_ORIGIN_RE.match(norm):
        return True
    return norm in _extra_allowed_origins()


async def _read_upload_limited(upload: UploadFile, max_bytes: int, label: str = "文件") -> bytes:
    raw = await upload.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail=f"{label}过大（上限 {max_bytes // (1024 * 1024)} MB）")
    return raw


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
    allow_cross_provider_ocr: Optional[bool] = None
    stagger_seconds: Optional[float] = None
    max_concurrency: Optional[int] = None


class CreateBlankReq(BaseModel):
    name: str = "未命名演示文稿"
    options: Optional[DeckOptions] = None


class ProjectPatchReq(BaseModel):
    name: Optional[str] = None
    global_blueprint: Optional[str] = None
    options: Optional[DeckOptions] = None
    brand_kit_id: Optional[str] = None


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
    speaker_notes: Optional[str] = None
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


class BatchReplaceReq(BaseModel):
    find_text: str
    replace_text: str = ""
    include_notes: bool = True
    page_ids: Optional[list[str]] = None


class EraseSelectedTextReq(BaseModel):
    item_ids: list[str]
    use_ai_inpaint: bool = False


class PatchOcrFlagsReq(BaseModel):
    items: list[dict[str, Any]]


class ExportReq(BaseModel):
    mode: Literal["editable_pptx", "native_layered_pptx", "native_restyle_pptx", "poster_layer_pptx", "reconstruct_pptx", "template_pptx", "image_pptx", "pdf", "delivery_pack"] = "native_layered_pptx"
    page_ids: Optional[list[str]] = None
    use_ai_inpaint: bool = False


class ReconstructStudioReq(BaseModel):
    extra_hint: str = ""


class RewriteSlideReq(BaseModel):
    action: Literal["concise", "executive", "to_table", "add_notes", "custom"] = "concise"
    instruction: str = ""


class TrialDraftReq(BaseModel):
    page_ids: Optional[list[str]] = None
    options: Optional[DeckOptions] = None
    brand_kit_id: Optional[str] = None
    style_gene: Optional[dict[str, Any]] = None


class ApplyTrialDraftReq(BaseModel):
    trial_id: str
    page_ids: Optional[list[str]] = None
    save_snapshot: bool = True


class ToggleExtractedAssetReq(BaseModel):
    enabled: bool


class AddCommentReq(BaseModel):
    author: str = "评审人"
    text: str


class PatchCommentReq(BaseModel):
    resolved: bool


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
        if page.get("template_spec") and isinstance(page["template_spec"], dict):
            slots_obj = page["template_spec"].get("slots") or {}
            illus = slots_obj.get("illustration")
            if isinstance(illus, dict) and illus.get("asset_path"):
                illus["asset_url"] = store.to_media_url(illus["asset_path"])
            for sc in slots_obj.get("screenshots") or []:
                if isinstance(sc, dict) and sc.get("asset_path"):
                    sc["asset_url"] = store.to_media_url(sc["asset_path"])
        if page.get("hybrid_spec") and isinstance(page["hybrid_spec"], dict):
            for illus in page["hybrid_spec"].get("illustrations", []):
                if isinstance(illus, dict) and illus.get("rgba_path"):
                    illus["rgba_url"] = store.to_media_url(illus["rgba_path"])
        for asset in page.get("extracted_assets", []):
            asset["cropped_url"] = store.to_media_url(asset.get("cropped_path"))
        for ver in page.get("history", []):
            if isinstance(ver, dict) and ver.get("image_path"):
                ver["image_url"] = store.to_media_url(ver.get("image_path"))
        if not page.get("editable_boxes") and page.get("ocr_items"):
            synthesized = []
            for it in page["ocr_items"]:
                bb = it.get("bounding_box") or []
                if len(bb) == 4:
                    ymin, xmin, ymax, xmax = bb
                    fs = float(it.get("font_size") or 16.0)
                    kind = "title" if fs >= 26 else ("subtitle" if fs >= 20 else "body")
                    synthesized.append(
                        {
                            "id": it.get("id") or f"box-{len(synthesized)}",
                            "kind": kind,
                            "text": it.get("new_text") or it.get("original_text") or "",
                            "x": int(xmin),
                            "y": int(ymin),
                            "w": max(1, int(xmax - xmin)),
                            "h": max(1, int(ymax - ymin)),
                            "font_size_pt": round(fs, 1),
                            "confidence": 0.95,
                            "overflow_risk": bool(xmax > 985 or ymax > 985),
                        }
                    )
            page["editable_boxes"] = synthesized
    # Serialize trial draft image URLs for preview comparison
    for draft in data.get("trial_drafts") or []:
        if isinstance(draft, dict) and isinstance(draft.get("images"), dict):
            draft["image_urls"] = {
                pid: store.to_media_url(path) for pid, path in draft["images"].items()
            }
        if isinstance(draft, dict) and isinstance(draft.get("style_gene"), dict):
            ref_p = draft["style_gene"].get("reference_image_path")
            if ref_p:
                draft["style_gene"]["reference_image_url"] = store.to_media_url(ref_p)
    return data


def create_app(
    settings_override: Optional[EngineSettings] = None,
    gemini_override: Optional[GeminiService] = None,
) -> FastAPI:
    app = FastAPI(title="Gemini PPT Studio API", version="0.4.0")
    extra_origins = sorted(_extra_allowed_origins())
    app.add_middleware(
        CORSMiddleware,
        allow_origins=extra_origins,
        allow_origin_regex=r"^https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept"],
    )

    @app.middleware("http")
    async def _guard_cross_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and not _is_origin_allowed(origin):
            return JSONResponse(status_code=403, content={"detail": "禁止来自非本地源的跨域请求"})
        return await call_next(request)

    state_lock = threading.Lock()
    current_settings = settings_override or load_settings()
    store = ProjectStore(current_settings.data_dir)
    job_bus = JobEventBus(state_file=current_settings.data_dir / "jobs_state.json")
    jobs: dict[str, JobState] = {}
    cancelled_jobs: set[str] = set()

    def _prune_legacy_jobs() -> None:
        if len(jobs) <= 100:
            return
        keep_ids = {
            j.id
            for j in sorted(
                jobs.values(),
                key=lambda x: (1 if x.status in ("queued", "running") else 0, x.updated_at),
                reverse=True,
            )[:100]
        }
        for k in list(jobs.keys()):
            if k not in keep_ids:
                jobs.pop(k, None)
                cancelled_jobs.discard(k)

    def _snapshot_settings() -> EngineSettings:
        with state_lock:
            return current_settings.model_copy(deep=True)

    def get_engine() -> PPTWorkflowEngine:
        s = _snapshot_settings()
        ai_client = gemini_override if gemini_override is not None else create_ai_service(s)
        return PPTWorkflowEngine(s, store=store, gemini=ai_client)

    def _spawn_job(kind: str, project_id: str, total: int, worker, *, target_page_ids: Optional[list[str]] = None) -> JobState:
        bus_evt = job_bus.create_job(kind=kind, project_id=project_id, total=max(1, total), message="任务已提交…")
        job_id = bus_evt.job_id
        job = JobState(id=job_id, kind=kind, project_id=project_id, status="running", total=max(1, total))
        with state_lock:
            jobs[job_id] = job
            _prune_legacy_jobs()
        initial_stage = "pptx_build" if kind == "export" else "image_gen"
        job_bus.publish(job_id, status="running", stage=initial_stage, total=max(1, total), message="任务启动中…")

        def _infer_stage(msg: str) -> str:
            if kind == "export":
                if "识字" in msg or "OCR" in msg:
                    return "vision_extract"
                if "擦字" in msg or "重建" in msg:
                    return "layer_reconstruct"
                return "pptx_build"
            if "过渡页" in msg or "生成" in msg:
                return "image_gen"
            if "保图" in msg:
                return "photo_restore"
            return "image_gen"

        def _update(msg: str, done: int, tot: int) -> None:
            with state_lock:
                if job_id in cancelled_jobs:
                    raise RuntimeError("任务已被用户手动取消")
                job.message = msg
                job.done = done
                job.total = max(1, tot)
                job.updated_at = time.time()
            job_bus.publish(
                job_id,
                status="running",
                stage=_infer_stage(msg),  # type: ignore[arg-type]
                done=done,
                total=max(1, tot),
                message=msg,
                persist=False,
            )

        def _runner() -> None:
            try:
                res = worker(_update)
                failed_ids: list[str] = []
                if kind == "generate":
                    latest_proj = store.load_project(project_id)
                    if latest_proj:
                        scope = set(target_page_ids) if target_page_ids else None
                        failed_ids = [
                            p.id
                            for p in latest_proj.pages
                            if (scope is None or p.id in scope) and (p.status == "error" or p.error)
                        ]
                with state_lock:
                    if job_id in cancelled_jobs:
                        job.status = "failed"
                        job.message = "已取消"
                        job.error = "已手动取消任务（已完成页面的进度已自动保存）"
                        job.updated_at = time.time()
                        final_cancelled = True
                    else:
                        final_cancelled = False
                        job.status = "completed"
                        job.done = job.total
                        final_done = job.done
                        final_total = job.total
                        job.message = (
                            f"部分页面失败（{len(failed_ids)} 页），可点击一键重试失败页"
                            if failed_ids
                            else "已完成"
                        )
                        final_msg = job.message
                        job.result = res
                        job.updated_at = time.time()
                if final_cancelled:
                    return
                bus_res = {k: v for k, v in (res or {}).items() if k != "project"} if isinstance(res, dict) else res
                job_bus.publish(
                    job_id,
                    status="partial" if failed_ids else "completed",
                    stage="completed",
                    done=final_done,
                    total=final_total,
                    message=final_msg,
                    failed_page_ids=failed_ids or None,
                    result=bus_res,
                )
            except Exception as exc:
                with state_lock:
                    if job_id in cancelled_jobs:
                        job.status = "failed"
                        job.message = "已取消"
                        job.error = "已手动取消任务（已完成页面的进度已自动保存）"
                        job.updated_at = time.time()
                        return
                    job.status = "failed"
                    job.error = str(exc)
                    job.message = f"失败：{exc}"
                    job.updated_at = time.time()
                job_bus.publish(
                    job_id,
                    status="failed",
                    stage="failed",
                    message=f"失败：{exc}",
                    error=str(exc),
                )

        threading.Thread(target=_runner, daemon=True).start()
        return job

    # -----------------------------------------------------------------------
    # Health, Meta & Settings
    # -----------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        s = _snapshot_settings()
        active_key = s.ark_api_key if s.provider == "volcengine" else s.gemini_api_key
        return {
            "ok": True,
            "version": "0.4.0",
            "provider": s.provider,
            "has_api_key": bool(active_key),
        }

    @app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        return {
            "preset_styles": [{"name": k, "description": v} for k, v in PRESET_STYLES.items()],
            "curated_palettes": CURATED_PALETTES,
            "prompt_skills": list_prompt_skill_summaries(),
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
            "settings": _snapshot_settings().masked_dict(),
        }

    @app.get("/api/skills")
    def list_skills() -> dict[str, Any]:
        return {"skills": list_prompt_skill_summaries()}

    @app.get("/api/skills/{skill_id}")
    def read_skill_detail(skill_id: str) -> dict[str, Any]:
        skill = get_prompt_skill(skill_id)
        if skill is None:
            raise HTTPException(status_code=404, detail=f"未找到提示词 Skill: {skill_id}")
        return skill.to_detail_dict()

    @app.get("/api/settings")
    def read_settings() -> dict[str, Any]:
        return _snapshot_settings().masked_dict()

    @app.post("/api/settings")
    def update_settings(req: SettingsUpdateReq) -> dict[str, Any]:
        nonlocal current_settings
        with state_lock:
            candidate = current_settings.model_copy(deep=True)
            if req.provider in ("gemini", "volcengine"):
                candidate.provider = req.provider
            if req.gemini_api_key is not None and req.gemini_api_key.strip():
                candidate.gemini_api_key = req.gemini_api_key.strip()
            if req.gemini_base_url is not None:
                val = req.gemini_base_url.strip()
                if val:
                    try:
                        validate_external_url(val)
                    except ValueError as exc:
                        raise HTTPException(status_code=400, detail=f"非法的 GEMINI_BASE_URL: {exc}") from exc
                candidate.gemini_base_url = val
            if req.text_model:
                candidate.text_model = req.text_model.strip()
            if req.vision_model:
                candidate.vision_model = req.vision_model.strip()
            if req.image_model:
                candidate.image_model = req.image_model.strip()
            if req.ark_api_key is not None and req.ark_api_key.strip():
                candidate.ark_api_key = req.ark_api_key.strip()
            if req.ark_base_url is not None and req.ark_base_url.strip():
                val = req.ark_base_url.strip()
                try:
                    validate_external_url(val)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"非法的 ARK_BASE_URL: {exc}") from exc
                candidate.ark_base_url = val
            if req.ark_text_model:
                candidate.ark_text_model = req.ark_text_model.strip()
            if req.ark_vision_model:
                candidate.ark_vision_model = req.ark_vision_model.strip()
            if req.ark_image_model:
                candidate.ark_image_model = req.ark_image_model.strip()
            if req.allow_cross_provider_ocr is not None:
                candidate.allow_cross_provider_ocr = bool(req.allow_cross_provider_ocr)
            if req.stagger_seconds is not None:
                candidate.stagger_seconds = max(0.0, min(15.0, float(req.stagger_seconds)))
            if req.max_concurrency is not None:
                candidate.max_concurrency = max(1, min(8, int(req.max_concurrency)))
            try:
                save_settings(candidate)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            current_settings = candidate
            return candidate.masked_dict()

    @app.post("/api/palette/extract")
    async def extract_palette_api(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await _read_upload_limited(file, MAX_IMAGE_UPLOAD_BYTES, "参考图片")
        try:
            validate_raster_image_bytes(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        pal = extract_palette_local(raw)
        return {"palette": pal.model_dump()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        with state_lock:
            job = jobs.get(job_id)
            if job is not None:
                return job.model_dump()
        evt = job_bus.get(job_id)
        if evt is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        mapped_status = "completed" if evt.status == "partial" else evt.status
        return JobState(
            id=evt.job_id,
            kind=evt.kind,
            project_id=evt.project_id,
            status=mapped_status,  # type: ignore[arg-type]
            done=evt.done,
            total=max(1, evt.total),
            message=evt.message,
            result=evt.result,
            error=evt.error,
            updated_at=evt.timestamp,
        ).model_dump()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        with state_lock:
            job = jobs.get(job_id)
            if job is None:
                evt = job_bus.get(job_id)
                if evt is None:
                    raise HTTPException(status_code=404, detail="任务不存在")
                if evt.status in ("running", "queued"):
                    cancelled_jobs.add(job_id)
                    job_bus.publish(
                        job_id,
                        status="failed",
                        stage="failed",
                        message="已取消",
                        error="已手动取消任务（已完成页面的进度已自动保存）",
                    )
                return JobState(
                    id=evt.job_id,
                    kind=evt.kind,
                    project_id=evt.project_id,
                    status="failed",
                    done=evt.done,
                    total=max(1, evt.total),
                    message="已取消",
                    error="已手动取消任务（已完成页面的进度已自动保存）",
                    updated_at=time.time(),
                ).model_dump()
            if job.status in ("running", "queued"):
                cancelled_jobs.add(job_id)
                job.status = "failed"
                job.error = "已手动取消任务（已完成页面的进度已自动保存）"
                job.message = "已取消"
                job.updated_at = time.time()
                if job_bus.get(job_id) is not None:
                    job_bus.publish(
                        job_id,
                        status="failed",
                        stage="failed",
                        message="已取消",
                        error=job.error,
                    )
            return job.model_dump()

    @app.get("/api/projects/{project_id}/active-job")
    def get_active_project_job(project_id: str) -> dict[str, Any]:
        with state_lock:
            active = [
                j
                for j in jobs.values()
                if j.project_id == project_id and j.status in ("running", "queued")
            ]
            if active:
                latest = max(active, key=lambda j: j.updated_at)
                return {"job": latest.model_dump()}
        bus_active = job_bus.list_project_jobs(project_id, active_only=True)
        if not bus_active:
            return {"job": None}
        evt = bus_active[0]
        return {
            "job": JobState(
                id=evt.job_id,
                kind=evt.kind,
                project_id=evt.project_id,
                status=evt.status,  # type: ignore[arg-type]
                done=evt.done,
                total=max(1, evt.total),
                message=evt.message,
                result=evt.result,
                error=evt.error,
                updated_at=evt.timestamp,
            ).model_dump()
        }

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
        if not any(p.status == "generating" for p in project.pages):
            return project

        def _heal(p_obj: Project) -> Project:
            for p in p_obj.pages:
                if p.status == "generating":
                    p.status = "done" if p.generated_image_path else "idle"
            return p_obj

        healed = store.mutate_project(project.id, _heal)
        return healed or project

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
        def _mut(proj: Project) -> Project:
            if req.name is not None:
                proj.name = req.name.strip() or proj.name
            if "brand_kit_id" in req.model_fields_set:
                proj.brand_kit_id = (req.brand_kit_id or "").strip() or None
            if req.options is not None:
                proj.options = req.options
                if req.global_blueprint is None:
                    first_title = proj.pages[0].title if proj.pages else proj.name
                    proj.global_blueprint = build_global_blueprint(first_title, proj.options, proj.style_gene)
            if req.global_blueprint is not None:
                proj.global_blueprint = req.global_blueprint
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> dict[str, bool]:
        try:
            ok = store.delete_project(project_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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

    @app.post("/api/projects/solution-brief")
    async def analyze_solution_brief(
        theme: str = Form(""),
        requirements: str = Form(""),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        from ppt_engine.solution_briefing import build_briefing_questions, ingest_context_basket

        raw_files: list[tuple[str, bytes]] = []
        for f in files[:12]:
            raw = await _read_upload_limited(f, MAX_DOC_UPLOAD_BYTES, f.filename or "参考资料")
            raw_files.append((f.filename or "file", raw))
        try:
            basket = ingest_context_basket(raw_files)
            if not theme.strip() and not basket["doc_summaries"] and not requirements.strip():
                raise HTTPException(status_code=400, detail="请先输入演示主题或上传至少 1 份参考资料")
            return build_briefing_questions(theme, requirements, basket)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/projects/from-brief")
    async def create_from_solution_brief(
        theme: str = Form(""),
        page_count: int = Form(10),
        requirements: str = Form(""),
        answers_json: str = Form("{}"),
        options_json: str = Form("{}"),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        import json as _json
        from ppt_engine.solution_briefing import (
            compile_briefed_requirements,
            ingest_context_basket,
            mount_basket_images_to_project,
        )

        if not 1 <= page_count <= 60:
            raise HTTPException(status_code=400, detail="页数需在 1 ~ 60 页之间")
        raw_files: list[tuple[str, bytes]] = []
        for f in files[:12]:
            raw = await _read_upload_limited(f, MAX_DOC_UPLOAD_BYTES, f.filename or "参考资料")
            raw_files.append((f.filename or "file", raw))
        try:
            basket = ingest_context_basket(raw_files)
            effective_theme = theme.strip() or basket.get("inferred_theme", "").strip()
            if not effective_theme:
                raise HTTPException(status_code=400, detail="请输入演示主题或上传包含标题的参考文档")
            answers = _json.loads(answers_json) if answers_json.strip() else {}
            opts_dict = _json.loads(options_json) if options_json.strip() else {}
            opts = DeckOptions.model_validate(opts_dict) if opts_dict else DeckOptions()
            merged_req = compile_briefed_requirements(
                user_requirements=requirements,
                answers=answers if isinstance(answers, dict) else {},
                basket=basket,
            )
            proj = get_engine().create_from_outline(
                effective_theme,
                page_count=page_count,
                requirements=merged_req,
                options=opts,
            )
            if basket["image_files"]:
                mount_basket_images_to_project(proj, store, basket["image_files"])
                proj = store.load_project(proj.id) or proj
            return _serialize_project(proj, store)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        prompt_skill_id: str = Form(""),
    ) -> dict[str, Any]:
        raw = await _read_upload_limited(file, MAX_DOC_UPLOAD_BYTES, "Word 文档")
        try:
            proj = get_engine().create_from_text_or_word(
                docx_bytes=raw,
                project_name=Path(file.filename or "Word文稿").stem,
                options=DeckOptions(preset_style=preset_style, prompt_skill_id=prompt_skill_id.strip()),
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
            raw = await _read_upload_limited(f, MAX_DOC_UPLOAD_BYTES, "原稿文件")
            fname = f.filename or "upload.png"
            if fname.lower().endswith(".pdf") or raw.startswith(b"%PDF"):
                pdf_bytes = raw
                inferred_name = Path(fname).stem or project_name
            else:
                try:
                    ext = validate_raster_image_bytes(raw)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                img_files.append((f"{Path(fname).stem or 'slide'}.{ext}", raw))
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
        raw = await _read_upload_limited(file, MAX_DOC_UPLOAD_BYTES, "参考文件")
        fname = file.filename or "reference.png"
        if not (fname.lower().endswith(".pdf") or raw.startswith(b"%PDF")):
            try:
                ext = validate_raster_image_bytes(raw)
                fname = f"{Path(fname).stem or 'reference'}.{ext}"
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            get_engine().analyze_style_reference(
                project_id,
                file_bytes=raw,
                filename=fname,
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
        def _mut(proj: Project) -> Project:
            proj.style_gene = None
            first_title = proj.pages[0].title if proj.pages else proj.name
            proj.global_blueprint = build_global_blueprint(first_title, proj.options, None)
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.post("/api/projects/{project_id}/bg-template")
    async def upload_global_bg(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        if not store.project_exists(project_id):
            raise HTTPException(status_code=404, detail="项目不存在")
        raw = await _read_upload_limited(file, MAX_IMAGE_UPLOAD_BYTES, "背景底图")
        try:
            safe_ext = validate_raster_image_bytes(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        saved = store.save_unique_bytes(project_id, "assets", "global_bg", safe_ext, raw)

        def _mut(proj: Project) -> Project:
            proj.options.bg_image_path = str(saved)
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}/bg-template")
    def clear_global_bg(project_id: str) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            proj.options.bg_image_path = None
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    # -----------------------------------------------------------------------
    # Page CRUD, Assets & Reorder
    # -----------------------------------------------------------------------

    @app.post("/api/projects/{project_id}/pages")
    def add_page(project_id: str, req: AddPageReq) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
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
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.patch("/api/projects/{project_id}/pages/{page_id}")
    def patch_page(project_id: str, page_id: str, req: PatchPageReq) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            text_changed = False
            if req.page_role is not None:
                slide.page_role = req.page_role
                text_changed = True
            if req.render_mode is not None:
                slide.render_mode = req.render_mode
            if req.title is not None and req.title != slide.title:
                slide.title = req.title
                text_changed = True
                if slide.generated_image_path:
                    slide.content_dirty = True
            if req.content is not None and req.content != slide.content:
                slide.content = req.content
                text_changed = True
                if slide.generated_image_path:
                    slide.content_dirty = True
            if req.custom_prompt is not None and req.custom_prompt != slide.custom_prompt:
                slide.custom_prompt = req.custom_prompt
                text_changed = True
                if slide.generated_image_path:
                    slide.content_dirty = True
            if req.speaker_notes is not None:
                slide.speaker_notes = req.speaker_notes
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
                slide.reconstruct_spec = None
                slide.ocr_items = []
                slide.status = "idle"
                slide.error = None
                slide.content_dirty = False
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}/pages/{page_id}")
    def delete_page(project_id: str, page_id: str) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            proj.pages = [p for p in proj.pages if p.id != page_id]
            proj.anchor_page_ids = [pid for pid in proj.anchor_page_ids if pid != page_id]
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.post("/api/projects/{project_id}/pages/reorder")
    def reorder_pages(project_id: str, req: ReorderReq) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            by_id = {p.id: p for p in proj.pages}
            reordered = [by_id[pid] for pid in req.page_ids if pid in by_id]
            remaining = [p for p in proj.pages if p.id not in set(req.page_ids)]
            proj.pages = reordered + remaining
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.post("/api/projects/{project_id}/pages/{page_id}/assets")
    async def upload_page_asset(project_id: str, page_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        proj_check = store.load_project(project_id)
        if proj_check is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        slide_check = next((p for p in proj_check.pages if p.id == page_id), None)
        if slide_check is None:
            raise HTTPException(status_code=404, detail="页面不存在")
        if len(slide_check.asset_paths) >= 5:
            raise HTTPException(status_code=400, detail="每页最多添加 5 张配图素材")
        raw = await _read_upload_limited(file, MAX_IMAGE_UPLOAD_BYTES, "配图素材")
        try:
            safe_ext = validate_raster_image_bytes(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        saved = store.save_unique_bytes(project_id, "assets", f"page_{page_id}", safe_ext, raw)

        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            if len(slide.asset_paths) >= 5:
                try:
                    saved.unlink(missing_ok=True)
                except OSError:
                    pass
                raise HTTPException(status_code=400, detail="每页最多添加 5 张配图素材")
            slide.asset_paths.append(str(saved))
            if slide.generated_image_path:
                slide.content_dirty = True
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}/pages/{page_id}/assets/{asset_index}")
    def delete_page_asset(project_id: str, page_id: str, asset_index: int) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            if asset_index < 0 or asset_index >= len(slide.asset_paths):
                raise HTTPException(status_code=400, detail="配图索引超出范围")
            slide.asset_paths.pop(asset_index)
            if slide.generated_image_path:
                slide.content_dirty = True
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.patch("/api/projects/{project_id}/pages/{page_id}/extracted-assets/{asset_index}")
    def toggle_extracted_asset(
        project_id: str, page_id: str, asset_index: int, req: ToggleExtractedAssetReq
    ) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            if asset_index < 0 or asset_index >= len(slide.extracted_assets):
                raise HTTPException(status_code=400, detail="原稿提取素材索引超出范围")
            slide.extracted_assets[asset_index].enabled = req.enabled
            if slide.generated_image_path:
                slide.content_dirty = True
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    # -----------------------------------------------------------------------
    # Non-Destructive Trial Drafts: adjust style/aspect/brand → preview 2 pages → confirm save
    # -----------------------------------------------------------------------
    @app.post("/api/projects/{project_id}/trial-drafts")
    def create_trial_draft(project_id: str, req: TrialDraftReq) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        style_gene_override = None
        if req.style_gene:
            try:
                from ppt_engine.schemas import StyleGene

                style_gene_override = StyleGene.model_validate(req.style_gene)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"style_gene 参数无效：{exc}") from exc
        try:
            draft = get_engine()._build_trial_draft(
                proj,
                page_ids=req.page_ids,
                options=req.options,
                brand_kit_id=req.brand_kit_id,
                brand_kit_id_explicit=("brand_kit_id" in req.model_fields_set),
                style_gene_override=style_gene_override,
            )
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        pruned_ids: list[str] = []

        def _mut_trial(latest: Project) -> Project:
            combined = [draft] + [d for d in (latest.trial_drafts or []) if d.get("id") != draft["id"]]
            for dropped in combined[5:]:
                if isinstance(dropped, dict) and dropped.get("id"):
                    pruned_ids.append(str(dropped["id"]))
            latest.trial_drafts = combined[:5]
            return latest

        saved_proj = store.mutate_project(project_id, _mut_trial)
        if saved_proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        for old_id in pruned_ids:
            get_engine().cleanup_trial_files(project_id, old_id)
        payload = _serialize_project(saved_proj, store)
        draft_serialized = next((d for d in payload["trial_drafts"] if d["id"] == draft["id"]), draft)
        return {"draft": draft_serialized, "project": payload}

    @app.post("/api/projects/{project_id}/trial-drafts/{trial_id}/apply")
    def apply_trial_draft(project_id: str, trial_id: str, req: ApplyTrialDraftReq) -> dict[str, Any]:
        def _mut_apply(proj: Project) -> Project:
            draft = next((d for d in (proj.trial_drafts or []) if d.get("id") == trial_id), None)
            if draft is None:
                raise HTTPException(status_code=404, detail="试跑草稿不存在，请重新生成")
            try:
                from ppt_engine.schemas import DeckOptions, StyleGene

                new_opts = DeckOptions.model_validate(draft.get("options") or proj.options.model_dump())
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"草稿参数损坏：{exc}") from exc

            if req.save_snapshot:
                proj.previous_saved_snapshot = {"options": proj.options.model_dump(), "brand_kit_id": proj.brand_kit_id}
            proj.options = new_opts
            proj.brand_kit_id = draft.get("brand_kit_id")
            if draft.get("style_gene"):
                try:
                    proj.style_gene = StyleGene.model_validate(draft["style_gene"])
                except Exception:
                    pass
            first_title = proj.pages[0].title if proj.pages else proj.name
            proj.global_blueprint = build_global_blueprint(first_title, proj.options, proj.style_gene)

            target_ids = set(req.page_ids or draft.get("page_ids") or [])
            for pid, img_path in (draft.get("images") or {}).items():
                if target_ids and pid not in target_ids:
                    continue
                slide = next((p for p in proj.pages if p.id == pid), None)
                if slide is None or not Path(img_path).exists():
                    continue
                slide.generated_image_path = str(Path(img_path))
                slide.content_dirty = False
                slide.status = "done"
                slide.error = None
                slide.erased_image_path = None
                slide.ocr_items = []
                slide.push_version(
                    str(img_path),
                    action="generate",
                    resolution=proj.options.image_size,
                    prompt_note=f"试跑采纳（{proj.options.preset_style} / {proj.options.aspect_ratio}）",
                )
            return proj

        updated = store.mutate_project(project_id, _mut_apply)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.post("/api/projects/{project_id}/revert-options")
    def revert_saved_options(project_id: str) -> dict[str, Any]:
        """Undo last 'apply trial draft' options change."""
        def _mut_revert(proj: Project) -> Project:
            snap = proj.previous_saved_snapshot
            if not snap:
                raise HTTPException(status_code=400, detail="没有可撤回的上一步保存记录")
            from ppt_engine.schemas import DeckOptions

            proj.options = DeckOptions.model_validate(snap["options"])
            proj.brand_kit_id = snap.get("brand_kit_id")
            proj.previous_saved_snapshot = None
            first_title = proj.pages[0].title if proj.pages else proj.name
            proj.global_blueprint = build_global_blueprint(first_title, proj.options, proj.style_gene)
            return proj

        try:
            updated = store.mutate_project(project_id, _mut_revert)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}/trial-drafts/{trial_id}")
    def delete_trial_draft(project_id: str, trial_id: str) -> dict[str, Any]:
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        get_engine().delete_trial_draft(project_id, trial_id)
        fresh = store.load_project(project_id) or proj
        return _serialize_project(fresh, store)

    @app.post("/api/projects/{project_id}/pages/{page_id}/ai-rewrite")
    def ai_rewrite_page(project_id: str, page_id: str, req: RewriteSlideReq) -> dict[str, Any]:
        try:
            get_engine().ai_rewrite_slide_card(
                project_id,
                page_id,
                action=req.action,
                instruction=req.instruction,
            )
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GeminiClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/pages/{page_id}/comments")
    def add_page_comment(project_id: str, page_id: str, req: AddCommentReq) -> dict[str, Any]:
        if not req.text.strip():
            raise HTTPException(status_code=400, detail="批注内容不能为空")

        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            slide.comments.append(SlideComment(author=req.author.strip() or "评审人", text=req.text.strip()))
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.patch("/api/projects/{project_id}/pages/{page_id}/comments/{comment_id}")
    def patch_page_comment(project_id: str, page_id: str, comment_id: str, req: PatchCommentReq) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            cmt = next((c for c in slide.comments if c.id == comment_id), None)
            if cmt is None:
                raise HTTPException(status_code=404, detail="批注不存在")
            cmt.resolved = req.resolved
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    @app.delete("/api/projects/{project_id}/pages/{page_id}/comments/{comment_id}")
    def delete_page_comment(project_id: str, page_id: str, comment_id: str) -> dict[str, Any]:
        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            slide.comments = [c for c in slide.comments if c.id != comment_id]
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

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

        job = _spawn_job("generate", project_id, total, _work, target_page_ids=req.page_ids)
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

    @app.patch("/api/projects/{project_id}/pages/{page_id}/ocr-flags")
    def patch_page_ocr_flags(project_id: str, page_id: str, req: PatchOcrFlagsReq) -> dict[str, Any]:
        """Persist per-OCR-item flags (such as `is_artistic`) without re-running OCR."""
        updates_by_id = {
            str(item["id"]): bool(item["is_artistic"])
            for item in req.items
            if isinstance(item, dict) and "id" in item and "is_artistic" in item
        }

        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            changed = False
            for ocr in slide.ocr_items:
                if ocr.id in updates_by_id and ocr.is_artistic != updates_by_id[ocr.id]:
                    ocr.is_artistic = updates_by_id[ocr.id]
                    changed = True
            if changed:
                slide.erased_image_path = None
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return _serialize_project(updated, store)

    # -----------------------------------------------------------------------
    # Hybrid Template Engine v1 Endpoints (0-Token live edit & 8 native layouts)
    # -----------------------------------------------------------------------

    @app.get("/api/templates/layouts")
    def list_template_layouts() -> dict[str, Any]:
        from ppt_engine.diagram_svg import DIAGRAM_CATALOG
        from ppt_engine.template_engine import LAYOUT_CATALOG

        return {"layouts": LAYOUT_CATALOG, "diagrams": DIAGRAM_CATALOG}

    @app.get("/api/diagrams/catalog")
    def list_diagram_catalog() -> dict[str, Any]:
        from ppt_engine.diagram_svg import DIAGRAM_CATALOG

        return {"diagrams": DIAGRAM_CATALOG}

    @app.post("/api/diagrams/render-svg")
    def render_diagram_svg_endpoint(payload: dict[str, Any]) -> dict[str, Any]:
        from ppt_engine.diagram_svg import DiagramSpec, render_diagram_svg

        try:
            spec = DiagramSpec.model_validate(payload.get("diagram") or payload)
            pal = ColorPalette.model_validate(payload["palette"]) if isinstance(payload.get("palette"), dict) else None
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"图表参数无效：{exc}") from exc
        svg = render_diagram_svg(spec, palette=pal)
        return {"kind": spec.kind, "svg": svg}

    @app.post("/api/projects/{project_id}/pages/{page_id}/template-spec")
    def generate_page_template_spec(project_id: str, page_id: str) -> dict[str, Any]:
        from ppt_engine.template_engine import audit_template_spec, infer_template_spec_from_slide

        def _mut(proj: Project) -> Project:
            idx = next((i for i, p in enumerate(proj.pages) if p.id == page_id), -1)
            if idx < 0:
                raise HTTPException(status_code=404, detail="页面不存在")
            slide = proj.pages[idx]
            spec = infer_template_spec_from_slide(slide, page_index=idx)
            slide.template_spec = spec.model_dump()
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        slide_obj = next(p for p in updated.pages if p.id == page_id)
        from ppt_engine.template_engine import TemplateSlideSpec

        warnings = audit_template_spec(
            TemplateSlideSpec.model_validate(slide_obj.template_spec),
            palette=updated.options.color_palette,
        )
        return {
            "project": _serialize_project(updated, store),
            "template_spec": slide_obj.template_spec,
            "warnings": warnings,
        }

    @app.post("/api/projects/{project_id}/template-auto-fix")
    def auto_fix_project_templates(project_id: str) -> dict[str, Any]:
        """Run deterministic QA audit + auto-fix loop across all slides (0 Token)."""
        from ppt_engine.template_engine import (
            TemplateSlideSpec,
            auto_fix_slide_overflow,
            infer_template_spec_from_slide,
        )

        report_pages: list[dict[str, Any]] = []

        def _mut(proj: Project) -> Project:
            pal = proj.options.color_palette
            for idx, slide in enumerate(proj.pages):
                if slide.template_spec:
                    spec = TemplateSlideSpec.model_validate(slide.template_spec)
                else:
                    spec = infer_template_spec_from_slide(slide, page_index=idx)
                res = auto_fix_slide_overflow(spec, palette=pal)
                slide.template_spec = res["spec"].model_dump()
                report_pages.append(
                    {
                        "page_id": slide.id,
                        "page_num": idx + 1,
                        "title": res["spec"].header.title,
                        "before_count": len(res["before_warnings"]),
                        "after_count": len(res["after_warnings"]),
                        "before_warnings": res["before_warnings"],
                        "after_warnings": res["after_warnings"],
                        "actions_applied": res["actions_applied"],
                        "split_suggested": res["split_suggested"],
                        "fixed": res["fixed"],
                    }
                )
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return {
            "project": _serialize_project(updated, store),
            "fixed_pages": sum(1 for r in report_pages if r["fixed"]),
            "split_suggested_pages": sum(1 for r in report_pages if r["split_suggested"]),
            "warnings_before": sum(r["before_count"] for r in report_pages),
            "warnings_after": sum(r["after_count"] for r in report_pages),
            "pages": report_pages,
        }

    @app.patch("/api/projects/{project_id}/pages/{page_id}/template-spec")
    def update_page_template_spec(
        project_id: str, page_id: str, spec_payload: dict[str, Any]
    ) -> dict[str, Any]:
        from ppt_engine.template_engine import TemplateSlideSpec, audit_template_spec

        try:
            validated = TemplateSlideSpec.model_validate(spec_payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"模板结构无效：{exc}") from exc

        def _mut(proj: Project) -> Project:
            slide = next((p for p in proj.pages if p.id == page_id), None)
            if slide is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            slide.template_spec = validated.model_dump()
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return {
            "project": _serialize_project(updated, store),
            "template_spec": validated.model_dump(),
            "warnings": audit_template_spec(validated, palette=updated.options.color_palette),
        }

    @app.get("/api/projects/{project_id}/consistency-audit")
    def get_project_consistency_audit(project_id: str) -> dict[str, Any]:
        from ppt_engine.deck_consistency import build_full_consistency_report

        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return build_full_consistency_report(proj)

    @app.post("/api/projects/{project_id}/batch-replace")
    def run_project_batch_replace(project_id: str, req: BatchReplaceReq) -> dict[str, Any]:
        from ppt_engine.deck_consistency import batch_replace_in_project, build_full_consistency_report

        if not req.find_text.strip():
            raise HTTPException(status_code=400, detail="请输入需要查找的原词或数字")

        replace_summary: dict[str, Any] = {}

        def _mut(proj: Project) -> Project:
            nonlocal replace_summary
            replace_summary = batch_replace_in_project(
                proj,
                req.find_text,
                req.replace_text,
                include_notes=req.include_notes,
                page_ids=req.page_ids,
            )
            return proj

        updated = store.mutate_project(project_id, _mut)
        if updated is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return {
            "project": _serialize_project(updated, store),
            "affected_pages": replace_summary.get("affected_pages", []),
            "total_replacements": replace_summary.get("total_replacements", 0),
            "audit": build_full_consistency_report(updated),
        }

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

    @app.post("/api/projects/{project_id}/pages/{page_id}/erase-text")
    def run_page_erase_text(project_id: str, page_id: str, req: EraseSelectedTextReq) -> dict[str, Any]:
        try:
            get_engine().studio_erase_selected_text(
                project_id,
                page_id,
                req.item_ids,
                use_ai_inpaint=req.use_ai_inpaint,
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

    @app.post("/api/projects/{project_id}/pages/{page_id}/white-bg")
    def run_page_white_bg(project_id: str, page_id: str) -> dict[str, Any]:
        try:
            get_engine().studio_remaster_white_bg(project_id, page_id)
            proj = store.load_project(project_id)
            assert proj is not None
            return _serialize_project(proj, store)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        id_set = set(req.page_ids) if req.page_ids else None
        ready = sum(1 for p in proj.pages if is_slide_exportable(p, req.mode, id_set))
        if ready == 0:
            raise HTTPException(status_code=400, detail="暂无符合当前导出格式的可用页面")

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
                "download_url": f"/api/exports/{quote(project_id, safe='')}/{quote(out_path.name, safe='')}",
                "mode": req.mode,
            }

        job = _spawn_job("export", project_id, ready, _work, target_page_ids=req.page_ids)
        return job.model_dump()

    @app.get("/api/projects/{project_id}/exports")
    def list_project_exports(project_id: str) -> dict[str, Any]:
        if not store.project_exists(project_id):
            raise HTTPException(status_code=404, detail="项目不存在")
        exp_dir = store.subdir(project_id, "exports")
        items: list[dict[str, Any]] = []
        if exp_dir.exists():
            for fp in sorted(exp_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if not fp.is_file() or fp.name.startswith("."):
                    continue
                st = fp.stat()
                items.append(
                    {
                        "filename": fp.name,
                        "size_bytes": st.st_size,
                        "created_at": st.st_mtime,
                        "download_url": f"/api/exports/{quote(project_id, safe='')}/{quote(fp.name, safe='')}",
                    }
                )
        return {"items": items[:20]}

    @app.get("/api/exports/{project_id}/{filename}")
    def download_export(project_id: str, filename: str):
        if not store.project_exists(project_id):
            raise HTTPException(status_code=404, detail="导出文件不存在")
        safe_name = Path(filename).name
        if not safe_name or safe_name in (".", ".."):
            raise HTTPException(status_code=404, detail="导出文件不存在")
        exp_dir = store.subdir(project_id, "exports")
        file_path = (exp_dir / safe_name).resolve()
        if not is_within_dir(file_path, exp_dir) or not file_path.is_file():
            raise HTTPException(status_code=404, detail="导出文件不存在")
        lower = safe_name.lower()
        if lower.endswith(".pdf"):
            media = "application/pdf"
        elif lower.endswith(".zip"):
            media = "application/zip"
        else:
            media = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        return FileResponse(path=file_path, media_type=media, filename=safe_name)

    def _v2_trigger_generate(project_id: str, page_ids: list[str]) -> dict[str, Any]:
        return trigger_generate(project_id, GenerateReq(page_ids=page_ids, regenerate_existing=True))

    def _v2_vision_qa(sheet_bytes: bytes, system_prompt: str) -> str:
        s = _snapshot_settings()
        eng = get_engine()
        return eng.gemini.generate_text(
            "请按系统提示词对这张整套 PPT 缩略图 Contact Sheet 执行视觉一致性体检，仅返回纯 JSON。",
            labeled_images=[("[Deck Contact Sheet]", sheet_bytes)],
            model=s.vision_model if s.provider == "gemini" else s.ark_vision_model,
            temperature=0.2,
            system_instruction=system_prompt,
        )

    app.include_router(
        create_v2_router(
            store=store,
            job_bus=job_bus,
            trigger_generate_fn=_v2_trigger_generate,
            vision_qa_fn=_v2_vision_qa,
            settings_getter=_snapshot_settings,
            serialize_project_fn=lambda p: _serialize_project(_heal_stale_generating(p), store),
        )
    )

    # Strictly allowlisted media route (NEVER expose settings.json, jobs_state.json, project.json, or kit.json!)
    current_settings.data_dir.mkdir(parents=True, exist_ok=True)
    data_root = current_settings.data_dir.resolve()

    @app.get("/media/{media_path:path}")
    def serve_media_file(media_path: str):
        norm = (media_path or "").replace("\\", "/").lstrip("/")
        if not norm or ".." in norm.split("/"):
            raise HTTPException(status_code=404, detail="资源不存在")
        parts = norm.split("/")
        if any(not p or p.startswith(".") for p in parts):
            raise HTTPException(status_code=404, detail="资源不存在")

        allowed = False
        if len(parts) >= 4 and parts[0] == "projects":
            try:
                validate_safe_id(parts[1], label="project_id")
            except ValueError:
                raise HTTPException(status_code=404, detail="资源不存在")
            if parts[2] in ALLOWED_PROJECT_MEDIA_DIRS:
                allowed = True
        elif len(parts) == 3 and parts[0] == "brand_kits":
            try:
                validate_safe_id(parts[1], label="kit_id")
            except ValueError:
                raise HTTPException(status_code=404, detail="资源不存在")
            if parts[2].startswith(("logo.", "reference.")):
                allowed = True

        if not allowed:
            raise HTTPException(status_code=404, detail="资源不存在")

        target = (data_root / norm).resolve()
        if not is_within_dir(target, data_root) or not target.is_file():
            raise HTTPException(status_code=404, detail="资源不存在")
        ext = target.suffix.lower()
        if ext not in ALLOWED_MEDIA_SERVE_EXTS:
            raise HTTPException(status_code=404, detail="不支持的媒体文件类型")

        headers = {"X-Content-Type-Options": "nosniff"}
        if ext == ".svg":
            headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        return FileResponse(path=target, headers=headers)

    # Mount built React SPA if present
    web_dist = BASE_DIR / "web" / "dist"
    if web_dist.exists() and (web_dist / "index.html").exists():
        assets_dir = web_dist / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            norm = (full_path or "").lstrip("/")
            if norm == "api" or norm.startswith("api/") or norm == "media" or norm.startswith("media/"):
                raise HTTPException(status_code=404, detail="接口或资源不存在")
            dist_root = web_dist.resolve()
            candidate = (web_dist / norm).resolve()
            try:
                is_inside = candidate.is_relative_to(dist_root)
            except AttributeError:
                is_inside = str(candidate).startswith(str(dist_root))
            if not is_inside:
                raise HTTPException(status_code=404, detail="非法路径")
            if norm and candidate.exists() and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    return app


app = create_app()
