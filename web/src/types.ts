export type PageRole = "封面页" | "目录页" | "章节过渡页" | "正文页" | "结束页";
export type ConcreteRenderMode = "vector_svg" | "hybrid_layered" | "raster_editable";
export type RenderMode = "auto" | ConcreteRenderMode;
export type AspectRatio = "16:9" | "4:3" | "1:1" | "9:16" | "3:4" | "21:9";
export type ImageSize = "1K" | "2K" | "4K";
export type ThinkingLevel = "minimal" | "medium" | "high";

export interface SlideLayerPlan {
  recommended_mode: ConcreteRenderMode;
  layer_summary: string;
  illustration_placement: "none" | "left" | "right" | "top" | "center";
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
}

export interface CuratedPalette {
  id: string;
  name: string;
  colors: ColorPalette;
  desc: string;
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
  stagger_seconds: number;
  max_concurrency: number;
  data_dir: string;
}

export interface MetaPayload {
  preset_styles: { name: string; description: string }[];
  curated_palettes: CuratedPalette[];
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
