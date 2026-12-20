"""V2 extension schemas for Gemini PPT Studio (v0.2 - v0.4 upgrade).

Designed to be mixed into or imported directly by existing `ppt_engine/schemas.py`
without breaking backward compatibility with existing `project.json` files.
All new fields carry safe defaults so legacy projects load seamlessly.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

RenderMode = Literal["auto", "vector_svg", "hybrid_layered", "raster_editable"]
ResolvedRenderMode = Literal["vector_svg", "hybrid_layered", "raster_editable"]
VersionAction = Literal[
    "generate",
    "inpaint",
    "upscale_4k",
    "photo_restore",
    "extract_bg",
    "svg_layer",
    "hybrid_layer",
    "reconstruct_layer",
    "manual_upload",
    "rollback",
]
JobStage = Literal[
    "queued",
    "planning",
    "pdf_render",
    "vision_extract",
    "image_gen",
    "photo_restore",
    "inpainting",
    "upscale_4k",
    "layer_reconstruct",
    "pptx_build",
    "qa_audit",
    "completed",
    "failed",
]


class SlideVersion(BaseModel):
    """Immutable snapshot of a single slide's visual asset & metadata."""

    id: str = Field(default_factory=lambda: f"ver_{uuid.uuid4().hex[:8]}")
    created_at: float = Field(default_factory=time.time)
    action: VersionAction = "generate"
    image_path: str
    thumbnail_path: Optional[str] = None
    resolution: str = "2K"
    prompt_note: str = ""
    render_mode: Optional[str] = None
    parent_version_id: Optional[str] = None


class EditableLayerBox(BaseModel):
    """Normalized bounding box (0..1000) for X-Ray editable layer preview."""

    id: str = Field(default_factory=lambda: f"box_{uuid.uuid4().hex[:6]}")
    kind: Literal["title", "subtitle", "body", "table", "chart", "image", "badge"] = "body"
    text: str = ""
    x: float = Field(ge=0.0, le=1000.0)
    y: float = Field(ge=0.0, le=1000.0)
    w: float = Field(ge=0.0, le=1000.0)
    h: float = Field(ge=0.0, le=1000.0)
    font_size_pt: Optional[float] = None
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    overflow_risk: bool = False


class SlideComment(BaseModel):
    """Per-slide review comment supporting Comment-to-Edit refinement loop."""

    id: str = Field(default_factory=lambda: f"cmt_{uuid.uuid4().hex[:8]}")
    author: str = "评审人"
    text: str
    resolved: bool = False
    created_at: float = Field(default_factory=time.time)


class PageV2Fields(BaseModel):
    """Drop-in fields to add to existing `Page` schema in `ppt_engine/schemas.py`."""

    speaker_notes: str = ""
    render_mode: RenderMode = "auto"
    resolved_render_mode: Optional[ResolvedRenderMode] = None
    render_mode_reason: str = ""
    transparent_asset_prompt: str = ""
    history: list[SlideVersion] = Field(default_factory=list)
    active_version_id: Optional[str] = None
    original_image_path: Optional[str] = None  # For PDF PhotoRestore Before/After slider
    clean_bg_path: Optional[str] = None
    editable_boxes: list[EditableLayerBox] = Field(default_factory=list)
    last_error: Optional[str] = None
    qa_warnings: list[str] = Field(default_factory=list)
    content_dirty: bool = False
    comments: list[SlideComment] = Field(default_factory=list)

    def push_version(
        self,
        image_path: str,
        action: VersionAction = "generate",
        resolution: str = "2K",
        prompt_note: str = "",
        render_mode: Optional[str] = None,
    ) -> SlideVersion:
        """Append a new visual version and mark it active."""
        ver = SlideVersion(
            action=action,
            image_path=image_path,
            resolution=resolution,
            prompt_note=prompt_note,
            render_mode=render_mode or self.resolved_render_mode or self.render_mode,
            parent_version_id=self.active_version_id,
        )
        self.history.append(ver)
        self.active_version_id = ver.id
        return ver

    def rollback_to(self, version_id: str) -> Optional[SlideVersion]:
        """Switch active version pointer to a previous snapshot without deleting history."""
        target = next((v for v in self.history if v.id == version_id), None)
        if not target:
            return None
        self.active_version_id = target.id
        if hasattr(self, "generated_image_path"):
            setattr(self, "generated_image_path", target.image_path)
        return target


class DeckQAIssue(BaseModel):
    page_num: int
    page_id: Optional[str] = None
    severity: Literal["info", "warning", "error"] = "warning"
    category: Literal[
        "color_drift",
        "text_garbled",
        "layout_overflow",
        "style_inconsistency",
        "low_contrast",
        "missing_asset",
    ] = "style_inconsistency"
    summary: str
    suggested_action: str = "建议对该页执行局部重绘或切换为 vector_svg 模式"


class DeckQAReport(BaseModel):
    created_at: float = Field(default_factory=time.time)
    overall_score: int = Field(default=90, ge=0, le=100)
    contact_sheet_path: Optional[str] = None
    issues: list[DeckQAIssue] = Field(default_factory=list)
    summary: str = ""


class BrandKit(BaseModel):
    """Global reusable corporate/personal visual specification persisted in data_dir/brand_kits/."""

    id: str = Field(default_factory=lambda: f"bk_{uuid.uuid4().hex[:8]}")
    name: str
    description: str = ""
    preset_style: str = "简洁商务"
    main_color: str = "#1E3A8A"
    secondary_color: str = "#0F172A"
    accent_color: str = "#0EA5E9"
    background_color: str = "#FFFFFF"
    font_family: str = "PingFang SC"
    logo_path: Optional[str] = None
    logo_position: Literal["top-left", "top-right", "bottom-left", "bottom-right", "none"] = "top-right"
    master_pptx_path: Optional[str] = None
    master_pptx_name: str = ""
    reference_image_path: Optional[str] = None
    page_prompts: dict[str, str] = Field(default_factory=dict)
    header_safe_pct: float = Field(default=8.0, ge=0.0, le=25.0)
    footer_safe_pct: float = Field(default=6.0, ge=0.0, le=20.0)
    style_prompt: str = ""
    forbidden_elements: list[str] = Field(default_factory=lambda: ["水印", "模糊小字", "霓虹渐变"])
    style_gene: dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ProjectV2Fields(BaseModel):
    """Drop-in fields to add to existing `Project` schema in `ppt_engine/schemas.py`."""

    anchor_page_ids: list[str] = Field(default_factory=list)
    anchor_locked: bool = False
    brand_kit_id: Optional[str] = None
    draft_resolution: str = "2K"
    final_resolution: str = "4K"
    qa_report: Optional[DeckQAReport] = None


class JobProgressEvent(BaseModel):
    """Structured SSE event payload pushed to frontend via /api/jobs/{id}/events."""

    job_id: str
    project_id: str
    kind: str
    status: Literal["queued", "running", "completed", "failed", "partial"] = "running"
    stage: JobStage = "queued"
    done: int = 0
    total: int = 0
    page_id: Optional[str] = None
    page_num: Optional[int] = None
    message: str = ""
    failed_page_ids: list[str] = Field(default_factory=list)
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)


class CostEstimate(BaseModel):
    """Pre-flight cost & latency estimator shown before batch generation or 4K export."""

    page_count: int
    image_calls: int
    vision_calls: int
    upscale_calls: int
    estimated_seconds: int
    provider_plan: dict[str, str] = Field(default_factory=dict)
    mode_breakdown: dict[str, int] = Field(default_factory=dict)
    tips: list[str] = Field(default_factory=list)
