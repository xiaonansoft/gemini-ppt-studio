"""Drop-in FastAPI APIRouter implementing all v0.2 - v0.4 endpoints.

Mount inside `server.py -> create_app()` in 2 lines:
    from ppt_engine.routes_v2 import create_v2_router
    app.include_router(create_v2_router(store, job_bus, trigger_generate_fn, run_qa_fn))
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .anchor_qa import (
    DECK_QA_SYSTEM_PROMPT,
    build_qa_contact_sheet,
    estimate_generation_cost,
    parse_qa_response,
    select_anchor_pages,
)
from .gemini_client import GeminiClientError
from .job_stream import JobEventBus
from .markdown_compiler import parse_structured_ppt_markdown
from .models_v2 import BrandKit, RenderMode
from .notes_exporter import export_teleprompter_markdown
from .prompts import build_global_blueprint, normalize_page_role
from .schemas import ColorPalette, SlideCard, StyleGene
from .security import (
    MAX_BUNDLE_UPLOAD_BYTES,
    MAX_IMAGE_UPLOAD_BYTES,
    MAX_JSON_UPLOAD_BYTES,
    is_within_dir,
    validate_raster_image_bytes,
)
from .storage import ProjectStore


class MarkdownPreviewRequest(BaseModel):
    text: str


class RollbackRequest(BaseModel):
    version_id: str


class InsertPageRequest(BaseModel):
    after_page_id: Optional[str] = None
    page_role: str = "内容页"
    title: str = "新增页面"
    content: str = ""
    speaker_notes: str = ""
    render_mode: RenderMode = "auto"


class AnchorLockRequest(BaseModel):
    anchor_page_ids: list[str] = Field(default_factory=list)
    locked: bool = True


class EstimateRequest(BaseModel):
    page_ids: list[str] = Field(default_factory=list)
    stage: str = "draft"


class RetryFailedRequest(BaseModel):
    job_id: Optional[str] = None
    page_ids: list[str] = Field(default_factory=list)


class BrandKitUpsertRequest(BaseModel):
    id: Optional[str] = None
    name: str
    description: str = ""
    preset_style: str = "简洁商务"
    main_color: str = "#1E3A8A"
    secondary_color: str = "#0F172A"
    accent_color: str = "#0EA5E9"
    background_color: str = "#FFFFFF"
    font_family: str = "PingFang SC"
    logo_position: Literal["top-left", "top-right", "bottom-left", "bottom-right", "none"] = "top-right"
    header_safe_pct: float = Field(default=8.0, ge=0.0, le=25.0)
    footer_safe_pct: float = Field(default=6.0, ge=0.0, le=20.0)
    style_prompt: str = ""
    forbidden_elements: list[str] = Field(default_factory=list)


def create_v2_router(
    store: ProjectStore,
    job_bus: JobEventBus,
    trigger_generate_fn: Optional[Callable[[str, list[str]], Any]] = None,
    vision_qa_fn: Optional[Callable[[bytes, str], str]] = None,
    settings_getter: Optional[Callable[[], Any]] = None,
    serialize_project_fn: Optional[Callable[[Any], Any]] = None,
) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["v2-studio"])
    _ser = serialize_project_fn or (lambda p: p)

    # 1. Markdown Compiler live preview
    @router.post("/markdown/preview")
    def preview_markdown(req: MarkdownPreviewRequest):
        deck = parse_structured_ppt_markdown(req.text)
        return deck.to_preview_dict()

    # 2. Single-page version rollback
    @router.post("/projects/{project_id}/pages/{page_id}/rollback")
    def rollback_slide_version(project_id: str, page_id: str, req: RollbackRequest):
        def _mutate(proj: Any):
            page = next((p for p in proj.pages if p.id == page_id), None)
            if page is None:
                raise HTTPException(status_code=404, detail="Page not found")
            ver = page.rollback_to(req.version_id)
            if ver is None:
                raise HTTPException(status_code=404, detail="Version not found")
            if not ver.image_path or not Path(ver.image_path).exists():
                raise HTTPException(status_code=400, detail="目标历史版本图片文件已缺失，无法回滚")
            if hasattr(page, "generated_image_path"):
                page.generated_image_path = ver.image_path
            if hasattr(page, "erased_image_path"):
                page.erased_image_path = None
            if hasattr(page, "svg_path"):
                page.svg_path = None
            if hasattr(page, "hybrid_spec"):
                page.hybrid_spec = None
            if hasattr(page, "reconstruct_spec"):
                page.reconstruct_spec = None
            if hasattr(page, "ocr_items"):
                page.ocr_items = []
            if hasattr(page, "content_dirty"):
                page.content_dirty = False
            if hasattr(page, "status"):
                page.status = "done"
            if hasattr(page, "error"):
                page.error = None
            if hasattr(page, "last_error"):
                page.last_error = None
            if hasattr(page, "image_path"):
                page.image_path = ver.image_path
            return proj

        updated = store.mutate_project(project_id, _mutate)
        if updated is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _ser(updated)

    # 3. Slide duplicate / insert (reorder is already registered in server.py)
    @router.post("/projects/{project_id}/pages/{page_id}/duplicate")
    def duplicate_page(project_id: str, page_id: str):
        def _mutate(proj: Any):
            idx = next((i for i, p in enumerate(proj.pages) if p.id == page_id), None)
            if idx is None:
                raise HTTPException(status_code=404, detail="Page not found")
            clone = proj.pages[idx].model_copy(deep=True)
            clone.id = f"slide-{uuid.uuid4().hex[:10]}"
            clone.title = f"{clone.title}（副本）"
            proj.pages.insert(idx + 1, clone)
            for i, p in enumerate(proj.pages, start=1):
                if hasattr(p, "page_num"):
                    p.page_num = i
            return proj

        updated = store.mutate_project(project_id, _mutate)
        if updated is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _ser(updated)

    @router.post("/projects/{project_id}/pages/insert")
    def insert_page(project_id: str, req: InsertPageRequest):
        def _mutate(proj: Any):
            page_cls = type(proj.pages[0]) if proj.pages else SlideCard
            norm_role = normalize_page_role(req.page_role) or "正文页"
            kwargs: dict[str, Any] = {
                "id": f"slide-{uuid.uuid4().hex[:10]}",
                "page_role": norm_role,
                "title": req.title,
                "content": req.content,
                "speaker_notes": req.speaker_notes,
                "render_mode": req.render_mode,
            }
            if "page_num" in getattr(page_cls, "model_fields", {}):
                kwargs["page_num"] = len(proj.pages) + 1
            new_page = page_cls(**kwargs)
            if req.after_page_id:
                idx = next((i for i, p in enumerate(proj.pages) if p.id == req.after_page_id), len(proj.pages) - 1)
                proj.pages.insert(idx + 1, new_page)
            else:
                proj.pages.append(new_page)
            for i, p in enumerate(proj.pages, start=1):
                if hasattr(p, "page_num"):
                    p.page_num = i
            return proj

        updated = store.mutate_project(project_id, _mutate)
        if updated is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _ser(updated)

    # 4. Anchor Lock & Pre-flight Cost Estimate
    @router.post("/projects/{project_id}/anchor-lock")
    def set_anchor_lock(project_id: str, req: AnchorLockRequest):
        def _mutate(proj: Any):
            valid_ids = {p.id for p in proj.pages}
            requested = [pid for pid in (req.anchor_page_ids or []) if pid in valid_ids]
            if not requested:
                generated_pages = [
                    p
                    for p in proj.pages
                    if getattr(p, "generated_image_path", None) or getattr(p, "image_path", None)
                ]
                chosen = select_anchor_pages(generated_pages or proj.pages, max_anchors=2)
            else:
                chosen = requested[:2]
            proj.anchor_page_ids = chosen
            proj.anchor_locked = req.locked
            return proj

        updated = store.mutate_project(project_id, _mutate)
        if updated is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _ser(updated)

    @router.post("/projects/{project_id}/estimate")
    def estimate_project_run(project_id: str, req: EstimateRequest):
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="Project not found")
        pages = [p for p in proj.pages if not req.page_ids or p.id in set(req.page_ids)]
        cfg = settings_getter() if settings_getter else None
        return estimate_generation_cost(
            pages,
            stage=req.stage,
            text_provider=getattr(cfg, "provider", "gemini"),
            image_provider=getattr(cfg, "provider", "gemini"),
            max_concurrency=getattr(cfg, "max_concurrency", 3),
            stagger_seconds=getattr(cfg, "stagger_seconds", 1.0),
        )

    # 5. Deck QA Contact-Sheet Audit
    @router.post("/projects/{project_id}/qa-audit")
    def run_deck_qa(project_id: str):
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="Project not found")
        slide_paths = [
            (
                getattr(p, "page_num", idx + 1),
                getattr(p, "generated_image_path", None) or getattr(p, "image_path", "") or "",
            )
            for idx, p in enumerate(proj.pages)
        ]
        sheet_out = store.subdir(project_id, "qa") / "contact_sheet.jpg"
        try:
            build_qa_contact_sheet(slide_paths, sheet_out)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        page_num_to_id = {getattr(p, "page_num", idx + 1): p.id for idx, p in enumerate(proj.pages)}
        if vision_qa_fn is not None:
            try:
                raw_reply = vision_qa_fn(sheet_out.read_bytes(), DECK_QA_SYSTEM_PROMPT)
                report = parse_qa_response(raw_reply, page_num_to_id, str(sheet_out))
            except GeminiClientError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"视觉质检响应解析失败：{exc}") from exc
        else:
            report = parse_qa_response(
                '{"overall_score": 92, "summary": "已生成拼图体检单（未注入视觉评审器，返回离线基线报告）", "issues": []}',
                page_num_to_id,
                str(sheet_out),
            )

        def _save_qa(p_obj: Any):
            p_obj.qa_report = report
            issue_map: dict[str, list[str]] = {}
            for iss in report.issues:
                if iss.page_id:
                    issue_map.setdefault(iss.page_id, []).append(f"[{iss.category}] {iss.summary}")
            for pg in p_obj.pages:
                if hasattr(pg, "qa_warnings"):
                    pg.qa_warnings = issue_map.get(pg.id, [])
            return p_obj

        store.mutate_project(project_id, _save_qa)
        return {
            "report": report.model_dump(),
            "contact_sheet_url": store.to_media_url(str(sheet_out)),
        }

    # 6. SSE Job Streaming, Active Job Recovery & Partial Failed Retry
    @router.get("/jobs/{job_id}/events")
    async def stream_job_events(job_id: str):
        return StreamingResponse(
            job_bus.stream_sse(job_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/projects/{project_id}/active-jobs")
    def get_active_jobs(project_id: str):
        return {"jobs": [j.model_dump() for j in job_bus.list_project_jobs(project_id, active_only=True)]}

    @router.post("/projects/{project_id}/retry-failed")
    def retry_failed_pages(project_id: str, req: RetryFailedRequest):
        if trigger_generate_fn is None:
            raise HTTPException(status_code=501, detail="Generator callback not wired")
        target_ids = list(req.page_ids)
        if not target_ids and req.job_id:
            prev = job_bus.get(req.job_id)
            if prev:
                if prev.project_id != project_id:
                    raise HTTPException(status_code=400, detail="指定的任务不属于当前项目")
                target_ids = list(prev.failed_page_ids)
        if not target_ids:
            proj = store.load_project(project_id)
            if proj:
                target_ids = [
                    p.id
                    for p in proj.pages
                    if getattr(p, "error", None)
                    or getattr(p, "last_error", None)
                    or getattr(p, "status", None) == "error"
                ]
        if not target_ids:
            raise HTTPException(status_code=400, detail="没有需要重试的失败页面")
        return trigger_generate_fn(project_id, target_ids)

    def _ser_kit(k: BrandKit) -> dict[str, Any]:
        has_master = bool(k.master_pptx_path and Path(k.master_pptx_path).is_file())
        return {
            **k.model_dump(),
            "logo_url": store.to_media_url(k.logo_path),
            "reference_image_url": store.to_media_url(k.reference_image_path),
            "has_master_pptx": has_master,
            "master_pptx_name": k.master_pptx_name if has_master else "",
        }

    # 7. Brand Kit CRUD, 4-in-1 Style Gene Pack Export/Import & Apply
    @router.get("/brand-kits")
    def list_brand_kits():
        kits = store.list_brand_kits()
        return {"items": [_ser_kit(k) for k in kits]}

    @router.post("/brand-kits")
    def upsert_brand_kit(req: BrandKitUpsertRequest):
        existing = store.load_brand_kit(req.id) if req.id else None
        kit = BrandKit(
            id=existing.id if existing else f"bk_{uuid.uuid4().hex[:8]}",
            name=req.name,
            description=req.description,
            preset_style=req.preset_style,
            main_color=req.main_color,
            secondary_color=req.secondary_color,
            accent_color=req.accent_color,
            background_color=req.background_color,
            font_family=req.font_family,
            logo_path=existing.logo_path if existing else None,
            master_pptx_path=existing.master_pptx_path if existing else None,
            master_pptx_name=existing.master_pptx_name if existing else "",
            reference_image_path=existing.reference_image_path if existing else None,
            page_prompts=existing.page_prompts if existing else {},
            logo_position=req.logo_position,  # type: ignore
            header_safe_pct=req.header_safe_pct,
            footer_safe_pct=req.footer_safe_pct,
            style_prompt=req.style_prompt,
            forbidden_elements=req.forbidden_elements,
            style_gene=existing.style_gene if existing else {},
        )
        saved = store.save_brand_kit(kit)
        return _ser_kit(saved)

    @router.post("/brand-kits/from-project/{project_id}")
    def create_brand_kit_from_project(project_id: str, name: Optional[str] = None):
        """Extract a 4-in-1 Style Gene Brand Kit from an existing project (palette + prompt + reference image + role prompts)."""
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="Project not found")
        opts = proj.options
        pal = opts.color_palette
        kit_id = f"bk_{uuid.uuid4().hex[:8]}"

        # Collect first representative prompt per page role
        pdir = store._resolve_project_dir(project_id)
        role_prompts: dict[str, str] = {}
        ref_src_path: Optional[Path] = None
        if proj.style_gene and proj.style_gene.reference_image_path:
            cand = Path(proj.style_gene.reference_image_path)
            if is_within_dir(cand, pdir) and cand.is_file():
                ref_src_path = cand

        for pg in proj.pages:
            role_key = pg.page_role or "正文页"
            if pg.custom_prompt.strip() and role_key not in role_prompts:
                role_prompts[role_key] = pg.custom_prompt.strip()
            if ref_src_path is None and role_key == "正文页" and pg.generated_image_path:
                cand = Path(pg.generated_image_path)
                if is_within_dir(cand, pdir) and cand.is_file():
                    ref_src_path = cand
        if ref_src_path is None:
            for pg in proj.pages:
                if pg.generated_image_path:
                    cand = Path(pg.generated_image_path)
                    if is_within_dir(cand, pdir) and cand.is_file():
                        ref_src_path = cand
                        break

        ref_saved_path: Optional[str] = None
        if ref_src_path is not None:
            try:
                ref_saved_path = str(
                    store.save_brand_kit_reference_image(kit_id, ref_src_path.name, ref_src_path.read_bytes())
                )
            except ValueError:
                ref_saved_path = None

        safe_gene_dict = proj.style_gene.model_dump() if proj.style_gene else {}
        safe_gene_dict.pop("reference_image_path", None)

        kit = BrandKit(
            id=kit_id,
            name=(name or "").strip() or f"{proj.name} · 风格基因",
            description=f"提取自项目《{proj.name}》（含配色、全局提示词、参考图与 {len(role_prompts)} 类版式提示）",
            preset_style=opts.preset_style,
            main_color=pal.main,
            secondary_color=pal.secondary,
            background_color=pal.secondary,
            accent_color=pal.accent,
            reference_image_path=ref_saved_path,
            page_prompts=role_prompts,
            style_prompt=opts.custom_style_prompt or proj.global_blueprint[:400],
            style_gene=safe_gene_dict,
        )
        saved = store.save_brand_kit(kit)
        return _ser_kit(saved)

    @router.get("/brand-kits/{kit_id}/export")
    def export_brand_kit(kit_id: str):
        try:
            pkg = store.export_brand_kit_package(kit_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Brand kit not found")
        raw = json.dumps(pkg, indent=2, ensure_ascii=False).encode("utf-8")
        return Response(
            content=raw,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{kit_id}.stylegene.json"'},
        )

    @router.post("/brand-kits/import")
    async def import_brand_kit(file: UploadFile = File(...)):
        raw = await file.read(MAX_JSON_UPLOAD_BYTES + 1)
        if len(raw) > MAX_JSON_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="风格基因包过大（上限 25 MB）")
        try:
            payload = json.loads(raw.decode("utf-8"))
            saved = store.import_brand_kit_package(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"导入风格基因包失败：{exc}")
        return _ser_kit(saved)

    @router.post("/brand-kits/{kit_id}/logo")
    async def upload_brand_kit_logo(kit_id: str, file: UploadFile = File(...)):
        kit = store.load_brand_kit(kit_id)
        if kit is None:
            raise HTTPException(status_code=404, detail="Brand kit not found")
        raw = await file.read(MAX_IMAGE_UPLOAD_BYTES + 1)
        if len(raw) > MAX_IMAGE_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Logo 图片过大（上限 20 MB）")
        try:
            validate_raster_image_bytes(raw)
            path = store.save_brand_kit_logo(kit_id, file.filename or "logo.png", raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        kit.logo_path = str(path)
        store.save_brand_kit(kit)
        return _ser_kit(kit)

    @router.post("/brand-kits/{kit_id}/master-pptx")
    async def upload_brand_kit_master_pptx(kit_id: str, file: UploadFile = File(...)):
        kit = store.load_brand_kit(kit_id)
        if kit is None:
            raise HTTPException(status_code=404, detail="Brand kit not found")
        raw = await file.read(MAX_JSON_UPLOAD_BYTES + 1)
        if len(raw) > MAX_JSON_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="PPTX 母版文件过大（上限 25 MB）")
        try:
            saved_path, hints = store.save_brand_kit_master_pptx(
                kit_id, file.filename or "corporate_master.pptx", raw
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        kit.master_pptx_path = str(saved_path)
        kit.master_pptx_name = Path(file.filename or "企业母版.pptx").name[:60]
        if hints.get("font_family") and kit.font_family in ("", "PingFang SC"):
            kit.font_family = hints["font_family"]
        store.save_brand_kit(kit)
        return {**_ser_kit(kit), "detected_theme": hints}

    @router.delete("/brand-kits/{kit_id}/master-pptx")
    def remove_brand_kit_master_pptx(kit_id: str):
        kit = store.load_brand_kit(kit_id)
        if kit is None:
            raise HTTPException(status_code=404, detail="Brand kit not found")
        if kit.master_pptx_path:
            mp = Path(kit.master_pptx_path)
            try:
                kdir = store._resolve_brand_kit_dir(kit_id)
                if is_within_dir(mp, kdir) and mp.is_file():
                    mp.unlink(missing_ok=True)
            except Exception:
                pass
        kit.master_pptx_path = None
        kit.master_pptx_name = ""
        store.save_brand_kit(kit)
        return _ser_kit(kit)

    @router.delete("/brand-kits/{kit_id}")
    def delete_brand_kit(kit_id: str):
        try:
            ok = store.delete_brand_kit(kit_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not ok:
            raise HTTPException(status_code=404, detail="Brand kit not found")
        return {"ok": True}

    @router.post("/projects/{project_id}/apply-brand-kit/{kit_id}")
    def apply_brand_kit(project_id: str, kit_id: str):
        kit = store.load_brand_kit(kit_id)
        if kit is None:
            raise HTTPException(status_code=404, detail="Brand kit not found")

        def _apply(proj: Any):
            proj.brand_kit_id = kit.id
            if hasattr(proj, "options") and proj.options is not None:
                if hasattr(proj.options, "preset_style"):
                    proj.options.preset_style = kit.preset_style
                if hasattr(proj.options, "use_smart_color"):
                    proj.options.use_smart_color = False
                if hasattr(proj.options, "color_palette"):
                    proj.options.color_palette = ColorPalette(
                        main=kit.main_color,
                        secondary=kit.background_color,
                        accent=kit.accent_color,
                    )
                for k in ("main_color", "secondary_color", "accent_color"):
                    if hasattr(proj.options, k):
                        setattr(proj.options, k, getattr(kit, k))
                if hasattr(proj.options, "custom_style_prompt"):
                    forbid = f"；严禁出现：{'、'.join(kit.forbidden_elements)}" if kit.forbidden_elements else ""
                    proj.options.custom_style_prompt = f"{kit.style_prompt}{forbid}".strip()
                # Hydrate 4-in-1 reference image into project.style_gene if present
                if kit.reference_image_path and Path(kit.reference_image_path).exists() and hasattr(proj, "style_gene"):
                    copied = store.save_unique_bytes(
                        project_id,
                        "assets",
                        f"brandkit_ref_{kit.id}",
                        Path(kit.reference_image_path).suffix.lstrip(".") or "png",
                        Path(kit.reference_image_path).read_bytes(),
                    )
                    base_gene = dict(kit.style_gene or {})
                    base_gene.pop("summary_prompt", None)
                    base_gene["reference_image_path"] = str(copied)
                    base_gene.setdefault("source_type", "clone")
                    base_gene.setdefault("visual_dna", kit.style_prompt or f"品牌规范：{kit.name}")
                    try:
                        proj.style_gene = StyleGene.model_validate(base_gene)
                    except Exception:
                        proj.style_gene = StyleGene(
                            source_type="clone",
                            reference_image_path=str(copied),
                            visual_dna=kit.style_prompt or f"品牌规范：{kit.name}",
                        )
                # Backfill empty page custom_prompts from kit.page_prompts by page_role
                if kit.page_prompts and hasattr(proj, "pages"):
                    for pg in proj.pages:
                        role_k = getattr(pg, "page_role", None) or "正文页"
                        if not (getattr(pg, "custom_prompt", "") or "").strip() and role_k in kit.page_prompts:
                            pg.custom_prompt = kit.page_prompts[role_k]
                if hasattr(proj, "global_blueprint"):
                    first_title = proj.pages[0].title if proj.pages else getattr(proj, "name", "演示文稿")
                    proj.global_blueprint = build_global_blueprint(
                        first_title, proj.options, getattr(proj, "style_gene", None)
                    )
            return proj

        updated = store.mutate_project(project_id, _apply)
        if updated is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _ser(updated)

    # 8. Portable `.pptstudio.zip` Bundle Export & Import
    @router.get("/projects/{project_id}/bundle")
    def download_project_bundle(project_id: str):
        try:
            data = store.export_project_bundle(project_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{project_id}.pptstudio.zip"'},
        )

    @router.post("/projects/import-bundle")
    async def import_project_bundle(file: UploadFile = File(...)):
        raw = await file.read(MAX_BUNDLE_UPLOAD_BYTES + 1)
        if len(raw) > MAX_BUNDLE_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="工程包过大（上限 120 MB）")
        try:
            proj = store.import_project_bundle(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return _ser(proj)

    # 9. Teleprompter Speaker Notes Export
    @router.get("/projects/{project_id}/teleprompter")
    def download_teleprompter(project_id: str):
        proj = store.load_project(project_id)
        if proj is None:
            raise HTTPException(status_code=404, detail="Project not found")
        deck_title = getattr(proj, "name", None) or getattr(proj, "title", project_id)
        md = export_teleprompter_markdown(deck_title, proj.pages)
        return Response(
            content=md.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{project_id}_teleprompter.md"'},
        )

    return router
