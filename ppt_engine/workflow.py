"""High-level orchestration engine implementing all 5 creation workflows, studio editing, and editable PPTX export."""

from __future__ import annotations

import logging
import random
import io
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Literal, Optional, Sequence

from PIL import Image

from .ark_client import VolcengineArkService
from .config import EngineSettings
from .reconstruct import (
    build_text_free_canvas,
    compose_background as reconstruct_compose_background,
    export_reconstructed_pptx,
    reconstruct_slide_from_image,
)
from .export_pptx import (
    erase_slide_text,
    export_editable_pptx,
    export_image_pptx,
    export_pdf,
    extract_slide_ocr,
    inject_brand_logo_to_pptx,
    slide_dimensions_inches,
)
from .gemini_client import GeminiService
from .hybrid_composer import generate_hybrid_layered_slide
from .markdown_compiler import parse_structured_ppt_markdown as parse_structured_ppt_markdown_v2
from .notes_exporter import export_teleprompter_markdown, inject_speaker_notes_to_pptx
from .native_restyle import (
    audit_native_pptx,
    build_native_svg_prompt,
    export_native_restyle_pptx,
    infer_layout_tag,
)
from .poster_layer import (
    audit_poster_layer_pptx,
    export_poster_layer_pptx,
)
from .render_router import resolve_render_mode
from .image_ops import (
    check_image_integrity,
    composite_hard_mask_zero_drift,
    crop_style_reference_region,
    crop_visual_assets,
    detect_slide_border_bg_hex,
    extract_palette_local,
    infer_background_tone,
    make_palette_swatch_png,
    refine_ocr_items_from_pixels,
    resize_for_vision,
    restore_photos_lossless,
)
from .parsers import (
    chunk_text_lossless,
    docx_to_markdown,
    pdf_to_reference_strip,
    pdf_to_slide_images,
)
from .prompts import (
    ART_DIRECTOR_STYLE_DNA_PROMPT,
    COLOR_EXTRACTION_PROMPT,
    EXTRACT_BG_PROMPT,
    SLIDE_OPTIMIZE_MERGED_PROMPT,
    STYLE_REFERENCE_REGIONS_PROMPT,
    build_global_blueprint,
    build_hard_mask_refine_prompt,
    build_outline_prompt,
    build_photo_restore_locate_prompt,
    build_recolor_prompt,
    build_section_divider_reuse_prompt,
    build_slide_generation_prompt,
    build_text_replace_prompt,
    build_text_split_prompt,
    classify_page_role,
    clean_toc_content,
    infer_slide_layer_plan,
    normalize_page_role,
)
from .schemas import (
    ColorPalette,
    ColorPaletteResponseSchema,
    DeckOptions,
    OCRTextItem,
    OutlineResponseSchema,
    PageRole,
    PhotoPlacementResponseSchema,
    Project,
    RenderMode,
    SlideCard,
    SlideLayerPlan,
    SlideOptimizeMergedSchema,
    StyleGene,
    StyleRegion,
    StyleRegionsResponseSchema,
    TextSplitResponseSchema,
    VisualAsset,
)
from .security import is_within_dir, validate_safe_id
from .storage import ProjectStore

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[str, int, int], None]


def is_slide_exportable(slide: SlideCard, mode: str, id_set: Optional[set[str]] = None) -> bool:
    """Single source of truth for whether a slide can be exported under `mode`."""
    if id_set is not None and slide.id not in id_set:
        return False
    has_img = bool(slide.generated_image_path and Path(slide.generated_image_path).exists())
    if mode in ("poster_layer_pptx", "image_pptx", "pdf"):
        return has_img
    if mode == "native_restyle_pptx":
        return bool(
            has_img
            or (slide.title or "").strip()
            or (slide.content or "").strip()
            or (slide.native_svg_path and Path(slide.native_svg_path).exists())
        )
    if mode == "template_pptx":
        return bool(
            slide.template_spec
            or (slide.title or "").strip()
            or (slide.content or "").strip()
        )
    if mode == "reconstruct_pptx":
        return bool(has_img or slide.reconstruct_spec)
    if mode in ("editable_pptx", "native_layered_pptx", "delivery_pack"):
        if has_img or slide.hybrid_spec:
            return True
        if slide.svg_path and Path(slide.svg_path).exists():
            return True
        return False
    return has_img


class _TrialStoreProxy:
    """Redirects all artifact writes for a trial draft into `projects/<id>/trial/<trial_id>/`."""

    def __init__(self, base_store: ProjectStore, project_id: str, trial_id: str) -> None:
        self._base = base_store
        self._project_id = project_id
        self._trial_id = trial_id

    def _trial_root(self) -> Path:
        root = self._base.subdir(self._project_id, "trial") / self._trial_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    def subdir(self, project_id: str, name: str) -> Path:
        target = self._trial_root() / name
        target.mkdir(parents=True, exist_ok=True)
        return target

    def save_unique_bytes(self, project_id: str, category: str, prefix: str, ext: str, data: bytes) -> Path:
        safe_ext = (ext or "bin").lstrip(".").lower()
        target_dir = self.subdir(project_id, category)
        stamp = int(time.time() * 1000)
        suffix = uuid.uuid4().hex[:6]
        out = target_dir / f"{prefix}_{stamp}_{suffix}.{safe_ext}"
        out.write_bytes(data)
        return out

    def load_brand_kit(self, kit_id: str):
        return self._base.load_brand_kit(kit_id)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._base, item)


def create_ai_service(settings: EngineSettings) -> Any:
    """Instantiate the active multimodal AI service (`gemini` or `volcengine`)."""
    if settings.provider == "volcengine":
        return VolcengineArkService(settings)
    return GeminiService(settings)


class PPTWorkflowEngine:
    """Standalone Python engine usable from CLI, AI Agents, or FastAPI backend."""

    def __init__(
        self,
        settings: EngineSettings,
        store: Optional[ProjectStore] = None,
        gemini: Optional[Any] = None,
    ) -> None:
        self.settings = settings
        self.store = store or ProjectStore(settings.data_dir)
        self.gemini = gemini or create_ai_service(settings)

    # -----------------------------------------------------------------------
    # 1. Create from Theme Outline
    # -----------------------------------------------------------------------

    def create_from_outline(
        self,
        theme: str,
        *,
        page_count: int = 10,
        requirements: str = "",
        options: Optional[DeckOptions] = None,
        style_gene: Optional[StyleGene] = None,
        project_id: Optional[str] = None,
    ) -> Project:
        opts = (options or DeckOptions()).model_copy(deep=True)
        if opts.prompt_skill_id:
            from .skill_registry import get_prompt_skill

            active_skill = get_prompt_skill(opts.prompt_skill_id)
            if active_skill is not None:
                opts.prompt_skill_id = active_skill.id
                if opts.preset_style in ("", "智能匹配"):
                    opts.preset_style = active_skill.preset_style
                if opts.use_smart_color:
                    opts.use_smart_color = False
                    opts.color_palette = active_skill.palette.model_copy(deep=True)
        prompt = build_outline_prompt(
            theme=theme,
            page_count=max(2, min(40, page_count)),
            requirements=requirements,
            language=opts.language,
            skill_id=opts.prompt_skill_id,
        )
        resp = self.gemini.generate_structured(
            prompt,
            OutlineResponseSchema,
            model=self.settings.text_model,
            temperature=0.5,
            use_search=opts.use_google_search,
        )
        if not resp.slides:
            raise RuntimeError("AI 未能生成有效的 PPT 大纲页面。")

        total = len(resp.slides)
        pages: list[SlideCard] = []
        for idx, item in enumerate(resp.slides):
            role = item.page_role or classify_page_role(item.title, item.content, idx, total)
            content = clean_toc_content(item.content) if role == "目录页" else item.content.strip()
            c_prompt = (item.custom_prompt or "").strip()
            fallback_plan = infer_slide_layer_plan(
                title=item.title, content=content, custom_prompt=c_prompt, page_role=role
            )
            plan = SlideLayerPlan(
                recommended_mode=item.recommended_mode or fallback_plan.recommended_mode,
                layer_summary=(item.layer_summary or "").strip() or fallback_plan.layer_summary,
                illustration_placement=(
                    item.illustration_placement
                    if item.illustration_placement != "none"
                    else fallback_plan.illustration_placement
                ),
                transparent_asset_prompt=(item.transparent_asset_prompt or "").strip()
                or fallback_plan.transparent_asset_prompt,
                native_components=item.native_components or fallback_plan.native_components,
            )
            pages.append(
                SlideCard(
                    type="text",
                    page_role=role,
                    layer_plan=plan,
                    title=item.title.strip() or f"第 {idx + 1} 页",
                    content=content,
                    custom_prompt=c_prompt,
                )
            )

        proj_name = pages[0].title if pages and pages[0].title else theme.strip()[:30]
        project = self._upsert_project(
            project_id=project_id,
            name=proj_name,
            pages=pages,
            options=opts,
            style_gene=style_gene,
        )
        return self.store.save_project(project)

    # -----------------------------------------------------------------------
    # 2. Lossless Long-Text / Markdown / Word (.docx) Split
    # -----------------------------------------------------------------------

    def create_from_text_or_word(
        self,
        *,
        text: Optional[str] = None,
        docx_bytes: Optional[bytes] = None,
        project_name: Optional[str] = None,
        options: Optional[DeckOptions] = None,
        style_gene: Optional[StyleGene] = None,
        project_id: Optional[str] = None,
    ) -> Project:
        opts = (options or DeckOptions()).model_copy(deep=True)
        raw_md = docx_to_markdown(docx_bytes) if docx_bytes is not None else (text or "").strip()
        if not raw_md:
            raise ValueError("请输入文本内容或上传有效 .docx 文档。")

        parsed_v2 = parse_structured_ppt_markdown_v2(raw_md)
        meta = dict(parsed_v2.meta)
        raw_skill_id = meta.get("skill") or meta.get("prompt_skill") or opts.prompt_skill_id
        if raw_skill_id:
            from .skill_registry import get_prompt_skill

            matched_skill = get_prompt_skill(raw_skill_id)
            if matched_skill is not None:
                opts.prompt_skill_id = matched_skill.id
                if not meta.get("preset_style") and opts.preset_style in ("", "智能匹配"):
                    opts.preset_style = matched_skill.preset_style
                if not any(meta.get(k) for k in ("main_color", "secondary_color", "accent_color")) and opts.use_smart_color:
                    opts.use_smart_color = False
                    opts.color_palette = matched_skill.palette.model_copy(deep=True)
        if meta.get("preset_style"):
            opts.preset_style = meta["preset_style"]
        if meta.get("aspect_ratio") in ("16:9", "4:3", "1:1", "9:16", "3:4", "21:9"):
            opts.aspect_ratio = meta["aspect_ratio"]  # type: ignore[assignment]
        if meta.get("image_size") in ("1K", "2K", "4K"):
            opts.image_size = meta["image_size"]  # type: ignore[assignment]
        if meta.get("custom_style_prompt"):
            opts.custom_style_prompt = meta["custom_style_prompt"]
        if any(meta.get(k) for k in ("main_color", "secondary_color", "accent_color")):
            base_pal = opts.color_palette or ColorPalette()
            opts.use_smart_color = False
            opts.color_palette = ColorPalette(
                main=meta.get("main_color", base_pal.main),
                secondary=meta.get("secondary_color", base_pal.secondary),
                accent=meta.get("accent_color", base_pal.accent),
            )

        # Fast-path: deterministic 1-to-1 parsing for structured PPT Prompt Markdown (`## 【P1｜封面页】 ...`)
        if len(parsed_v2.slides) >= 2:
            final_pages: list[SlideCard] = []
            total = len(parsed_v2.slides)
            for idx, sp in enumerate(parsed_v2.slides):
                role = (
                    normalize_page_role(sp.page_role) or classify_page_role(sp.title, sp.content, idx, total)
                    if sp.page_role
                    else classify_page_role(sp.title, sp.content, idx, total)
                )
                content_val = clean_toc_content(sp.content) if role == "目录页" else sp.content
                plan = infer_slide_layer_plan(
                    title=sp.title,
                    content=content_val,
                    custom_prompt=sp.custom_prompt,
                    page_role=role,
                    explicit_mode=sp.render_mode if sp.render_mode != "auto" else None,
                    explicit_transparent_prompt=sp.transparent_asset_prompt,
                )
                rm: RenderMode = (
                    sp.render_mode  # type: ignore[assignment]
                    if sp.render_mode in ("auto", "vector_svg", "hybrid_layered", "raster_editable")
                    else "auto"
                )
                final_pages.append(
                    SlideCard(
                        type="text",
                        page_role=role,
                        render_mode=rm,
                        resolved_render_mode=sp.resolved_render_mode,
                        render_mode_reason=sp.render_mode_reason,
                        speaker_notes=sp.speaker_notes,
                        layer_plan=plan,
                        title=sp.title,
                        content=content_val,
                        custom_prompt=sp.custom_prompt,
                    )
                )
            name = project_name or meta.get("title") or final_pages[0].title or "导入文稿 PPT"
            project = self._upsert_project(
                project_id=project_id,
                name=name[:40],
                pages=final_pages,
                options=opts,
                style_gene=style_gene,
            )
            return self.store.save_project(project)

        effective_md = parsed_v2.cleaned_body or raw_md
        chunks = chunk_text_lossless(effective_md, max_chars=6000)
        raw_slides = []
        for idx, chunk in enumerate(chunks):
            prompt = build_text_split_prompt(chunk, idx, len(chunks), skill_id=opts.prompt_skill_id)
            resp = self.gemini.generate_structured(
                prompt,
                TextSplitResponseSchema,
                model=self.settings.text_model,
                temperature=0.1,
            )
            raw_slides.extend(resp.slides)

        if not raw_slides:
            raise RuntimeError("长文本拆分未返回有效页面。")

        has_toc = False
        chapter_titles: list[str] = []
        cover_card: Optional[SlideCard] = None
        body_cards: list[SlideCard] = []

        for item in raw_slides:
            title = (item.title or "").strip()
            content = (item.content or "").strip()
            if not title and not content:
                continue
            if re.search(r"目录|大纲|架构|导航|概览|议程|Agenda|Overview|Contents", title, re.I) or re.match(
                r"^目录", content
            ):
                has_toc = True
            if item.level == 1 and title:
                cleaned_ch = re.sub(r"\s*[(（](?:\d+|续|上|中|下)[)）]\s*$", "", title).strip()
                if cleaned_ch and cleaned_ch not in chapter_titles:
                    chapter_titles.append(cleaned_ch)

            card = SlideCard(
                type="text",
                title=title or "正文",
                content=content,
                custom_prompt=(item.suggestions or "").strip(),
            )
            if item.level == 0 and cover_card is None:
                card.page_role = "封面页"
                cover_card = card
            else:
                if item.level == 1 and len(content) <= 80:
                    card.page_role = "章节过渡页"
                body_cards.append(card)

            fb_plan = infer_slide_layer_plan(
                title=card.title, content=card.content, custom_prompt=card.custom_prompt, page_role=card.page_role
            )
            card.layer_plan = SlideLayerPlan(
                recommended_mode=item.recommended_mode or fb_plan.recommended_mode,
                layer_summary=(item.layer_summary or "").strip() or fb_plan.layer_summary,
                illustration_placement=(
                    item.illustration_placement
                    if item.illustration_placement != "none"
                    else fb_plan.illustration_placement
                ),
                transparent_asset_prompt=(item.transparent_asset_prompt or "").strip()
                or fb_plan.transparent_asset_prompt,
                native_components=item.native_components or fb_plan.native_components,
            )

        final_pages: list[SlideCard] = []
        if cover_card is not None:
            final_pages.append(cover_card)
        if chapter_titles and not has_toc:
            final_pages.append(
                SlideCard(
                    type="text",
                    page_role="目录页",
                    title="目录",
                    content="\n".join(chapter_titles),
                )
            )
        final_pages.extend(body_cards)

        total = len(final_pages)
        for idx, p in enumerate(final_pages):
            if p.page_role is None:
                p.page_role = classify_page_role(p.title, p.content, idx, total)
            if p.layer_plan is None:
                p.layer_plan = infer_slide_layer_plan(
                    title=p.title, content=p.content, custom_prompt=p.custom_prompt, page_role=p.page_role
                )

        name = project_name or (final_pages[0].title if final_pages else "导入文稿 PPT")
        project = self._upsert_project(
            project_id=project_id,
            name=name[:40],
            pages=final_pages,
            options=opts,
            style_gene=style_gene,
        )
        return self.store.save_project(project)

    # -----------------------------------------------------------------------
    # 3. PDF / Slide Screenshot Import for 2-Pass Beautification
    # -----------------------------------------------------------------------

    def create_from_pdf_or_images(
        self,
        *,
        pdf_bytes: Optional[bytes] = None,
        image_files: Optional[Sequence[tuple[str, bytes]]] = None,
        project_name: str = "PPT原稿美化项目",
        options: Optional[DeckOptions] = None,
        style_gene: Optional[StyleGene] = None,
        project_id: Optional[str] = None,
    ) -> Project:
        opts = options or DeckOptions()
        project = self._upsert_project(
            project_id=project_id,
            name=project_name,
            pages=[],
            options=opts,
            style_gene=style_gene,
        )
        src_dir = self.store.subdir(project.id, "sources")
        new_cards: list[SlideCard] = []

        if pdf_bytes is not None:
            img_paths = pdf_to_slide_images(pdf_bytes, src_dir)
            for idx, p in enumerate(img_paths):
                role: PageRole = "封面页" if idx == 0 else ("结束页" if idx == len(img_paths) - 1 and len(img_paths) > 2 else "正文页")
                new_cards.append(
                    SlideCard(
                        type="image",
                        page_role=role,
                        title=f"原稿第 {idx + 1} 页",
                        source_image_path=str(p),
                    )
                )

        for idx, (fname, raw) in enumerate(image_files or []):
            ext = Path(fname).suffix.lstrip(".") or "png"
            saved = self.store.save_unique_bytes(project.id, "sources", f"upload_{idx + 1:02d}", ext, raw)
            new_cards.append(
                SlideCard(
                    type="image",
                    page_role="正文页",
                    title=Path(fname).stem or f"原稿截图 {idx + 1}",
                    source_image_path=str(saved),
                )
            )

        if not new_cards:
            raise ValueError("请上传 PDF 文件或至少一张原稿截图。")
        project.pages.extend(new_cards)

        # Auto-lock canvas background color & brand palette from original body slide so dark embedded UI
        # screenshots never flip a white-background deck into a dark-navy background!
        if options is None or options.use_smart_color:
            sample_card = new_cards[min(1, len(new_cards) - 1)]
            if sample_card.source_image_path and Path(sample_card.source_image_path).exists():
                try:
                    sample_raw = Path(sample_card.source_image_path).read_bytes()
                    border_hex, is_dark_bg = detect_slide_border_bg_hex(sample_raw)
                    pal = extract_palette_local(sample_raw)
                    pal.secondary = border_hex if is_dark_bg else "#FFFFFF"
                    project.options.color_palette = pal
                    project.options.use_smart_color = False
                    project.global_blueprint = build_global_blueprint(
                        project.name, project.options, project.style_gene
                    )
                except Exception as exc:
                    logger.warning("Auto-palette lock from PDF/image failed: %s", exc)

        return self.store.save_project(project)

    # -----------------------------------------------------------------------
    # 4. Style Reference / Clone Analysis (Image or PDF -> StyleGene)
    # -----------------------------------------------------------------------

    def analyze_style_reference(
        self,
        project_id: str,
        *,
        file_bytes: bytes,
        filename: str = "reference.png",
        source_type: Literal["upload", "clone"] = "clone",
    ) -> StyleGene:
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")

        is_pdf = filename.lower().endswith(".pdf") or file_bytes.startswith(b"%PDF")
        strip_bytes = pdf_to_reference_strip(file_bytes) if is_pdf else file_bytes
        saved_ref = self.store.save_unique_bytes(project.id, "sources", "style_ref", "jpg", strip_bytes)
        vision_img = resize_for_vision(strip_bytes, max_side=1400, quality=88)

        # Run region detection, palette extraction, and art director DNA in parallel
        regions: list[StyleRegion] = []
        bg_tone: Optional[Literal["dark", "light", "mixed"]] = None
        palette: Optional[ColorPalette] = None
        visual_dna = ""

        def _detect_regions():
            return self.gemini.generate_structured(
                STYLE_REFERENCE_REGIONS_PROMPT,
                StyleRegionsResponseSchema,
                labeled_images=[("Reference PPT image(s):", vision_img)],
                model=self.settings.vision_model,
                temperature=0.1,
            )

        def _extract_palette():
            return self.gemini.generate_structured(
                COLOR_EXTRACTION_PROMPT,
                ColorPaletteResponseSchema,
                labeled_images=[("Reference PPT image(s):", vision_img)],
                model=self.settings.vision_model,
                temperature=0.1,
            )

        def _extract_dna():
            return self.gemini.generate_text(
                ART_DIRECTOR_STYLE_DNA_PROMPT,
                labeled_images=[("Reference PPT image(s):", vision_img)],
                model=self.settings.text_model,
                temperature=0.35,
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_reg = pool.submit(_detect_regions)
            f_pal = pool.submit(_extract_palette)
            f_dna = pool.submit(_extract_dna)

            try:
                reg_resp = f_reg.result()
                bg_tone = reg_resp.background_tone
                for r in reg_resp.regions[:12]:
                    role = normalize_page_role(r.role)
                    if not role:
                        continue
                    x = max(0, min(1000, int(r.x)))
                    y = max(0, min(1000, int(r.y)))
                    w = max(1, min(1000 - x, int(r.width)))
                    h = max(1, min(1000 - y, int(r.height)))
                    if w >= 60 and h >= 60:
                        regions.append(
                            StyleRegion(
                                role=role,
                                x=x,
                                y=y,
                                width=w,
                                height=h,
                                confidence=max(0.0, min(1.0, float(r.confidence))),
                            )
                        )
            except Exception as exc:
                logger.warning("Style region detection failed: %s", exc)

            try:
                pal_resp = f_pal.result()
                palette = ColorPalette(
                    main=pal_resp.main,
                    secondary=pal_resp.secondary,
                    accent=pal_resp.accent,
                )
            except Exception as exc:
                logger.warning("AI color extraction failed, using local fallback: %s", exc)
                palette = extract_palette_local(strip_bytes)

            try:
                visual_dna = f_dna.result()
            except Exception as exc:
                logger.warning("Visual DNA extraction failed: %s", exc)

        if bg_tone is None and palette is not None:
            inferred = infer_background_tone(palette)
            bg_tone = inferred if inferred in ("dark", "light") else "light"

        gene = StyleGene(
            name=Path(filename).stem or "参考风格基因",
            source_type=source_type,
            background_tone=bg_tone,
            palette=palette,
            visual_dna=visual_dna,
            reference_image_path=str(saved_ref),
            regions=regions,
        )
        def _apply_gene(latest: Project) -> Project:
            latest.style_gene = gene
            if palette is not None:
                latest.options.color_palette = palette
                latest.options.use_smart_color = False
            latest.global_blueprint = build_global_blueprint(
                latest.pages[0].title if latest.pages else latest.name,
                latest.options,
                gene,
            )
            return latest

        self.store.mutate_project(project_id, _apply_gene)
        return gene

    # -----------------------------------------------------------------------
    # 5. Multi-Slide Deck Generation (Unified Visual DNA + Section Master Reuse + 2-Pass PhotoRestore)
    # -----------------------------------------------------------------------

    def _prepare_optimization_assets(
        self, project_id: str, slide: SlideCard
    ) -> tuple[str, list[VisualAsset]]:
        """Pass 1 of PDF/Original Beautification: extract clean layout text + crop real visual assets."""
        if not slide.source_image_path or not Path(slide.source_image_path).exists():
            return f"{slide.title}\n{slide.content}".strip(), []
        src_bytes = Path(slide.source_image_path).read_bytes()
        vision_bytes = resize_for_vision(src_bytes, max_side=1280, quality=86)
        resp = self.gemini.generate_structured(
            SLIDE_OPTIMIZE_MERGED_PROMPT,
            SlideOptimizeMergedSchema,
            labeled_images=[("Original PPT slide screenshot:", vision_bytes)],
            model=self.settings.vision_model,
            temperature=0.1,
        )
        extracted_text = (resp.extracted_text or "").strip() or f"{slide.title}\n{slide.content}".strip()
        assets_dir = self.store.subdir(project_id, "assets")
        cropped = crop_visual_assets(src_bytes, resp.assets, assets_dir, prefix=slide.id)
        return extracted_text, cropped

    def _run_photo_restore(self, generated_bytes: bytes, assets: Sequence[VisualAsset]) -> bytes:
        """Pass 2 of PDF/Original Beautification: locate cropped photos in generated slide and paste originals losslessly."""
        restorable = [a for a in assets if a.enabled and a.type not in ("logo", "map") and a.cropped_path]
        if not restorable:
            return generated_bytes
        try:
            vision_bytes = resize_for_vision(generated_bytes, max_side=1280, quality=86)
            prompt = build_photo_restore_locate_prompt(restorable)
            resp = self.gemini.generate_structured(
                prompt,
                PhotoPlacementResponseSchema,
                labeled_images=[("Redesigned PPT slide:", vision_bytes)],
                model=self.settings.vision_model,
                temperature=0.0,
            )
            placements = [{"index": p.index, "bounding_box": p.bounding_box} for p in resp.placements]
            final_bytes, count = restore_photos_lossless(generated_bytes, restorable, placements)
            logger.info("PhotoRestore losslessly composited %d/%d original assets", count, len(restorable))
            return final_bytes
        except Exception as exc:
            logger.warning("PhotoRestore skipped due to error: %s", exc)
            return generated_bytes

    def _resolve_brand_kit(self, project: Project):
        """Return the active BrandKit instance if bound to the project."""
        bk_id = getattr(project, "brand_kit_id", None)
        if not bk_id:
            return None
        try:
            return self.store.load_brand_kit(bk_id)
        except Exception:
            return None

    def _collect_anchor_images(self, project: Project, current_slide_id: str) -> list[tuple[str, bytes]]:
        """Collect generated images from locked anchor slides to lock visual consistency."""
        if not getattr(project, "anchor_locked", False):
            return []
        anchor_ids = [aid for aid in (getattr(project, "anchor_page_ids", None) or []) if aid != current_slide_id]
        if not anchor_ids:
            return []
        out: list[tuple[str, bytes]] = []
        for aid in anchor_ids[:2]:
            ap = next((p for p in project.pages if p.id == aid), None)
            if ap and ap.generated_image_path and Path(ap.generated_image_path).exists():
                try:
                    raw = resize_for_vision(Path(ap.generated_image_path).read_bytes(), max_side=1280, quality=88)
                    out.append(
                        (
                            f"[已锁定视觉锚点样张｜{ap.page_role or '样张'}（{ap.title}）] "
                            "严格继承该锚点页的背景明暗、色系、版面网格、字体体系与装饰语言，严禁搬用其文字内容。",
                            raw,
                        )
                    )
                except Exception as exc:
                    logger.warning("Failed to load anchor image %s: %s", aid, exc)
        return out

    def _generate_single_slide_internal(
        self,
        project: Project,
        slide: SlideCard,
        slide_index: int,
        *,
        section_master_bytes: Optional[bytes] = None,
    ) -> SlideCard:
        opts = project.options
        total = len(project.pages)
        role: PageRole = slide.page_role or classify_page_role(slide.title, slide.content, slide_index, total)
        slide.page_role = role
        if slide.type == "text" and slide.layer_plan is None:
            slide.layer_plan = infer_slide_layer_plan(
                title=slide.title,
                content=slide.content,
                custom_prompt=slide.custom_prompt,
                page_role=role,
            )

        # Resolve per-page or global fixed template background
        bg_path = slide.bg_image_path or opts.bg_image_path
        has_bg = bool(bg_path and Path(bg_path).exists())

        # Smart `auto` render-mode resolution (runs automatically so users don't have to click manually)
        effective_mode: str = slide.render_mode or "auto"
        if slide.type == "text":
            decision = resolve_render_mode(
                requested_mode=slide.render_mode,
                page_role=role,
                title=slide.title,
                content=slide.content,
                transparent_asset_prompt=(
                    (slide.transparent_asset_prompt or "")
                    or (slide.layer_plan.transparent_asset_prompt if slide.layer_plan else "")
                ),
                has_reference_photo=bool(slide.asset_paths or slide.source_image_path),
            )
            slide.render_mode_reason = decision.reason
            if effective_mode == "auto":
                # Auto-route dense tables/multi-card/structured pages to vector_svg & transparent-asset pages to hybrid_layered
                if decision.mode == "vector_svg" and (decision.has_table or decision.char_count >= 240 or decision.bullet_count >= 6):
                    effective_mode = "vector_svg"
                elif decision.mode == "hybrid_layered" and (
                    (slide.transparent_asset_prompt or "").strip()
                    or (slide.layer_plan and (slide.layer_plan.transparent_asset_prompt or "").strip())
                ):
                    effective_mode = "hybrid_layered"
                else:
                    effective_mode = "raster_editable"
            slide.resolved_render_mode = effective_mode  # type: ignore[assignment]
        else:
            slide.resolved_render_mode = "raster_editable"
            slide.render_mode_reason = "原稿图片美化模式：双通保图重排"
            effective_mode = "raster_editable"

        # Route A: Hybrid Native Layered Slide (Native PPT Table/Cards + Nano Banana 3 RGBA Transparent Cutout)
        if slide.type == "text" and effective_mode == "hybrid_layered" and section_master_bytes is None and not has_bg:
            transparent_hint = (
                (slide.transparent_asset_prompt or "").strip()
                or (slide.layer_plan.transparent_asset_prompt if slide.layer_plan else "")
                or ""
            )

            def _save_rgba(tag: str, raw: bytes) -> Path:
                return self.store.save_unique_bytes(project.id, "assets", f"{slide.id}_{tag}", "png", raw)

            spec_dict, preview_png = generate_hybrid_layered_slide(
                gemini=self.gemini,
                title=slide.title,
                content=slide.content,
                custom_prompt=slide.custom_prompt,
                deck_title=project.name,
                options=opts,
                save_asset_fn=_save_rgba,
                transparent_hint=transparent_hint,
            )
            out_path = self.store.save_unique_bytes(
                project.id, "slides", f"p{slide_index + 1:02d}_hybrid_{slide.id}", "png", preview_png
            )
            slide.hybrid_spec = spec_dict
            slide.svg_path = None
            slide.generated_image_path = str(out_path)
            slide.push_version(str(out_path), action="hybrid_layer", resolution=opts.image_size, render_mode="hybrid_layered")
            slide.erased_image_path = None
            slide.ocr_items = []
            slide.content_dirty = False
            slide.status = "done"
            slide.error = None
            return slide

        # Fast-path: Section Divider 1-master-to-many text-only replacement!
        if section_master_bytes is not None and not has_bg:
            reuse_prompt = build_section_divider_reuse_prompt(
                slide.title, slide.content, aspect_ratio=opts.aspect_ratio
            )
            gen_bytes = self.gemini.generate_image(
                reuse_prompt,
                labeled_images=[("[Section Divider Master Template — preserve background/layout, replace text only]", section_master_bytes)],
                aspect_ratio=opts.aspect_ratio,
                image_size=opts.image_size,
                thinking_level=opts.thinking_level,
                use_search=False,
            )
        else:
            # Optimization Pass 1 (if original screenshot slide)
            is_opt = slide.type == "image" and bool(slide.source_image_path)
            extracted_assets: list[VisualAsset] = []
            body_text = slide.content
            if is_opt:
                if slide.extracted_assets:
                    # Respect user toggles on already-extracted assets
                    extracted_assets = [a for a in slide.extracted_assets if a.enabled]
                    extracted_text = slide.content.strip() or slide.title.strip()
                    if not extracted_text:
                        extracted_text, fresh_assets = self._prepare_optimization_assets(project.id, slide)
                        slide.extracted_assets = fresh_assets
                        extracted_assets = [a for a in fresh_assets if a.enabled]
                else:
                    extracted_text, extracted_assets = self._prepare_optimization_assets(project.id, slide)
                    slide.extracted_assets = extracted_assets
                if extracted_text and not slide.content.strip():
                    slide.content = extracted_text
                body_text = extracted_text
                if slide.custom_prompt.strip():
                    body_text = f"【用户附加要求】：{slide.custom_prompt.strip()}\n\n【原稿提取文案】：\n{extracted_text}"

            # Build labeled multi-image reference stack
            labeled_images: list[tuple[str, bytes]] = []
            img_idx = 0

            if has_bg and bg_path:
                img_idx += 1
                labeled_images.append(
                    (f"[输入图片 {img_idx}｜固定底图画布] 不可修改的固定画布，仅在空白区域叠加排版。", Path(bg_path).read_bytes())
                )

            if is_opt and extracted_assets:
                for ai, asset in enumerate(extracted_assets):
                    if asset.cropped_path and Path(asset.cropped_path).exists():
                        img_idx += 1
                        labeled_images.append(
                            (
                                f"[输入图片 {img_idx}｜原稿提取素材 {ai + 1}/{len(extracted_assets)}（{asset.type_label}：{asset.label}）] "
                                f"从原稿裁切出的真实素材，必须原样保留在水平矩形/微圆角容器内。",
                                Path(asset.cropped_path).read_bytes(),
                            )
                        )

            has_style_ref = False
            if project.style_gene and project.style_gene.reference_image_path and Path(project.style_gene.reference_image_path).exists():
                ref_raw = Path(project.style_gene.reference_image_path).read_bytes()
                role_slice = crop_style_reference_region(ref_raw, project.style_gene.regions, role)
                img_idx += 1
                labeled_images.append(
                    (
                        f"[输入图片 {img_idx}｜{role}风格参考图] 仅继承背景明暗、配色、版式骨架与装饰语言，严禁搬用文字与Logo。",
                        role_slice,
                    )
                )
                has_style_ref = True

            # Inject locked anchor slide images so the whole deck truly stays visually consistent!
            anchor_imgs = self._collect_anchor_images(project, slide.id)
            for anchor_label, anchor_raw in anchor_imgs:
                img_idx += 1
                labeled_images.append((f"[输入图片 {img_idx}] {anchor_label}", anchor_raw))
                has_style_ref = True

            user_assets_loaded = 0
            for ap in slide.asset_paths:
                if ap and Path(ap).exists():
                    img_idx += 1
                    user_assets_loaded += 1
                    labeled_images.append(
                        (
                            f"[输入图片 {img_idx}｜当前页专属配图 {user_assets_loaded}] 用户指定直接嵌入本页的真实成品图片，必须完整呈现。",
                            Path(ap).read_bytes(),
                        )
                    )

            if not opts.use_smart_color and opts.color_palette:
                img_idx += 1
                labeled_images.append(
                    (
                        f"[输入图片 {img_idx}｜三色色板条（仅取色参考，严禁画进画面）] 左=背景({opts.color_palette.secondary}) 中=主色({opts.color_palette.main}) 右=强调色({opts.color_palette.accent})",
                        make_palette_swatch_png(opts.color_palette),
                    )
                )

            cover_ctx = ""
            if project.pages:
                c0 = next((p for p in project.pages if p.page_role == "封面页"), project.pages[0])
                cover_ctx = f"{c0.title}\n{c0.content}".strip()

            prompt = build_slide_generation_prompt(
                title=slide.title,
                content=body_text,
                page_role=role,
                options=opts,
                global_blueprint=project.global_blueprint,
                custom_prompt=slide.custom_prompt if not is_opt else "",
                style_gene=project.style_gene,
                has_bg_template=has_bg,
                has_style_reference=has_style_ref,
                user_asset_count=user_assets_loaded,
                extracted_assets=extracted_assets,
                is_optimization_mode=is_opt,
                deck_cover_context=cover_ctx,
            )

            # Brand Kit safe-zone reservation (reserve clean corner for corporate logo overlay on export)
            brand_kit = self._resolve_brand_kit(project)
            if brand_kit and brand_kit.logo_path and brand_kit.logo_position != "none":
                pos_cn = {
                    "top-left": "左上角",
                    "top-right": "右上角",
                    "bottom-left": "左下角",
                    "bottom-right": "右下角",
                }.get(brand_kit.logo_position, "右上角")
                prompt += (
                    f"\n\n[BRAND KIT SAFE ZONE]\n"
                    f"已绑定企业品牌规范「{brand_kit.name}」，请务必在画面【{pos_cn}】预留干净空白安全区"
                    f"（页眉安全区 {brand_kit.header_safe_pct:.0f}%、页脚安全区 {brand_kit.footer_safe_pct:.0f}%），"
                    f"不要在{pos_cn}放置文字或装饰图标，也不要自行手绘伪造 Logo（导出时系统将自动贴入高清原生企业 Logo）。"
                )

            if is_opt and not has_bg and not has_style_ref and slide.source_image_path and Path(slide.source_image_path).exists():
                orig_bg_hex, orig_is_dark = detect_slide_border_bg_hex(Path(slide.source_image_path).read_bytes())
                if not orig_is_dark:
                    prompt += (
                        f"\n\n[ORIGINAL CANVAS BACKGROUND LOCK — CRITICAL]\n"
                        f"原稿幻灯片画布背景为明亮纯白/浅色底（{orig_bg_hex}）。即使附带的原稿提取截图素材内部是深蓝/深黑的软件监控大屏界面，"
                        f"整页 PPT 的大面积画布底色与外部排版空间也必须 100% 保持清爽纯白/浅灰底色（#FFFFFF / #F8FAFC）与深色正文，"
                        f"仅将深色系统截图规整嵌入卡片容器内，绝对禁止将整张 PPT 背景染成深蓝色或黑色！"
                    )
                else:
                    prompt += (
                        f"\n\n[ORIGINAL CANVAS BACKGROUND LOCK — CRITICAL]\n"
                        f"原稿幻灯片画布背景为深色科技底（{orig_bg_hex}），重绘后必须继续保持深色画布基调与高对比浅色文字。"
                    )

            # Route B: 100% Vector SVG Layered Mode (Nano Banana 3 svg_layering -> Native PPTX Shapes)
            if slide.type == "text" and effective_mode == "vector_svg" and not has_bg:
                svg_text, png_bytes = self.gemini.generate_layered_svg(
                    prompt,
                    labeled_images=labeled_images or None,
                    aspect_ratio=opts.aspect_ratio,
                    image_size=opts.image_size,
                    thinking_level=opts.thinking_level,
                )
                if svg_text:
                    svg_saved = self.store.save_unique_bytes(
                        project.id, "slides", f"p{slide_index + 1:02d}_vec_{slide.id}", "svg", svg_text.encode("utf-8")
                    )
                    slide.svg_path = str(svg_saved)
                else:
                    slide.svg_path = None
                if not png_bytes:
                    png_bytes = self.gemini.generate_image(
                        prompt,
                        labeled_images=labeled_images or None,
                        aspect_ratio=opts.aspect_ratio,
                        image_size=opts.image_size,
                        thinking_level=opts.thinking_level,
                        use_search=False,
                    )
                out_path = self.store.save_unique_bytes(
                    project.id, "slides", f"p{slide_index + 1:02d}_vec_{slide.id}", "png", png_bytes
                )
                slide.generated_image_path = str(out_path)
                slide.push_version(str(out_path), action="svg_layer", resolution=opts.image_size, render_mode="vector_svg")
                slide.hybrid_spec = None
                slide.erased_image_path = None
                slide.ocr_items = []
                slide.content_dirty = False
                slide.status = "done"
                slide.error = None
                return slide

            gen_bytes = self.gemini.generate_image(
                prompt,
                labeled_images=labeled_images or None,
                aspect_ratio=opts.aspect_ratio,
                image_size=opts.image_size,
                thinking_level=opts.thinking_level,
                use_search=opts.use_google_search and not is_opt,
            )

            if not check_image_integrity(gen_bytes):
                logger.warning("Slide %s failed integrity check; retrying once...", slide.id)
                gen_bytes = self.gemini.generate_image(
                    prompt,
                    labeled_images=labeled_images or None,
                    aspect_ratio=opts.aspect_ratio,
                    image_size=opts.image_size,
                    thinking_level=opts.thinking_level,
                    use_search=False,
                )

            # Optimization Pass 2: lossless PhotoRestore
            if is_opt and extracted_assets:
                gen_bytes = self._run_photo_restore(gen_bytes, extracted_assets)

        out_path = self.store.save_unique_bytes(project.id, "slides", f"p{slide_index + 1:02d}_{slide.id}", "png", gen_bytes)
        slide.generated_image_path = str(out_path)
        slide.push_version(
            str(out_path),
            action="photo_restore" if (slide.type == "image" and slide.extracted_assets) else "generate",
            resolution=opts.image_size,
            render_mode=effective_mode,
        )
        slide.erased_image_path = None
        slide.ocr_items = []
        slide.content_dirty = False
        slide.status = "done"
        slide.error = None
        return slide

    def generate_slides(
        self,
        project_id: str,
        *,
        target_page_ids: Optional[Sequence[str]] = None,
        regenerate_existing: bool = False,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> Project:
        """Generate all pending slides (or specific target pages) with unified visual DNA & section master reuse."""
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")

        # Ensure unified global visual DNA & seed independently (never clobber a custom blueprint)
        blueprint_updated = False
        seed_updated = False
        if not project.global_blueprint:
            first_title = project.pages[0].title if project.pages else project.name
            project.global_blueprint = build_global_blueprint(first_title, project.options, project.style_gene)
            blueprint_updated = True
        if project.options.seed is None:
            project.options.seed = random.randint(100000, 999999)
            seed_updated = True

        # Auto-assign page roles & proactive layer plans if missing
        total_pages = len(project.pages)
        for idx, p in enumerate(project.pages):
            if p.page_role is None:
                p.page_role = classify_page_role(p.title, p.content, idx, total_pages)
            if p.type == "text" and p.layer_plan is None:
                p.layer_plan = infer_slide_layer_plan(
                    title=p.title, content=p.content, custom_prompt=p.custom_prompt, page_role=p.page_role
                )

        def _needs_gen(p: SlideCard) -> bool:
            if not p.generated_image_path or not Path(p.generated_image_path).exists():
                return True
            if p.render_mode == "vector_svg" and (not p.svg_path or not Path(p.svg_path).exists()):
                return True
            if p.render_mode == "hybrid_layered" and not p.hybrid_spec:
                return True
            return False

        targets: list[tuple[int, SlideCard]] = []
        target_set = set(target_page_ids) if target_page_ids else None
        for idx, p in enumerate(project.pages):
            if target_set is not None:
                if p.id in target_set:
                    targets.append((idx, p))
            elif regenerate_existing or _needs_gen(p):
                targets.append((idx, p))

        if not targets:
            return project

        target_id_set = {p.id for _, p in targets}
        meta_by_id = {p.id: (p.page_role, p.layer_plan) for p in project.pages}

        def _mark_generating(latest: Project) -> Project:
            if blueprint_updated and not latest.global_blueprint:
                latest.global_blueprint = project.global_blueprint
            if seed_updated and latest.options.seed is None:
                latest.options.seed = project.options.seed
            for pg in latest.pages:
                role_lp = meta_by_id.get(pg.id)
                if role_lp:
                    if pg.page_role is None and role_lp[0] is not None:
                        pg.page_role = role_lp[0]
                    if pg.type == "text" and pg.layer_plan is None and role_lp[1] is not None:
                        pg.layer_plan = role_lp[1]
                if pg.id in target_id_set:
                    pg.status = "generating"
                    pg.error = None
            return latest

        project = self.store.mutate_project(project_id, _mark_generating) or project
        project_snapshot = project.model_copy(deep=True)

        # Split section dividers (1-master-to-many) from normal slides
        existing_section_master = next(
            (
                p
                for p in project_snapshot.pages
                if p.page_role == "章节过渡页"
                and p.render_mode not in ("vector_svg", "hybrid_layered")
                and p.generated_image_path
                and Path(p.generated_image_path).exists()
                and not (p.bg_image_path or project_snapshot.options.bg_image_path)
            ),
            None,
        )
        section_targets = [
            (i, p)
            for i, p in targets
            if p.page_role == "章节过渡页"
            and p.render_mode not in ("vector_svg", "hybrid_layered")
            and not (p.bg_image_path or project_snapshot.options.bg_image_path)
        ]
        normal_targets = [(i, p) for i, p in targets if (i, p) not in section_targets]

        completed = 0
        total_work = len(targets)
        state_lock = threading.Lock()

        def _notify(msg: str) -> None:
            if progress_cb:
                with state_lock:
                    cur = completed
                progress_cb(msg, cur, total_work)

        def _merge_slide(slide_copy: SlideCard) -> None:
            def _mut(latest: Project) -> Project:
                for i, pg in enumerate(latest.pages):
                    if pg.id == slide_copy.id:
                        latest.pages[i] = slide_copy.model_copy(deep=True)
                        break
                return latest

            self.store.mutate_project(project_id, _mut)

        def _run_normal(order_idx: int, slide_idx: int, slide: SlideCard) -> None:
            nonlocal completed
            if order_idx > 0 and self.settings.stagger_seconds > 0:
                time.sleep(min(order_idx * self.settings.stagger_seconds, 12.0))
            work_slide = slide.model_copy(deep=True)
            _notify(f"正在生成第 {slide_idx + 1} 页（{work_slide.page_role}）：{work_slide.title}")
            try:
                self._generate_single_slide_internal(project_snapshot, work_slide, slide_idx)
            except Exception as exc:
                logger.exception("Slide %s generation failed", work_slide.id)
                work_slide.status = "error"
                work_slide.error = str(exc)
            _merge_slide(work_slide)
            with state_lock:
                completed += 1
                cur = completed
            if progress_cb:
                progress_cb(f"已完成第 {slide_idx + 1} 页（{cur}/{total_work}）", cur, total_work)

        def _run_sections() -> None:
            nonlocal completed
            if not section_targets:
                return
            master_bytes: Optional[bytes] = None
            remaining = list(section_targets)
            if existing_section_master and existing_section_master.generated_image_path:
                master_bytes = Path(existing_section_master.generated_image_path).read_bytes()
            else:
                first_idx, first_slide = remaining.pop(0)
                work_first = first_slide.model_copy(deep=True)
                _notify(f"正在生成章节过渡页母版（第 {first_idx + 1} 页）…")
                try:
                    self._generate_single_slide_internal(project_snapshot, work_first, first_idx)
                    if work_first.generated_image_path:
                        master_bytes = Path(work_first.generated_image_path).read_bytes()
                except Exception as exc:
                    work_first.status = "error"
                    work_first.error = str(exc)
                _merge_slide(work_first)
                with state_lock:
                    completed += 1

            for s_idx, s_slide in remaining:
                work_s = s_slide.model_copy(deep=True)
                _notify(f"正在基于过渡页母版替换第 {s_idx + 1} 页文字…")
                try:
                    self._generate_single_slide_internal(
                        project_snapshot, work_s, s_idx, section_master_bytes=master_bytes
                    )
                except Exception as exc:
                    work_s.status = "error"
                    work_s.error = str(exc)
                _merge_slide(work_s)
                with state_lock:
                    completed += 1

        workers = max(1, min(self.settings.max_concurrency, len(normal_targets) + (1 if section_targets else 0)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_run_normal, order_i, s_idx, s_slide)
                for order_i, (s_idx, s_slide) in enumerate(normal_targets)
            ]
            if section_targets:
                futures.append(pool.submit(_run_sections))
            for fut in as_completed(futures):
                fut.result()

        return self.store.load_project(project_id) or project

    # -----------------------------------------------------------------------
    # 6. Single-Page Studio Editing (Mask Refine / OCR / Replace / Recolor / Extract BG / Upscale / SVG)
    # -----------------------------------------------------------------------

    def _get_slide_with_image(self, project_id: str, page_id: str) -> tuple[Project, SlideCard, bytes]:
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")
        if not slide.generated_image_path or not Path(slide.generated_image_path).exists():
            raise ValueError("该页面尚未生成图片，请先生成后再编辑。")
        return project, slide, Path(slide.generated_image_path).read_bytes()

    def _commit_slide(self, project_id: str, slide: SlideCard) -> SlideCard:
        def _mut(latest: Project) -> Project:
            for i, pg in enumerate(latest.pages):
                if pg.id == slide.id:
                    latest.pages[i] = slide.model_copy(deep=True)
                    break
            return latest

        self.store.mutate_project(project_id, _mut)
        return slide

    def studio_ocr_slide(self, project_id: str, page_id: str, force: bool = False) -> list[OCRTextItem]:
        project, slide, img_bytes = self._get_slide_with_image(project_id, page_id)
        if slide.ocr_items and not force:
            return slide.ocr_items
        items = extract_slide_ocr(self.gemini, img_bytes, aspect_ratio=project.options.aspect_ratio)

        def _mut(latest: Project) -> Project:
            pg = next((p for p in latest.pages if p.id == page_id), None)
            if pg is not None:
                pg.ocr_items = items
                pg.erased_image_path = None
            return latest

        self.store.mutate_project(project_id, _mut)
        return items

    def studio_refine_with_mask(
        self,
        project_id: str,
        page_id: str,
        *,
        instruction: str,
        mask_bytes: Optional[bytes] = None,
        replacement_images: Optional[Sequence[bytes]] = None,
    ) -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        extra_imgs = [
            (f"[Replacement Asset {i + 1}] Integrate into masked area:", rb)
            for i, rb in enumerate(replacement_images or [])
        ]
        if mask_bytes:
            prompt = build_hard_mask_refine_prompt(instruction, replacement_count=len(extra_imgs))
            edited_raw = self.gemini.edit_image_with_hard_mask(
                base_image_bytes=base_bytes,
                mask_image_bytes=mask_bytes,
                prompt=prompt,
                extra_images=extra_imgs or None,
                aspect_ratio=project.options.aspect_ratio,
                image_size=project.options.image_size,
                thinking_level=project.options.thinking_level,
            )
            final_bytes = composite_hard_mask_zero_drift(base_bytes, edited_raw, mask_bytes, feather_px=3)
        else:
            full_prompt = (
                "以附带的 PPT 原图为准，严格执行以下微调指令，保留所有未要求修改的排版、文字与配色：\n"
                f"{instruction.strip()}"
            )
            final_bytes = self.gemini.generate_image(
                full_prompt,
                labeled_images=[("[Original PPT Slide]", base_bytes), *extra_imgs],
                aspect_ratio=project.options.aspect_ratio,
                image_size=project.options.image_size,
                thinking_level=project.options.thinking_level,
            )

        out = self.store.save_unique_bytes(project.id, "slides", f"refine_{slide.id}", "png", final_bytes)
        slide.generated_image_path = str(out)
        slide.push_version(str(out), action="inpaint", resolution=project.options.image_size, prompt_note=instruction[:40])
        slide.erased_image_path = None
        slide.ocr_items = []
        slide.content_dirty = False
        return self._commit_slide(project_id, slide)

    def ai_rewrite_slide_card(
        self,
        project_id: str,
        page_id: str,
        action: Literal["concise", "executive", "to_table", "add_notes", "custom"] = "concise",
        instruction: str = "",
    ) -> SlideCard:
        """AI quick-rewrite for a single slide card (title/content/speaker_notes) without touching other slides."""
        import json as _json

        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")

        action_rules = {
            "concise": "将正文精简压缩约 35%~45%，提炼为 3~4 条短小有力的核心要点，每条不超过 22 字，保留关键数字与结论；将标题优化为「结论先行（Action Title）」句式。",
            "executive": "将标题与正文升级为高管/董事会汇报口吻：观点犀利、数据支撑、行动导向，去掉口语与套话。",
            "to_table": "将本页正文重构为结构清晰的 Markdown 对比表格（3~4 列，3~5 行），提炼核心维度与量化差异，并同步把 custom_prompt 优化为表格排版建议。",
            "add_notes": "保持标题与正文不变，为本页撰写 80~140 字专业自然、可直接上台口播的演讲备注（speaker_notes），衔接页面核心论点与听众关注点。",
            "custom": f"严格按照以下用户要求改写本页文案与备注：{instruction.strip() or '优化表达逻辑与可读性'}",
        }
        rule = action_rules.get(action, action_rules["concise"])
        prompt = (
            "你是资深管理咨询总监与 PPT 表达专家。请根据指令优化单页幻灯片文案，仅返回严格 JSON（不要加 markdown 代码块或额外解释）：\n"
            '{"title": "...", "content": "...", "speaker_notes": "...", "custom_prompt": "..."}\n\n'
            f"【演示主题】：{project.name}\n"
            f"【页面角色】：{slide.page_role or '正文页'}\n"
            f"【当前标题】：{slide.title}\n"
            f"【当前正文】：\n{slide.content}\n\n"
            f"【当前演讲备注】：{slide.speaker_notes}\n"
            f"【当前排版提示】：{slide.custom_prompt}\n\n"
            f"【执行指令】：{rule}\n"
            "注意：严禁杜撰不存在的核心财务/业务数据；若某字段无需修改，原样返回该字段。"
        )
        raw = self.gemini.generate_text(
            prompt,
            model=self.settings.text_model,
            temperature=0.35,
        )
        cleaned = (raw or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        parsed: dict = {}
        if start != -1 and end > start:
            try:
                parsed = _json.loads(cleaned[start : end + 1])
            except Exception:
                parsed = {}

        changed_visual_text = False
        if parsed:
            new_title = str(parsed.get("title") or "").strip()
            new_content = str(parsed.get("content") or "").strip()
            new_notes = str(parsed.get("speaker_notes") or "").strip()
            new_cp = str(parsed.get("custom_prompt") or "").strip()
            if action != "add_notes":
                if new_title and new_title != slide.title:
                    slide.title = new_title
                    changed_visual_text = True
                if new_content and new_content != slide.content:
                    slide.content = new_content
                    changed_visual_text = True
                if new_cp and new_cp != slide.custom_prompt:
                    slide.custom_prompt = new_cp
            if new_notes:
                slide.speaker_notes = new_notes
        elif action == "add_notes" and cleaned:
            slide.speaker_notes = cleaned
        elif cleaned:
            slide.content = cleaned
            changed_visual_text = True

        if changed_visual_text and slide.generated_image_path:
            slide.content_dirty = True
        if slide.type == "text":
            slide.layer_plan = infer_slide_layer_plan(
                title=slide.title,
                content=slide.content,
                custom_prompt=slide.custom_prompt,
                page_role=slide.page_role,
                explicit_transparent_prompt=(slide.layer_plan.transparent_asset_prompt if slide.layer_plan else ""),
            )
        return self._commit_slide(project_id, slide)

    def studio_recolor_slide(self, project_id: str, page_id: str, palette: ColorPalette) -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        swatch = make_palette_swatch_png(palette)
        prompt = build_recolor_prompt(palette)
        recolored = self.gemini.generate_image(
            prompt,
            labeled_images=[
                ("[Target 3-Color Palette Swatch — Left=Background, Mid=Main, Right=Accent]", swatch),
                ("[Source PPT Slide to Recolor]", base_bytes),
            ],
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
            thinking_level=project.options.thinking_level,
        )
        out = self.store.save_unique_bytes(project.id, "slides", f"recolor_{slide.id}", "png", recolored)
        slide.generated_image_path = str(out)
        slide.push_version(str(out), action="inpaint", resolution=project.options.image_size, prompt_note="智能换色")
        slide.erased_image_path = None
        slide.ocr_items = []
        return self._commit_slide(project_id, slide)

    def studio_replace_text(self, project_id: str, page_id: str, updated_items: Sequence[OCRTextItem]) -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        changes = [
            (
                it.original_text.strip(),
                (it.new_text if it.new_text is not None else it.original_text).strip(),
            )
            for it in updated_items
            if it.original_text.strip() != (it.new_text if it.new_text is not None else it.original_text).strip()
        ]
        if not changes:
            return slide
        prompt = build_text_replace_prompt(changes)
        updated_bytes = self.gemini.generate_image(
            prompt,
            labeled_images=[("[Source PPT Slide]", base_bytes)],
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
            thinking_level=project.options.thinking_level,
        )
        out = self.store.save_unique_bytes(project.id, "slides", f"textedit_{slide.id}", "png", updated_bytes)
        slide.generated_image_path = str(out)
        slide.push_version(str(out), action="inpaint", resolution=project.options.image_size, prompt_note="局部改字")
        slide.erased_image_path = None
        slide.ocr_items = []
        return self._commit_slide(project_id, slide)

    def studio_erase_selected_text(
        self,
        project_id: str,
        page_id: str,
        item_ids: Sequence[str],
        *,
        use_ai_inpaint: bool = False,
    ) -> SlideCard:
        """Selectively erase only the user-checked OCR text boxes on a slide."""
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        wanted = set(item_ids)
        if not wanted:
            raise ValueError("请先勾选至少一处需要擦除的文字")
        if not slide.ocr_items:
            slide.ocr_items = extract_slide_ocr(self.gemini, base_bytes, aspect_ratio=project.options.aspect_ratio)
        targets = [it for it in slide.ocr_items if it.id in wanted]
        if not targets:
            raise ValueError("未找到对应的文字框，请先重新识别页面文字")

        # Temporarily force selected items non-artistic so erase_slide_text erases them cleanly
        erase_targets = [it.model_copy(update={"is_artistic": False}) for it in targets]
        erased_bytes = erase_slide_text(
            self.gemini,
            base_bytes,
            erase_targets,
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
            use_ai_inpaint=use_ai_inpaint,
        )
        out = self.store.save_unique_bytes(project.id, "slides", f"erase_{slide.id}", "png", erased_bytes)
        slide.generated_image_path = str(out)
        slide.push_version(
            str(out),
            action="inpaint",
            resolution=project.options.image_size,
            prompt_note=f"精准擦除 {len(targets)} 处文字",
        )
        slide.erased_image_path = None
        slide.ocr_items = [it for it in slide.ocr_items if it.id not in wanted]
        return self._commit_slide(project_id, slide)

    def studio_remaster_white_bg(self, project_id: str, page_id: str) -> SlideCard:
        """One-click pure white background remaster (print / bright projector edition)."""
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        base_pal = project.options.color_palette or ColorPalette()
        white_pal = ColorPalette(main=base_pal.main, secondary="#FFFFFF", accent=base_pal.accent)
        swatch = make_palette_swatch_png(white_pal)
        prompt = (
            build_recolor_prompt(white_pal)
            + "\n\n【一键纯白底重制专项约束（打印/大屏投影版）】\n"
            + "1. 将整页画布底色彻底转为纯净明亮的纯白色（#FFFFFF），卡片采用极浅灰白（#F8FAFC）配细腻浅灰描边（#E2E8F0）。\n"
            + "2. 所有正文文字自动反转为高对比深炭灰/深蓝黑（#0F172A / #1E293B），确保在明亮会议室或黑白打印下 100% 清晰锐利。\n"
            + "3. 100% 保留原有版式结构、全部文案、数字指标、图表与插画位置，严禁增删或改写任何文字。"
        )
        remastered = self.gemini.generate_image(
            prompt,
            labeled_images=[
                ("[Target White-Background 3-Color Palette Swatch — Left=#FFFFFF, Mid=Main, Right=Accent]", swatch),
                ("[Source PPT Slide to Remaster to White Background]", base_bytes),
            ],
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
            thinking_level=project.options.thinking_level,
        )
        out = self.store.save_unique_bytes(project.id, "slides", f"whitebg_{slide.id}", "png", remastered)
        slide.generated_image_path = str(out)
        slide.push_version(
            str(out),
            action="inpaint",
            resolution=project.options.image_size,
            prompt_note="一键纯白底重制",
        )
        slide.erased_image_path = None
        slide.ocr_items = []
        return self._commit_slide(project_id, slide)

    def studio_extract_background(self, project_id: str, page_id: str) -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        bg_bytes = self.gemini.generate_image(
            EXTRACT_BG_PROMPT,
            labeled_images=[("[Source PPT Slide]", base_bytes)],
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
            thinking_level=project.options.thinking_level,
        )
        out = self.store.save_unique_bytes(project.id, "assets", f"bg_{slide.id}", "png", bg_bytes)
        slide.bg_image_path = str(out)
        return self._commit_slide(project_id, slide)

    def studio_upscale_slide(self, project_id: str, page_id: str, target_size: str = "4K") -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        up_bytes = self.gemini.upscale_image(base_bytes, target_size=target_size)
        out = self.store.save_unique_bytes(project.id, "slides", f"up4k_{slide.id}", "png", up_bytes)
        slide.generated_image_path = str(out)
        slide.push_version(str(out), action="upscale_4k", resolution=target_size, prompt_note=f"{target_size} 超分")
        slide.erased_image_path = None
        return self._commit_slide(project_id, slide)

    def apply_recommended_layer_modes(self, project_id: str) -> Project:
        """Switch every text slide in the project to its AI-recommended native layering render_mode."""
        def _mut(project: Project) -> Project:
            total = len(project.pages)
            for idx, p in enumerate(project.pages):
                if p.type != "text":
                    continue
                if p.page_role is None:
                    p.page_role = classify_page_role(p.title, p.content, idx, total)
                if p.layer_plan is None:
                    p.layer_plan = infer_slide_layer_plan(
                        title=p.title, content=p.content, custom_prompt=p.custom_prompt, page_role=p.page_role
                    )
                p.render_mode = p.layer_plan.recommended_mode
            return project

        updated = self.store.mutate_project(project_id, _mut)
        if updated is None:
            raise KeyError(f"项目不存在: {project_id}")
        return updated

    def studio_generate_svg_layer(
        self, project_id: str, page_id: str, *, set_render_mode: bool = False
    ) -> SlideCard:
        """Nano Banana 3 native layered SVG generation for a slide (compiles to 100% native PPTX shapes)."""
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")
        idx = project.pages.index(slide)
        role = slide.page_role or classify_page_role(slide.title, slide.content, idx, len(project.pages))
        prompt = build_slide_generation_prompt(
            title=slide.title,
            content=slide.content,
            page_role=role,
            options=project.options,
            global_blueprint=project.global_blueprint,
            custom_prompt=slide.custom_prompt,
            style_gene=project.style_gene,
        )
        svg_text, png_bytes = self.gemini.generate_layered_svg(
            prompt,
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
        )
        if svg_text:
            svg_path = self.store.save_unique_bytes(project.id, "slides", f"layered_{slide.id}", "svg", svg_text.encode("utf-8"))
            slide.svg_path = str(svg_path)
            slide.hybrid_spec = None
            slide.content_dirty = False
        if png_bytes:
            png_path = self.store.save_unique_bytes(project.id, "slides", f"layered_{slide.id}", "png", png_bytes)
            slide.generated_image_path = str(png_path)
            slide.push_version(str(png_path), action="svg_layer", resolution=project.options.image_size, render_mode="vector_svg")
            # Invalidate stale OCR & erased background whenever the slide raster image changes!
            slide.erased_image_path = None
            slide.ocr_items = []
            slide.content_dirty = False
        if set_render_mode and svg_text:
            slide.render_mode = "vector_svg"
        if svg_text or png_bytes:
            slide.status = "done"
            slide.error = None
        return self._commit_slide(project_id, slide)

    def studio_generate_hybrid_layer(
        self,
        project_id: str,
        page_id: str,
        *,
        transparent_prompt: str = "",
    ) -> SlideCard:
        """Generate a Hybrid Layered slide: native PPTX Table/Cards blueprint + Nano Banana 3 2K RGBA transparent cutout."""
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")
        idx = project.pages.index(slide)
        role = slide.page_role or classify_page_role(slide.title, slide.content, idx, len(project.pages))
        slide.page_role = role
        if slide.layer_plan is None:
            slide.layer_plan = infer_slide_layer_plan(
                title=slide.title, content=slide.content, custom_prompt=slide.custom_prompt, page_role=role
            )
        if transparent_prompt.strip():
            slide.layer_plan.transparent_asset_prompt = transparent_prompt.strip()
        hint = transparent_prompt.strip() or slide.layer_plan.transparent_asset_prompt

        def _save_rgba(tag: str, raw: bytes) -> Path:
            return self.store.save_unique_bytes(project.id, "assets", f"{slide.id}_{tag}", "png", raw)

        spec_dict, preview_png = generate_hybrid_layered_slide(
            gemini=self.gemini,
            title=slide.title,
            content=slide.content,
            custom_prompt=slide.custom_prompt,
            deck_title=project.name,
            options=project.options,
            save_asset_fn=_save_rgba,
            transparent_hint=hint,
        )
        png_path = self.store.save_unique_bytes(project.id, "slides", f"hybrid_{slide.id}", "png", preview_png)
        slide.hybrid_spec = spec_dict
        slide.svg_path = None
        slide.generated_image_path = str(png_path)
        slide.push_version(str(png_path), action="hybrid_layer", resolution=project.options.image_size, render_mode="hybrid_layered")
        slide.render_mode = "hybrid_layered"
        slide.erased_image_path = None
        slide.ocr_items = []
        slide.content_dirty = False
        slide.status = "done"
        slide.error = None
        return self._commit_slide(project_id, slide)

    def studio_generate_reconstruct_layer(
        self,
        project_id: str,
        page_id: str,
        *,
        extra_hint: str = "",
    ) -> SlideCard:
        """
        Reverse-engineer the generated effect image into a fully editable native PPTX blueprint
        (VLM layout reconstruction + pixel measurement + native shapes/tables/textboxes).
        """
        from .reconstruct import reconstruct_slide_from_image

        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")
        if not slide.generated_image_path or not Path(slide.generated_image_path).exists():
            raise ValueError("该页面尚未生成效果图，无法逆向重建。")

        img_bytes = Path(slide.generated_image_path).read_bytes()
        # ensure OCR text inventory exists (the single source of truth for reconstructed copy)
        if not slide.ocr_items:
            slide.ocr_items = extract_slide_ocr(self.gemini, img_bytes, aspect_ratio=project.options.aspect_ratio)
        else:
            w_in, h_in = slide_dimensions_inches(project.options.aspect_ratio)
            slide.ocr_items = refine_ocr_items_from_pixels(img_bytes, slide.ocr_items, slide_w_in=w_in, slide_h_in=h_in)

        def _save(tag: str, raw: bytes) -> Path:
            return self.store.save_unique_bytes(project.id, "assets", f"{slide.id}_{tag}", "jpg" if tag.endswith("jpeg") else "png", raw)

        spec, _bg_bytes = reconstruct_slide_from_image(
            gemini=self.gemini,
            image_bytes=img_bytes,
            ocr_items=slide.ocr_items,
            title=slide.title,
            save_asset_fn=_save,
            extra_hint=extra_hint,
            aspect_ratio=project.options.aspect_ratio,
            image_size=project.options.image_size,
        )
        slide.reconstruct_spec = spec
        slide.status = "done"
        slide.error = None
        return self._commit_slide(project_id, slide)

    def studio_apply_reconstructed_spec(self, project_id: str, page_id: str) -> SlideCard:
        """Apply OCR text edits (`new_text`) onto the stored `reconstruct_spec` blocks (no VLM call)."""
        def _mut(latest: Project) -> Project:
            slide = next((p for p in latest.pages if p.id == page_id), None)
            if slide is None:
                raise KeyError(f"页面不存在: {page_id}")
            if not slide.reconstruct_spec:
                raise ValueError("该页面尚未逆向重建。")
            replacements: dict[str, str] = {}
            for it in slide.ocr_items:
                if it.new_text is not None and it.original_text.strip() and it.new_text != it.original_text:
                    replacements[it.original_text.strip()] = it.new_text
            if replacements:
                updated_blocks: list[dict[str, Any]] = []
                for blk in slide.reconstruct_spec.get("blocks") or []:
                    b = dict(blk)
                    if b.get("role") == "text":
                        old_txt = str(b.get("text") or "").strip()
                        if old_txt in replacements:
                            b["text"] = replacements[old_txt]
                            b["runs"] = []
                    elif b.get("role") == "table" and isinstance(b.get("table"), dict):
                        tbl = dict(b["table"])
                        tbl["cols"] = [replacements.get(str(c).strip(), c) for c in (tbl.get("cols") or [])]
                        tbl["rows"] = [
                            [replacements.get(str(cell).strip(), cell) for cell in row]
                            for row in (tbl.get("rows") or [])
                        ]
                        b["table"] = tbl
                    updated_blocks.append(b)
                slide.reconstruct_spec = {**slide.reconstruct_spec, "blocks": updated_blocks}
            return latest

        updated = self.store.mutate_project(project_id, _mut)
        if updated is None:
            raise KeyError(f"项目不存在: {project_id}")
        return next(p for p in updated.pages if p.id == page_id)

    # -----------------------------------------------------------------------
    # 7. Export (Native Layered PPTX / Editable PPTX / Image PPTX / PDF)
    # -----------------------------------------------------------------------

    def _build_reconstruct_background(self, slide: SlideCard, img_bytes: bytes, options: DeckOptions) -> bytes:
        """Recompute the clean z-order-0 background layer for an already reconstructed slide."""
        from .reconstruct import build_text_free_canvas

        ocr_items = list(slide.ocr_items)
        text_free_img, mask = build_text_free_canvas(img_bytes, ocr_items)
        spec = slide.reconstruct_spec or {}
        blocks = list(spec.get("blocks") or [])
        canvas_hex = (spec.get("canvas") or "#FFFFFF")
        bg_img = reconstruct_compose_background(text_free_img, blocks, canvas_hex=canvas_hex)
        buf = io.BytesIO()
        bg_img.save(buf, format="JPEG", quality=90, optimize=True)
        return buf.getvalue()

    def export_project(
        self,
        project_id: str,
        *,
        mode: Literal["editable_pptx", "native_layered_pptx", "native_restyle_pptx", "poster_layer_pptx", "reconstruct_pptx", "template_pptx", "image_pptx", "pdf", "delivery_pack"] = "editable_pptx",
        page_ids: Optional[Sequence[str]] = None,
        use_ai_inpaint: bool = True,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Path:
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")

        id_set = set(page_ids) if page_ids else None

        ready_slides = [p.model_copy(deep=True) for p in project.pages if is_slide_exportable(p, mode, id_set)]
        if not ready_slides:
            raise ValueError("没有已生成的页面可供导出。")

        safe_title = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", project.name).strip("_") or "Gemini_PPT"
        exports_dir = self.store.subdir(project.id, "exports")
        ts = int(time.time())

        brand_kit = self._resolve_brand_kit(project)
        brand_font = (brand_kit.font_family.strip() if brand_kit and brand_kit.font_family else None)

        def _stamp_logo_if_configured(pptx_file: Path) -> Path:
            if brand_kit and brand_kit.logo_path and brand_kit.logo_position != "none":
                lp = Path(brand_kit.logo_path)
                if lp.exists():
                    inject_brand_logo_to_pptx(pptx_file, lp, position=brand_kit.logo_position)
            return pptx_file

        if mode == "native_restyle_pptx":
            # 100% native editable re-layout: every element is a real DrawingML shape / textbox.
            # Pages are generated from TEXT (never from a raster screenshot): zero OCR mis-read,
            # zero text-erasure residue. SVG caching / validation / retry / fallback all live in
            # native_restyle.export_native_restyle_pptx; this branch only supplies the LLM provider.
            out_path = exports_dir / f"{safe_title}_native_restyle_{ts}.pptx"

            brand_bg_path: Optional[Path] = None
            if project.options.bg_image_path and Path(project.options.bg_image_path).exists():
                brand_bg_path = Path(project.options.bg_image_path)

            def _svg_for(
                slide_item: SlideCard,
                idx: int,
                layout: Optional[str] = None,
                has_brand_background: Optional[bool] = None,
            ) -> Optional[str]:
                # export_native_restyle_pptx 通过 _provider_extra_params 按签名传入
                # layout / has_brand_background；单独调用时回退到本地推断值。
                resolved_layout = layout or infer_layout_tag(slide_item)
                resolved_bg = bool(brand_bg_path) if has_brand_background is None else bool(has_brand_background)
                prompt = build_native_svg_prompt(
                    title=slide_item.title,
                    content=slide_item.content,
                    page_role=slide_item.page_role,
                    layout=resolved_layout,
                    options=project.options,
                    style_hint=project.global_blueprint or "",
                    has_brand_background=resolved_bg,
                )
                raw = self.gemini.generate_text(prompt, temperature=0.2)
                m = re.search(r"<svg[\s\S]*?</svg>", raw or "", re.IGNORECASE)
                if not m:
                    logger.warning(
                        "native SVG provider: no <svg> found in LLM output for slide %s (idx=%d)",
                        slide_item.id, idx,
                    )
                    return None
                # Validation / normalisation / persistence are handled by native_restyle.
                return m.group(0)

            # Cover-type pages stay as a high-visual poster image (mixed mode)
            poster_ids: list[str] = [
                s.id
                for s in ready_slides
                if s.page_role == "封面页"
                and s.generated_image_path
                and Path(s.generated_image_path).exists()
            ]

            result = export_native_restyle_pptx(
                ready_slides,
                out_path,
                options=project.options,
                title=project.name,
                font_face=brand_font,
                svg_provider=_svg_for,
                brand_background=brand_bg_path,
                poster_page_ids=poster_ids,
                progress_cb=progress_cb,
                layout_resolver=infer_layout_tag,
            )
            if result is None:
                raise RuntimeError("export_native_restyle_pptx returned no result")

            # Write native SVG cache pointers back to project.pages via atomic mutation
            svg_updates = {
                s.id: (getattr(s, "native_svg_key", None), getattr(s, "native_svg_path", None))
                for s in ready_slides
                if getattr(s, "native_svg_key", None) or getattr(s, "native_svg_path", None)
            }
            if svg_updates:
                def _save_native_ptrs(latest: Project) -> Project:
                    for page in latest.pages:
                        if page.id in svg_updates:
                            k_val, p_val = svg_updates[page.id]
                            page.native_svg_key = k_val
                            page.native_svg_path = p_val
                    return latest

                self.store.mutate_project(project_id, _save_native_ptrs)

            saved = _stamp_logo_if_configured(result.pptx_path)

            # Re-audit the FINAL file (after logo stamping), not the intermediate one.
            bg_indices = [
                i + 1
                for i, s in enumerate(ready_slides)
                if brand_bg_path is not None and s.id not in poster_ids
            ]
            final_audit = audit_native_pptx(
                saved,
                expected_slides=len(ready_slides),
                expected_notes=sum(1 for s in ready_slides if (s.speaker_notes or "").strip()) or None,
                poster_slides=[i + 1 for i, s in enumerate(ready_slides) if s.id in poster_ids],
                background_slides=bg_indices,
            )
            # Carry over SVG-fallback warnings from the pipeline audit.
            for warn in result.audit.warnings:
                if warn not in final_audit.warnings:
                    final_audit.warnings.append(warn)

            # Persist audit report next to the export for QA visibility
            audit_path = exports_dir / f"{saved.stem}_audit.json"
            try:
                import json as _json

                audit_path.write_text(
                    _json.dumps(final_audit.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                logger.warning("native_restyle: cannot write audit report %s: %s", audit_path, exc)

            if not final_audit.ok():
                logger.warning("native_restyle audit issues for %s: %s", saved.name, final_audit.issues)

            return saved

        if mode == "poster_layer_pptx":
            # 海报分层可编辑导出：整页 2K 原图（100% 视觉）+ 文字区透明挖空 + 原生可编辑文本框
            out_path = exports_dir / f"{safe_title}_poster_layer_{ts}.pptx"

            def _ocr_for(slide_item: SlideCard, poster_bytes: bytes) -> list:
                items = list(slide_item.ocr_items or [])
                if items:
                    return items
                if self.gemini is None:
                    return []
                try:
                    items = extract_slide_ocr(
                        self.gemini, poster_bytes, aspect_ratio=project.options.aspect_ratio
                    )
                    slide_item.ocr_items = items
                    return items
                except Exception as exc:
                    logger.warning("poster_layer OCR failed for slide %s: %s", slide_item.id, exc)
                    return []

            result = export_poster_layer_pptx(
                ready_slides,
                out_path,
                options=project.options,
                title=project.name,
                font_face=brand_font,
                ocr_provider=_ocr_for,
                progress_cb=progress_cb,
            )
            saved = _stamp_logo_if_configured(result.pptx_path)
            try:
                import json as _json
                final_audit = audit_poster_layer_pptx(
                    saved,
                    expected_slides=len(ready_slides),
                    expected_notes=sum(1 for s in ready_slides if (s.speaker_notes or "").strip()) or None,
                )
                audit_path = exports_dir / f"{saved.stem}_audit.json"
                audit_path.write_text(
                    _json.dumps(final_audit.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                logger.warning("poster_layer: cannot write audit report: %s", exc)
            ocr_updates = {s.id: s.ocr_items for s in ready_slides if s.ocr_items}
            if ocr_updates:
                def _save_poster_ocr(latest: Project) -> Project:
                    for page in latest.pages:
                        if page.id in ocr_updates and not page.ocr_items:
                            page.ocr_items = ocr_updates[page.id]
                    return latest

                self.store.mutate_project(project_id, _save_poster_ocr)
            return saved

        if mode == "template_pptx":
            from .template_engine import export_template_deck_pptx

            out_path = exports_dir / f"{safe_title}_template_{ts}.pptx"
            if progress_cb:
                progress_cb(1, 2, "正在按原生商业模板直出 PPTX…")
            master_pptx = (
                brand_kit.master_pptx_path
                if (brand_kit and getattr(brand_kit, "master_pptx_path", None))
                else None
            )
            saved_pptx = export_template_deck_pptx(
                ready_slides,
                out_path,
                options=project.options,
                title=project.name,
                font_face=brand_font,
                master_pptx_path=master_pptx,
            )
            saved_pptx = _stamp_logo_if_configured(saved_pptx)
            if progress_cb:
                progress_cb(2, 2, "模板直出 PPTX 导出完成！")
            return saved_pptx

        if mode == "image_pptx":
            out_path = exports_dir / f"{safe_title}_image_{ts}.pptx"
            imgs = [Path(s.generated_image_path).read_bytes() for s in ready_slides if s.generated_image_path]
            saved_pptx = export_image_pptx(imgs, out_path, aspect_ratio=project.options.aspect_ratio, title=project.name)
            notes = [s.speaker_notes for s in ready_slides if s.generated_image_path]
            if any(n.strip() for n in notes):
                inject_speaker_notes_to_pptx(saved_pptx, notes)
            return _stamp_logo_if_configured(saved_pptx)

        if mode == "pdf":
            out_path = exports_dir / f"{safe_title}_{ts}.pdf"
            imgs = [Path(s.generated_image_path).read_bytes() for s in ready_slides if s.generated_image_path]
            return export_pdf(imgs, out_path, aspect_ratio=project.options.aspect_ratio)

        if mode == "delivery_pack":
            import zipfile as _zipfile

            pack_path = exports_dir / f"{safe_title}_delivery_pack_{ts}.zip"
            imgs = [Path(s.generated_image_path).read_bytes() for s in ready_slides if s.generated_image_path]
            if progress_cb:
                progress_cb(1, 3, "正在打包可编辑 PPTX…")
            pptx_path = self.export_project(
                project_id,
                mode="native_layered_pptx",
                page_ids=page_ids,
                use_ai_inpaint=use_ai_inpaint,
            )
            if progress_cb:
                progress_cb(2, 3, "正在生成审阅高清 PDF 与演讲提词卡…")
            pdf_path = export_pdf(imgs, exports_dir / f"{safe_title}_pack_{ts}.pdf", aspect_ratio=project.options.aspect_ratio) if imgs else None
            teleprompter_md = export_teleprompter_markdown(project.name, ready_slides)
            with _zipfile.ZipFile(pack_path, "w", _zipfile.ZIP_DEFLATED) as zf:
                zf.write(pptx_path, arcname=f"{safe_title}_可编辑版.pptx")
                if pdf_path and pdf_path.exists():
                    zf.write(pdf_path, arcname=f"{safe_title}_审阅高清版.pdf")
                zf.writestr(f"{safe_title}_演讲提词卡.md", teleprompter_md.encode("utf-8"))
            if progress_cb:
                progress_cb(3, 3, "交付套件打包完成！")
            return pack_path

        # Editable / Native Layered PPTX (4-way concurrent per-slide OCR & erasure, preserving exact order):
        #   - Route 1: Hybrid Native Table/Cards + RGBA Transparent Cutouts
        #   - Route 2: 100% Native PPTX Vector Shapes compiled from SVG
        #   - Route 3: Raster OCR -> Container-Safe Erasure -> Native Textbox Assembly
        total = len(ready_slides)
        results: list[Optional[dict]] = [None] * total
        w_in, h_in = slide_dimensions_inches(project.options.aspect_ratio)
        prog_lock = threading.Lock()
        done_count = 0

        def _merge_export_slide(slide_item: SlideCard) -> None:
            def _mut(latest: Project) -> Project:
                for pg in latest.pages:
                    if pg.id == slide_item.id:
                        pg.ocr_items = list(slide_item.ocr_items)
                        pg.erased_image_path = slide_item.erased_image_path
                        if slide_item.reconstruct_spec is not None:
                            pg.reconstruct_spec = slide_item.reconstruct_spec
                        break
                return latest

            self.store.mutate_project(project_id, _mut)

        def _blank_canvas_bytes(canvas_hex: str = "#FFFFFF") -> bytes:
            cw = max(640, int(round(w_in * 144)))
            ch = max(360, int(round(h_in * 144)))
            hex_clean = (canvas_hex or "#FFFFFF").strip().lstrip("#")
            if len(hex_clean) == 3:
                hex_clean = "".join(c * 2 for c in hex_clean)
            try:
                rgb = (int(hex_clean[0:2], 16), int(hex_clean[2:4], 16), int(hex_clean[4:6], 16))
            except Exception:
                rgb = (255, 255, 255)
            buf = io.BytesIO()
            Image.new("RGB", (cw, ch), rgb).save(buf, format="JPEG", quality=90)
            return buf.getvalue()

        def _process_export_slide(idx: int, slide: SlideCard) -> None:
            nonlocal done_count
            has_img = bool(slide.generated_image_path and Path(slide.generated_image_path).exists())
            preview_bytes = (
                Path(slide.generated_image_path).read_bytes() if has_img and slide.generated_image_path else None
            )
            has_hybrid = bool(slide.hybrid_spec)
            has_svg = bool(slide.svg_path and Path(slide.svg_path).exists())

            # Reconstruct route: 100% editable native rebuild from the effect image
            if mode == "reconstruct_pptx":
                spec = slide.reconstruct_spec
                if spec is not None:
                    saved_bg_path = spec.get("background_image_path")
                    if saved_bg_path and Path(str(saved_bg_path)).exists():
                        bg_bytes = Path(str(saved_bg_path)).read_bytes()
                    elif preview_bytes is not None:
                        bg_bytes = self._build_reconstruct_background(slide, preview_bytes, project.options)
                    else:
                        bg_bytes = _blank_canvas_bytes(str(spec.get("canvas") or "#FFFFFF"))
                    results[idx] = {
                        "reconstruct_spec": spec,
                        "background_image_bytes": bg_bytes,
                    }
                    with prog_lock:
                        done_count += 1
                        if progress_cb:
                            progress_cb(done_count, total, f"已完成第 {idx + 1} 页（原生重建，{done_count}/{total}）")
                    return
                if preview_bytes is None:
                    logger.warning("Skipping reconstruct_pptx slide %s: no spec or generated image", slide.id)
                    with prog_lock:
                        done_count += 1
                    return
                # fall back: lazily reconstruct slides that have not been reverse-engineered yet
                with prog_lock:
                    if progress_cb:
                        progress_cb(done_count, total, f"并发处理中（{done_count}/{total}）：逆向重建第 {idx + 1} 页…")
                slide_item = slide
                if not slide_item.ocr_items:
                    slide_item.ocr_items = extract_slide_ocr(self.gemini, preview_bytes, aspect_ratio=project.options.aspect_ratio)
                else:
                    slide_item.ocr_items = refine_ocr_items_from_pixels(preview_bytes, slide_item.ocr_items, slide_w_in=w_in, slide_h_in=h_in)

                def _save_recon(tag: str, raw: bytes) -> Path:
                    return self.store.save_unique_bytes(project.id, "assets", f"{slide_item.id}_{tag}", "jpg" if tag.endswith("jpeg") else "png", raw)

                spec, _bg = reconstruct_slide_from_image(
                    gemini=self.gemini,
                    image_bytes=preview_bytes,
                    ocr_items=slide_item.ocr_items,
                    title=slide_item.title,
                    save_asset_fn=_save_recon,
                    aspect_ratio=project.options.aspect_ratio,
                    image_size=project.options.image_size,
                )
                slide_item.reconstruct_spec = spec
                _merge_export_slide(slide_item)
                results[idx] = {"reconstruct_spec": spec, "background_image_bytes": _bg}
                with prog_lock:
                    done_count += 1
                    if progress_cb:
                        progress_cb(done_count, total, f"已完成第 {idx + 1} 页（原生重建，{done_count}/{total}）")
                return

            use_hybrid = has_hybrid and (
                slide.render_mode == "hybrid_layered"
                or (mode == "native_layered_pptx" and slide.render_mode != "vector_svg")
                or (not has_img and not has_svg)
            )
            use_svg = (not use_hybrid) and has_svg and (
                slide.render_mode == "vector_svg"
                or mode == "native_layered_pptx"
                or not has_img
            )

            if use_hybrid:
                results[idx] = {
                    "hybrid_spec": slide.hybrid_spec,
                    "image_bytes": preview_bytes,
                }
                with prog_lock:
                    done_count += 1
                    if progress_cb:
                        progress_cb(done_count, total, f"已完成第 {idx + 1} 页（原生表格+透明插画，{done_count}/{total}）")
                return

            if use_svg and slide.svg_path:
                results[idx] = {
                    "svg_text": Path(slide.svg_path).read_text(encoding="utf-8"),
                    "image_bytes": preview_bytes,
                }
                with prog_lock:
                    done_count += 1
                    if progress_cb:
                        progress_cb(done_count, total, f"已完成第 {idx + 1} 页（100%原生矢量，{done_count}/{total}）")
                return

            if not has_img or not slide.generated_image_path:
                logger.warning("Skipping export slide %s: no raster image, SVG, or hybrid_spec", slide.id)
                with prog_lock:
                    done_count += 1
                return

            gen_path = Path(slide.generated_image_path)
            img_bytes = preview_bytes if preview_bytes is not None else gen_path.read_bytes()

            # Auto-invalidate stale erased/OCR cache if generated slide is newer than cached erased image
            if slide.erased_image_path and Path(slide.erased_image_path).exists():
                if Path(slide.erased_image_path).stat().st_mtime + 0.5 < gen_path.stat().st_mtime:
                    slide.erased_image_path = None
                    slide.ocr_items = []

            if not slide.ocr_items:
                with prog_lock:
                    if progress_cb:
                        progress_cb(done_count, total, f"并发处理中（{done_count}/{total}）：正在识字第 {idx + 1} 页…")
                slide.ocr_items = extract_slide_ocr(
                    self.gemini, img_bytes, aspect_ratio=project.options.aspect_ratio
                )
                # Persist OCR checkpoint immediately so network drop before erasure never wastes OCR
                _merge_export_slide(slide)
            else:
                slide.ocr_items = refine_ocr_items_from_pixels(
                    img_bytes, slide.ocr_items, slide_w_in=w_in, slide_h_in=h_in
                )

            erased_bytes: Optional[bytes] = None
            if slide.erased_image_path and Path(slide.erased_image_path).exists():
                erased_bytes = Path(slide.erased_image_path).read_bytes()
            else:
                with prog_lock:
                    if progress_cb:
                        progress_cb(done_count, total, f"并发处理中（{done_count}/{total}）：正在擦字第 {idx + 1} 页…")
                erased_bytes = erase_slide_text(
                    self.gemini,
                    img_bytes,
                    slide.ocr_items,
                    aspect_ratio=project.options.aspect_ratio,
                    image_size=project.options.image_size,
                    use_ai_inpaint=use_ai_inpaint,
                )
                saved_erased = self.store.save_unique_bytes(
                    project.id, "erased", f"clean_{slide.id}", "png", erased_bytes
                )
                slide.erased_image_path = str(saved_erased)

            _merge_export_slide(slide)
            results[idx] = {
                "image_bytes": img_bytes,
                "ocr_items": slide.ocr_items,
                "ocr_refined": True,
                "erased_image_bytes": erased_bytes,
            }
            with prog_lock:
                done_count += 1
                if progress_cb:
                    progress_cb(done_count, total, f"已完成第 {idx + 1} 页（{done_count}/{total}）")

        workers = max(1, min(self.settings.max_concurrency or 4, total))
        if workers == 1:
            for idx, slide in enumerate(ready_slides):
                _process_export_slide(idx, slide)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_process_export_slide, idx, slide) for idx, slide in enumerate(ready_slides)]
                for fut in as_completed(futures):
                    fut.result()

        payload: list[dict] = [r for r in results if r is not None]
        if not payload:
            raise ValueError("没有可用于导出的有效页面数据。")

        notes_list = [s.speaker_notes for s in ready_slides]
        if mode == "reconstruct_pptx":
            out_path = exports_dir / f"{safe_title}_reconstruct_{ts}.pptx"
            saved_pptx = export_reconstructed_pptx(
                payload,
                out_path,
                options=project.options,
                title=project.name,
                font_face=brand_font or ("Arial" if project.options.language == "en" else "微软雅黑"),
            )
            if any(n.strip() for n in notes_list):
                inject_speaker_notes_to_pptx(saved_pptx, notes_list)
            return _stamp_logo_if_configured(saved_pptx)

        tag = "native_layered" if mode == "native_layered_pptx" else "editable"
        out_path = exports_dir / f"{safe_title}_{tag}_{ts}.pptx"
        saved_pptx = export_editable_pptx(
            payload,
            out_path,
            options=project.options,
            title=project.name,
            gemini=self.gemini,
            use_ai_inpaint=use_ai_inpaint,
            font_face=brand_font,
            progress_cb=progress_cb,
        )
        if any(n.strip() for n in notes_list):
            inject_speaker_notes_to_pptx(saved_pptx, notes_list)
        return _stamp_logo_if_configured(saved_pptx)

    # -----------------------------------------------------------------------
    # Non-Destructive Trial Drafts (Test style / aspect / brand changes before saving)
    # -----------------------------------------------------------------------

    def _build_trial_draft(
        self,
        project: Project,
        *,
        page_ids: Optional[Sequence[str]],
        options: Optional[DeckOptions] = None,
        brand_kit_id: Optional[str] = None,
        brand_kit_id_explicit: bool = False,
        style_gene_override: Optional[StyleGene] = None,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        """Render selected slides with candidate style/aspect/brand in isolation without mutating the project."""
        from .schemas import TrialDraft

        trial_id = f"tr_{uuid.uuid4().hex[:10]}"
        candidate_opts = (options or project.options).model_copy(deep=True)
        if brand_kit_id_explicit:
            candidate_kit_id = brand_kit_id
        else:
            candidate_kit_id = brand_kit_id if brand_kit_id is not None else getattr(project, "brand_kit_id", None)
        candidate_gene = style_gene_override if style_gene_override is not None else project.style_gene

        # Build an isolated shallow clone sharing the same pages text, but isolated visual output paths
        clone_pages: list[SlideCard] = []
        wanted_ids = set(page_ids) if page_ids else None
        for p in project.pages:
            w = p.model_copy(deep=True)
            w.generated_image_path = None
            w.erased_image_path = None
            w.svg_path = None
            w.hybrid_spec = None
            w.status = "idle"
            w.error = None
            clone_pages.append(w)

        clone = project.model_copy(deep=True)
        clone.id = project.id
        clone.options = candidate_opts
        clone.brand_kit_id = candidate_kit_id
        clone.style_gene = candidate_gene
        clone.pages = clone_pages
        clone.anchor_locked = False
        clone.global_blueprint = build_global_blueprint(
            clone.pages[0].title if clone.pages else clone.name,
            candidate_opts,
            candidate_gene,
        )

        targets = [p for p in clone.pages if wanted_ids is None or p.id in wanted_ids]
        if not targets:
            targets = clone.pages[:2]

        # Run generation against a proxy store so all intermediate PNG/SVG/RGBA files stay under trial/<trial_id>/
        trial_proxy_engine = PPTWorkflowEngine(
            self.settings,
            store=_TrialStoreProxy(self.store, project.id, trial_id),  # type: ignore[arg-type]
            gemini=self.gemini,
        )

        images: dict[str, str] = {}
        rendered_summaries: list[dict[str, Any]] = []
        total = len(targets)
        for i, slide in enumerate(targets):
            idx = clone.pages.index(slide)
            if progress_cb:
                progress_cb(f"正在试跑样张 {i + 1}/{total}：{slide.title}", i, total)
            try:
                trial_proxy_engine._generate_single_slide_internal(clone, slide, idx)
                if slide.generated_image_path and Path(slide.generated_image_path).exists():
                    images[slide.id] = slide.generated_image_path
                rendered_summaries.append(
                    {
                        "page_id": slide.id,
                        "title": slide.title,
                        "resolved_render_mode": slide.resolved_render_mode,
                        "render_mode_reason": slide.render_mode_reason,
                    }
                )
            except Exception as exc:
                logger.exception("Trial draft slide %s failed", slide.id)
                rendered_summaries.append(
                    {
                        "page_id": slide.id,
                        "title": slide.title,
                        "resolved_render_mode": slide.resolved_render_mode,
                        "render_mode_reason": slide.render_mode_reason,
                        "error": str(exc),
                    }
                )

        draft = TrialDraft(
            id=trial_id,
            page_ids=[p.id for p in targets],
            options=candidate_opts,
            brand_kit_id=candidate_kit_id,
            style_gene=candidate_gene,
            images=images,
            summary={
                "preset_style": candidate_opts.preset_style,
                "aspect_ratio": candidate_opts.aspect_ratio,
                "image_size": candidate_opts.image_size,
                "use_smart_color": candidate_opts.use_smart_color,
                "color_palette": candidate_opts.color_palette.model_dump(),
                "brand_kit_id": candidate_kit_id,
                "pages": rendered_summaries,
            },
        )
        return draft.model_dump()

    def cleanup_trial_files(self, project_id: str, trial_id: str) -> None:
        """Delete isolated artifacts for a pruned or discarded trial draft."""
        try:
            validate_safe_id(trial_id, "trial_id")
            trial_base = self.store.subdir(project_id, "trial")
            target = (trial_base / trial_id).resolve()
            if is_within_dir(target, trial_base) and target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
        except Exception as exc:
            logger.warning("Failed to clean up trial files %s/%s: %s", project_id, trial_id, exc)

    def delete_trial_draft(self, project_id: str, trial_id: str) -> None:
        def _mut(latest: Project) -> Project:
            latest.trial_drafts = [d for d in (latest.trial_drafts or []) if d.get("id") != trial_id]
            return latest

        self.store.mutate_project(project_id, _mut)
        self.cleanup_trial_files(project_id, trial_id)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _upsert_project(
        self,
        *,
        project_id: Optional[str],
        name: str,
        pages: list[SlideCard],
        options: DeckOptions,
        style_gene: Optional[StyleGene],
    ) -> Project:
        if project_id:
            existing = self.store.load_project(project_id)
            if existing is not None:
                existing.pages.extend(pages)
                return existing
        blueprint = build_global_blueprint(pages[0].title if pages else name, options, style_gene)
        return Project(
            name=name,
            global_blueprint=blueprint,
            options=options,
            style_gene=style_gene,
            pages=pages,
        )
