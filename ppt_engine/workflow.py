"""High-level orchestration engine implementing all 5 creation workflows, studio editing, and editable PPTX export."""

from __future__ import annotations

import logging
import random
import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Literal, Optional, Sequence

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
    slide_dimensions_inches,
)
from .gemini_client import GeminiService
from .hybrid_composer import generate_hybrid_layered_slide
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
    parse_structured_ppt_markdown,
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
from .storage import ProjectStore

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[str, int, int], None]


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
        opts = options or DeckOptions()
        prompt = build_outline_prompt(
            theme=theme,
            page_count=max(2, min(40, page_count)),
            requirements=requirements,
            language=opts.language,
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

        parsed_md = parse_structured_ppt_markdown(raw_md)
        meta = parsed_md.meta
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
        if len(parsed_md.slides) >= 2:
            final_pages: list[SlideCard] = []
            total = len(parsed_md.slides)
            for idx, sp in enumerate(parsed_md.slides):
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

        effective_md = parsed_md.cleaned_body or raw_md
        chunks = chunk_text_lossless(effective_md, max_chars=6000)
        raw_slides = []
        for idx, chunk in enumerate(chunks):
            prompt = build_text_split_prompt(chunk, idx, len(chunks))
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
        project.style_gene = gene
        if palette is not None:
            project.options.color_palette = palette
            project.options.use_smart_color = False
        project.global_blueprint = build_global_blueprint(
            project.pages[0].title if project.pages else project.name,
            project.options,
            gene,
        )
        self.store.save_project(project)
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
        restorable = [a for a in assets if a.type not in ("logo", "map") and a.cropped_path]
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

        # Route A: Hybrid Native Layered Slide (Native PPT Table/Cards + Nano Banana 3 RGBA Transparent Cutout)
        if slide.type == "text" and slide.render_mode == "hybrid_layered" and section_master_bytes is None and not has_bg:
            transparent_hint = (slide.layer_plan.transparent_asset_prompt if slide.layer_plan else "") or ""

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
            slide.generated_image_path = str(out_path)
            slide.erased_image_path = None
            slide.ocr_items = []
            slide.status = "done"
            slide.error = None
            return slide

        # Fast-path: Section Divider 1-master-to-many text-only replacement!
        if section_master_bytes is not None and not has_bg:
            reuse_prompt = build_section_divider_reuse_prompt(slide.title, slide.content)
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
                extracted_text, extracted_assets = self._prepare_optimization_assets(project.id, slide)
                slide.extracted_assets = extracted_assets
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
            if slide.type == "text" and slide.render_mode == "vector_svg" and not has_bg:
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
                slide.hybrid_spec = None
                slide.erased_image_path = None
                slide.ocr_items = []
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
        slide.erased_image_path = None
        slide.ocr_items = []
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

        # Ensure unified global visual DNA & seed
        if not project.global_blueprint or project.options.seed is None:
            first_title = project.pages[0].title if project.pages else project.name
            project.global_blueprint = build_global_blueprint(first_title, project.options, project.style_gene)
            project.options.seed = random.randint(100000, 999999)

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

        for _, p in targets:
            p.status = "generating"
            p.error = None
        self.store.save_project(project)

        # Split section dividers (1-master-to-many) from normal slides
        existing_section_master = next(
            (
                p
                for p in project.pages
                if p.page_role == "章节过渡页"
                and p.render_mode not in ("vector_svg", "hybrid_layered")
                and p.generated_image_path
                and Path(p.generated_image_path).exists()
                and not (p.bg_image_path or project.options.bg_image_path)
            ),
            None,
        )
        section_targets = [
            (i, p)
            for i, p in targets
            if p.page_role == "章节过渡页"
            and p.render_mode not in ("vector_svg", "hybrid_layered")
            and not (p.bg_image_path or project.options.bg_image_path)
        ]
        normal_targets = [(i, p) for i, p in targets if (i, p) not in section_targets]

        completed = 0
        total_work = len(targets)

        def _notify(msg: str) -> None:
            if progress_cb:
                progress_cb(msg, completed, total_work)

        def _run_normal(order_idx: int, slide_idx: int, slide: SlideCard) -> None:
            nonlocal completed
            if order_idx > 0 and self.settings.stagger_seconds > 0:
                time.sleep(min(order_idx * self.settings.stagger_seconds, 12.0))
            _notify(f"正在生成第 {slide_idx + 1} 页（{slide.page_role}）：{slide.title}")
            try:
                self._generate_single_slide_internal(project, slide, slide_idx)
            except Exception as exc:
                logger.exception("Slide %s generation failed", slide.id)
                slide.status = "error"
                slide.error = str(exc)
            completed += 1
            self.store.save_project(project)
            _notify(f"已完成第 {slide_idx + 1} 页（{completed}/{total_work}）")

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
                _notify(f"正在生成章节过渡页母版（第 {first_idx + 1} 页）…")
                try:
                    self._generate_single_slide_internal(project, first_slide, first_idx)
                    if first_slide.generated_image_path:
                        master_bytes = Path(first_slide.generated_image_path).read_bytes()
                except Exception as exc:
                    first_slide.status = "error"
                    first_slide.error = str(exc)
                completed += 1
                self.store.save_project(project)

            for s_idx, s_slide in remaining:
                _notify(f"正在基于过渡页母版替换第 {s_idx + 1} 页文字…")
                try:
                    self._generate_single_slide_internal(
                        project, s_slide, s_idx, section_master_bytes=master_bytes
                    )
                except Exception as exc:
                    s_slide.status = "error"
                    s_slide.error = str(exc)
                completed += 1
                self.store.save_project(project)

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

        return self.store.save_project(project)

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

    def studio_ocr_slide(self, project_id: str, page_id: str, force: bool = False) -> list[OCRTextItem]:
        project, slide, img_bytes = self._get_slide_with_image(project_id, page_id)
        if slide.ocr_items and not force:
            return slide.ocr_items
        items = extract_slide_ocr(self.gemini, img_bytes, aspect_ratio=project.options.aspect_ratio)
        slide.ocr_items = items
        self.store.save_project(project)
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
        slide.erased_image_path = None
        slide.ocr_items = []
        self.store.save_project(project)
        return slide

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
        slide.erased_image_path = None
        slide.ocr_items = []
        self.store.save_project(project)
        return slide

    def studio_replace_text(self, project_id: str, page_id: str, updated_items: Sequence[OCRTextItem]) -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        changes = [
            (it.original_text.strip(), it.new_text.strip())
            for it in updated_items
            if it.original_text.strip() != it.new_text.strip()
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
        slide.erased_image_path = None
        slide.ocr_items = []
        self.store.save_project(project)
        return slide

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
        self.store.save_project(project)
        return slide

    def studio_upscale_slide(self, project_id: str, page_id: str, target_size: str = "4K") -> SlideCard:
        project, slide, base_bytes = self._get_slide_with_image(project_id, page_id)
        up_bytes = self.gemini.upscale_image(base_bytes, target_size=target_size)
        out = self.store.save_unique_bytes(project.id, "slides", f"up4k_{slide.id}", "png", up_bytes)
        slide.generated_image_path = str(out)
        slide.erased_image_path = None
        self.store.save_project(project)
        return slide

    def apply_recommended_layer_modes(self, project_id: str) -> Project:
        """Switch every text slide in the project to its AI-recommended native layering render_mode."""
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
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
        return self.store.save_project(project)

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
        if png_bytes:
            png_path = self.store.save_unique_bytes(project.id, "slides", f"layered_{slide.id}", "png", png_bytes)
            slide.generated_image_path = str(png_path)
            # Invalidate stale OCR & erased background whenever the slide raster image changes!
            slide.erased_image_path = None
            slide.ocr_items = []
        if set_render_mode:
            slide.render_mode = "vector_svg"
        slide.status = "done"
        self.store.save_project(project)
        return slide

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
        slide.generated_image_path = str(png_path)
        slide.render_mode = "hybrid_layered"
        slide.erased_image_path = None
        slide.ocr_items = []
        slide.status = "done"
        slide.error = None
        self.store.save_project(project)
        return slide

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

        spec, bg_bytes = reconstruct_slide_from_image(
            gemini=self.gemini,
            image_bytes=img_bytes,
            ocr_items=slide.ocr_items,
            title=slide.title,
            save_asset_fn=_save,
            extra_hint=extra_hint,
        )
        slide.reconstruct_spec = spec
        slide.status = "done"
        slide.error = None
        self.store.save_project(project)
        return slide

    def studio_apply_reconstructed_spec(self, project_id: str, page_id: str) -> SlideCard:
        """Apply the OCR text edits onto an already stored reconstruct_spec (no VLM call)."""
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")
        slide = next((p for p in project.pages if p.id == page_id), None)
        if slide is None:
            raise KeyError(f"页面不存在: {page_id}")
        if not slide.reconstruct_spec:
            raise ValueError("该页面尚未逆向重建。")
        self.store.save_project(project)
        return slide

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
        mode: Literal["editable_pptx", "native_layered_pptx", "reconstruct_pptx", "image_pptx", "pdf"] = "editable_pptx",
        page_ids: Optional[Sequence[str]] = None,
        use_ai_inpaint: bool = True,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Path:
        project = self.store.load_project(project_id)
        if project is None:
            raise KeyError(f"项目不存在: {project_id}")

        id_set = set(page_ids) if page_ids else None

        def _slide_exportable(p: SlideCard) -> bool:
            if id_set is not None and p.id not in id_set:
                return False
            if p.generated_image_path and Path(p.generated_image_path).exists():
                return True
            if mode in ("editable_pptx", "native_layered_pptx"):
                if p.hybrid_spec:
                    return True
                if p.svg_path and Path(p.svg_path).exists():
                    return True
            if mode == "reconstruct_pptx" and p.reconstruct_spec:
                return True
            return False

        ready_slides = [p for p in project.pages if _slide_exportable(p)]
        if not ready_slides:
            raise ValueError("没有已生成的页面可供导出。")

        safe_title = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", project.name).strip("_") or "Gemini_PPT"
        exports_dir = self.store.subdir(project.id, "exports")
        ts = int(time.time())

        if mode == "image_pptx":
            out_path = exports_dir / f"{safe_title}_image_{ts}.pptx"
            imgs = [Path(s.generated_image_path).read_bytes() for s in ready_slides if s.generated_image_path]
            return export_image_pptx(imgs, out_path, aspect_ratio=project.options.aspect_ratio, title=project.name)

        if mode == "pdf":
            out_path = exports_dir / f"{safe_title}_{ts}.pdf"
            imgs = [Path(s.generated_image_path).read_bytes() for s in ready_slides if s.generated_image_path]
            return export_pdf(imgs, out_path, aspect_ratio=project.options.aspect_ratio)

        # Editable / Native Layered PPTX (4-way concurrent per-slide OCR & erasure, preserving exact order):
        #   - Route 1: Hybrid Native Table/Cards + RGBA Transparent Cutouts
        #   - Route 2: 100% Native PPTX Vector Shapes compiled from SVG
        #   - Route 3: Raster OCR -> Container-Safe Erasure -> Native Textbox Assembly
        total = len(ready_slides)
        results: list[Optional[dict]] = [None] * total
        w_in, h_in = slide_dimensions_inches(project.options.aspect_ratio)
        prog_lock = threading.Lock()
        done_count = 0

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
                    results[idx] = {
                        "reconstruct_spec": spec,
                        "background_image_bytes": self._build_reconstruct_background(slide, preview_bytes or b"", project.options),
                    }
                    with prog_lock:
                        done_count += 1
                        if progress_cb:
                            progress_cb(done_count, total, f"已完成第 {idx + 1} 页（原生重建，{done_count}/{total}）")
                    return
                # fall back: lazily reconstruct slides that have not been reverse-engineered yet
                with prog_lock:
                    if progress_cb:
                        progress_cb(done_count, total, f"并发处理中（{done_count}/{total}）：逆向重建第 {idx + 1} 页…")
                slide_item = slide
                if not slide_item.ocr_items:
                    slide_item.ocr_items = extract_slide_ocr(self.gemini, preview_bytes or b"", aspect_ratio=project.options.aspect_ratio)
                else:
                    slide_item.ocr_items = refine_ocr_items_from_pixels(preview_bytes or b"", slide_item.ocr_items, slide_w_in=w_in, slide_h_in=h_in)
                spec, _bg = reconstruct_slide_from_image(
                    gemini=self.gemini,
                    image_bytes=preview_bytes or b"",
                    ocr_items=slide_item.ocr_items,
                    title=slide_item.title,
                )
                slide_item.reconstruct_spec = spec
                results[idx] = {"reconstruct_spec": spec, "background_image_bytes": _bg}
                with prog_lock:
                    done_count += 1
                    self.store.save_project(project)
                    if progress_cb:
                        progress_cb(done_count, total, f"已完成第 {idx + 1} 页（原生重建，{done_count}/{total}）")
                return

            use_hybrid = has_hybrid and (mode == "native_layered_pptx" or slide.render_mode == "hybrid_layered")
            use_svg = (not use_hybrid) and has_svg and (
                mode == "native_layered_pptx" or slide.render_mode == "vector_svg" or not has_img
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

            gen_path = Path(slide.generated_image_path)  # type: ignore[arg-type]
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
                with prog_lock:
                    self.store.save_project(project)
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

            results[idx] = {
                "image_bytes": img_bytes,
                "ocr_items": slide.ocr_items,
                "erased_image_bytes": erased_bytes,
            }
            with prog_lock:
                done_count += 1
                self.store.save_project(project)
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
        self.store.save_project(project)

        if mode == "reconstruct_pptx":
            out_path = exports_dir / f"{safe_title}_reconstruct_{ts}.pptx"
            return export_reconstructed_pptx(
                payload,
                out_path,
                options=project.options,
                title=project.name,
                font_face=("Arial" if project.options.language == "en" else "微软雅黑"),
            )

        tag = "native_layered" if mode == "native_layered_pptx" else "editable"
        out_path = exports_dir / f"{safe_title}_{tag}_{ts}.pptx"
        return export_editable_pptx(
            payload,
            out_path,
            options=project.options,
            title=project.name,
            gemini=self.gemini,
            use_ai_inpaint=use_ai_inpaint,
            progress_cb=progress_cb,
        )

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
