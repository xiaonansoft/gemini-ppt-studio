export type PageRole = "封面页" | "目录页" | "章节过渡页" | "正文页" | "结束页";
export type ConcreteRenderMode = "vector_svg" | "hybrid_layered" | "raster_editable";
export type RenderMode = "auto" | ConcreteRenderMode;
import type { DeckQAReport, EditableLayerBox, SlideVersion } from "./types_v2";
export type AspectRatio = "16:9" | "4:3" | "1:1" | "9:16" | "3:4" | "21:9";
export type ImageSize = "1K" | "2K" | "4K";
export type ThinkingLevel = "minimal" | "medium" | "high";

export interface SlideLayerPlan {
  recommended_mode: ConcreteRenderMode;
  layer_summary: string;
  illustration_placement: "none" | "left" | "right" | "top" | "center_hero";
  transparent_asset_prompt: string;
  native_components: string[];
}

export interface ColorPalette {
  main: string;
  secondary: string;
  accent: string;
}

export interface StyleRegion {
  role: PageRole;
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

export interface StyleGene {
  name: string;
  source_type: "preset" | "upload" | "clone";
  background_tone?: "dark" | "light" | "mixed" | null;
  palette?: ColorPalette | null;
  visual_dna: string;
  reference_image_path?: string | null;
  reference_image_url?: string | null;
  regions: StyleRegion[];
}

export interface VisualAsset {
  type: string;
  type_label: string;
  label: string;
  associated_text: string;
  bounding_box: number[];
  cropped_path?: string | null;
  cropped_url?: string | null;
  enabled?: boolean;
}

export interface SlideComment {
  id: string;
  author: string;
  text: string;
  resolved: boolean;
  created_at: number;
}

export interface ExportHistoryItem {
  filename: string;
  size_bytes: number;
  created_at: number;
  download_url: string;
}

export interface TextRun {
  text: string;
  color: string;
}

export interface OCRTextItem {
  id: string;
  original_text: string;
  new_text: string;
  bounding_box: number[];
  visual_center?: number[] | null;
  font_size: number;
  font_color: string;
  font_weight: "normal" | "bold";
  text_align: "left" | "center" | "right";
  is_multi_line: boolean;
  is_vertical: boolean;
  is_artistic: boolean;
  runs?: TextRun[] | null;
}

export interface DeckOptions {
  language: "zh" | "en";
  aspect_ratio: AspectRatio;
  image_size: ImageSize;
  thinking_level: ThinkingLevel;
  use_google_search: boolean;
  preset_style: string;
  prompt_skill_id?: string;
  custom_style_prompt: string;
  use_smart_color: boolean;
  color_palette: ColorPalette;
  is_solid_background: boolean;
  bg_image_path?: string | null;
  bg_image_url?: string | null;
  seed?: number | null;
}

export interface SlideCard {
  id: string;
  type: "text" | "image";
  page_role?: PageRole | null;
  render_mode?: RenderMode;
  layer_plan?: SlideLayerPlan | null;
  title: string;
  content: string;
  custom_prompt: string;
  source_image_path?: string | null;
  source_image_url?: string | null;
  generated_image_path?: string | null;
  generated_image_url?: string | null;
  erased_image_path?: string | null;
  erased_image_url?: string | null;
  svg_path?: string | null;
  svg_url?: string | null;
  template_spec?: TemplateSlideSpec | null;
  hybrid_spec?: Record<string, any> | null;
  reconstruct_spec?: Record<string, any> | null;
  bg_image_path?: string | null;
  bg_image_url?: string | null;
  asset_paths: string[];
  asset_urls?: string[];
  extracted_assets: VisualAsset[];
  ocr_items: OCRTextItem[];
  status: "idle" | "generating" | "done" | "error";
  error?: string | null;
  speaker_notes?: string;
  resolved_render_mode?: string | null;
  render_mode_reason?: string;
  history?: SlideVersion[];
  active_version_id?: string | null;
  editable_boxes?: EditableLayerBox[];
  qa_warnings?: string[];
  content_dirty?: boolean;
  comments?: SlideComment[];
}

export interface TrialDraft {
  id: string;
  created_at: number;
  page_ids: string[];
  options: DeckOptions;
  brand_kit_id?: string | null;
  style_gene?: StyleGene | null;
  images: Record<string, string>;
  image_urls?: Record<string, string>;
  summary?: {
    preset_style?: string;
    aspect_ratio?: string;
    image_size?: string;
    use_smart_color?: boolean;
    brand_kit_id?: string | null;
    pages?: { page_id: string; title: string; resolved_render_mode?: string; render_mode_reason?: string; error?: string }[];
  };
}

export interface Project {
  id: string;
  name: string;
  created_at: number;
  updated_at: number;
  global_blueprint: string;
  options: DeckOptions;
  style_gene?: StyleGene | null;
  pages: SlideCard[];
  brand_kit_id?: string | null;
  anchor_page_ids?: string[];
  anchor_locked?: boolean;
  qa_report?: DeckQAReport | null;
  trial_drafts?: TrialDraft[];
  previous_saved_snapshot?: { options: DeckOptions; brand_kit_id?: string | null } | null;
}

export interface CuratedPalette {
  id: string;
  name: string;
  colors: ColorPalette;
  desc: string;
}

export interface PromptSkillSummary {
  id: string;
  order: number;
  title: string;
  short_label: string;
  badge: string;
  tagline: string;
  sources: string[];
  recommended_for: string[];
  preset_style: string;
  default_pages: number;
  palette: ColorPalette;
  description: string;
  outline_rules: string;
  split_rules: string;
  visual_rules: string;
  external_script_prompt: string;
}

export interface PromptSkillDetail extends PromptSkillSummary {
  raw_markdown: string;
}

export type AIProvider = "gemini" | "volcengine";

export interface MaskedSettings {
  provider: AIProvider;
  has_api_key: boolean;
  has_gemini_api_key: boolean;
  api_key_masked: string;
  gemini_base_url: string;
  text_model: string;
  vision_model: string;
  image_model: string;
  api_version: string;
  has_ark_api_key: boolean;
  ark_api_key_masked: string;
  ark_base_url: string;
  ark_text_model: string;
  ark_vision_model: string;
  ark_image_model: string;
  allow_cross_provider_ocr?: boolean;
  stagger_seconds: number;
  max_concurrency: number;
  data_dir: string;
}

export interface MetaPayload {
  preset_styles: { name: string; description: string }[];
  curated_palettes: CuratedPalette[];
  prompt_skills?: PromptSkillSummary[];
  page_roles: PageRole[];
  model_options: {
    text: string[];
    vision: string[];
    image: string[];
  };
  ark_model_options?: {
    text: string[];
    vision: string[];
    image: string[];
  };
  settings: MaskedSettings;
}

export type TemplateLayoutId =
  | "cover_hero"
  | "toc_grid"
  | "section_divider"
  | "kpi_cards_3"
  | "comparison_table"
  | "process_timeline"
  | "architecture_stack"
  | "smart_diagram"
  | "screenshot_showcase"
  | "split_media_text"
  | "closing_cta";

export type DiagramKind =
  | "cycle_loop"
  | "hub_orbit"
  | "quadrant_2x2"
  | "pyramid_tiers"
  | "funnel_stages"
  | "chevron_flow"
  | "venn_synergy"
  | "tree_decomposition";

export interface DiagramNode {
  badge: string;
  title: string;
  detail: string;
  metric: string;
}

export interface DiagramSpec {
  kind: DiagramKind;
  center_title: string;
  center_subtitle: string;
  x_axis_left: string;
  x_axis_right: string;
  y_axis_bottom: string;
  y_axis_top: string;
  nodes: DiagramNode[];
}

export interface TemplateArchLayer {
  badge: string;
  name: string;
  modules: string[];
}

export interface TemplateScreenshotItem {
  caption: string;
  asset_path?: string | null;
  asset_url?: string | null;
}

export interface TemplateSlideSpec {
  layout_id: TemplateLayoutId;
  theme_id: string;
  header: {
    kicker: string;
    title: string;
    subtitle: string;
  };
  slots: {
    cards: { metric: string; label: string; detail: string }[];
    bullets: string[];
    table: { headers: string[]; rows: string[][] };
    steps: { step: string; title: string; detail: string }[];
    layers?: TemplateArchLayer[];
    side_pillars?: string[];
    diagram?: DiagramSpec | null;
    screenshots?: TemplateScreenshotItem[];
    illustration: {
      enabled: boolean;
      prompt: string;
      placement: "left" | "right";
      asset_path?: string | null;
      asset_url?: string | null;
    };
    meta_line: string;
    section_num: string;
    callout: string;
  };
  footer_note: string;
  speaker_notes: string;
}

export interface JobState {
  id: string;
  kind: string;
  project_id: string;
  status: "queued" | "running" | "completed" | "failed";
  done: number;
  total: number;
  message: string;
  result?: Record<string, any> | null;
  error?: string | null;
}

export interface StorylineIssue {
  page_id: string;
  page_num: number;
  kind: string;
  severity: "warning" | "info";
  message: string;
  suggestion: string;
}

export interface StorylineSequenceItem {
  page_id: string;
  page_num: number;
  role: PageRole;
  title: string;
  layout_id: TemplateLayoutId | string;
  layout_name: string;
}

export interface MetricConflictItem {
  concept: string;
  message: string;
  variants: {
    value: string;
    normalized: string;
    pages: number[];
    snippets: string[];
  }[];
}

export interface TermVariantGroup {
  group: string;
  message: string;
  recommended: string;
  variants: {
    term: string;
    pages: number[];
    count: number;
  }[];
}

export interface TrackedNumberItem {
  value: string;
  pages: number[];
  count: number;
}

export interface DeckConsistencyReport {
  project_id: string;
  page_count: number;
  storyline: {
    health_score: number;
    issue_count: number;
    issues: StorylineIssue[];
    layout_sequence: StorylineSequenceItem[];
  };
  consistency: {
    conflict_count: number;
    metric_conflicts: MetricConflictItem[];
    term_variants: TermVariantGroup[];
    tracked_numbers: TrackedNumberItem[];
  };
}

export interface SolutionBriefQuestion {
  id: "stance" | "structure_focus" | "locked_anchors";
  label: string;
  options?: string[];
  placeholder?: string;
  default_value: string;
}

export interface SolutionBriefPayload {
  inferred_theme: string;
  doc_summaries: { filename: string; kind: string; char_count: number }[];
  total_doc_chars: number;
  image_count: number;
  image_names: string[];
  extracted_numbers: string[];
  questions: SolutionBriefQuestion[];
}
