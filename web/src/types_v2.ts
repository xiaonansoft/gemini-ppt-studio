export type RenderMode = "auto" | "vector_svg" | "hybrid_layered" | "raster_editable";
export type ResolvedRenderMode = "vector_svg" | "hybrid_layered" | "raster_editable";

export type VersionAction =
  | "generate"
  | "inpaint"
  | "upscale_4k"
  | "photo_restore"
  | "extract_bg"
  | "svg_layer"
  | "hybrid_layer"
  | "reconstruct_layer"
  | "manual_upload"
  | "rollback";

export type JobStage =
  | "queued"
  | "planning"
  | "pdf_render"
  | "vision_extract"
  | "image_gen"
  | "photo_restore"
  | "inpainting"
  | "upscale_4k"
  | "layer_reconstruct"
  | "pptx_build"
  | "qa_audit"
  | "completed"
  | "failed";

export interface SlideVersion {
  id: string;
  created_at: number;
  action: VersionAction;
  image_path: string;
  image_url?: string;
  thumbnail_path?: string | null;
  resolution: string;
  prompt_note: string;
  render_mode?: string | null;
  parent_version_id?: string | null;
}

export interface EditableLayerBox {
  id: string;
  kind: "title" | "subtitle" | "body" | "table" | "chart" | "image" | "badge";
  text: string;
  x: number; // 0..1000
  y: number;
  w: number;
  h: number;
  font_size_pt?: number | null;
  confidence: number;
  overflow_risk: boolean;
}

export interface DeckQAIssue {
  page_num: number;
  page_id?: string | null;
  severity: "info" | "warning" | "error";
  category:
    | "color_drift"
    | "text_garbled"
    | "layout_overflow"
    | "style_inconsistency"
    | "low_contrast"
    | "missing_asset";
  summary: string;
  suggested_action: string;
}

export interface DeckQAReport {
  created_at: number;
  overall_score: number;
  contact_sheet_path?: string | null;
  issues: DeckQAIssue[];
  summary: string;
}

export interface BrandKit {
  id: string;
  name: string;
  description: string;
  preset_style: string;
  main_color: string;
  secondary_color: string;
  accent_color: string;
  background_color: string;
  font_family: string;
  logo_path?: string | null;
  logo_url?: string | null;
  has_master_pptx?: boolean;
  master_pptx_name?: string;
  reference_image_path?: string | null;
  reference_image_url?: string | null;
  page_prompts?: Record<string, string>;
  logo_position: "top-left" | "top-right" | "bottom-left" | "bottom-right" | "none";
  header_safe_pct: number;
  footer_safe_pct: number;
  style_prompt: string;
  forbidden_elements: string[];
  style_gene?: Record<string, any>;
  created_at?: number;
  updated_at?: number;
}

export interface JobProgressEvent {
  job_id: string;
  project_id: string;
  kind: string;
  status: "queued" | "running" | "completed" | "failed" | "partial";
  stage: JobStage;
  done: number;
  total: number;
  page_id?: string | null;
  page_num?: number | null;
  message: string;
  failed_page_ids: string[];
  result?: Record<string, any> | null;
  error?: string | null;
  timestamp: number;
}

export interface CostEstimate {
  page_count: number;
  image_calls: number;
  vision_calls: number;
  upscale_calls: number;
  estimated_seconds: number;
  provider_plan: Record<string, string>;
  mode_breakdown: Record<string, number>;
  tips: string[];
}

export interface MarkdownPreviewSlide {
  page_num: number;
  page_role: string;
  title: string;
  content_preview: string;
  char_count: number;
  has_table: boolean;
  render_mode: string;
  resolved_render_mode: ResolvedRenderMode;
  render_mode_reason: string;
  has_speaker_notes: boolean;
  speaker_notes_preview: string;
  has_custom_prompt: boolean;
}

export interface MarkdownPreviewResult {
  is_structured: boolean;
  meta: Record<string, string>;
  slide_count: number;
  notes_coverage: {
    with_notes: number;
    total: number;
    ratio: number;
  };
  mode_distribution: Record<string, number>;
  warnings: string[];
  slides: MarkdownPreviewSlide[];
}
