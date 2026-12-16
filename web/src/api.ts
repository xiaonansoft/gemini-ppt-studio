import type {
  ColorPalette,
  DeckOptions,
  JobState,
  MaskedSettings,
  MetaPayload,
  OCRTextItem,
  PageRole,
  Project,
  RenderMode,
} from "./types";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      msg = data.detail || data.message || msg;
    } catch {
      const txt = await res.text();
      if (txt) msg = txt;
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getMeta: () => request<MetaPayload>("/api/meta"),

  updateSettings: (payload: {
    provider?: "gemini" | "volcengine";
    gemini_api_key?: string;
    gemini_base_url?: string;
    text_model?: string;
    vision_model?: string;
    image_model?: string;
    ark_api_key?: string;
    ark_base_url?: string;
    ark_text_model?: string;
    ark_vision_model?: string;
    ark_image_model?: string;
    stagger_seconds?: number;
    max_concurrency?: number;
  }) =>
    request<MaskedSettings>("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  extractPalette: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ palette: ColorPalette }>("/api/palette/extract", {
      method: "POST",
      body: fd,
    });
  },

  listProjects: () => request<Project[]>("/api/projects"),

  getProject: (id: string) => request<Project>(`/api/projects/${id}`),

  createBlank: (name: string, options?: Partial<DeckOptions>) =>
    request<Project>("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, options }),
    }),

  createFromOutline: (payload: {
    theme: string;
    page_count: number;
    requirements: string;
    options?: Partial<DeckOptions>;
  }) =>
    request<Project>("/api/projects/from-outline", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  createFromText: (payload: {
    text: string;
    project_name?: string;
    options?: Partial<DeckOptions>;
  }) =>
    request<Project>("/api/projects/from-text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  createFromWord: (file: File, presetStyle: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("preset_style", presetStyle);
    return request<Project>("/api/projects/from-word", {
      method: "POST",
      body: fd,
    });
  },

  createFromPdfOrImages: (files: File[], projectName: string, presetStyle: string) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("project_name", projectName);
    fd.append("preset_style", presetStyle);
    return request<Project>("/api/projects/from-pdf", {
      method: "POST",
      body: fd,
    });
  },

  patchProject: (
    id: string,
    payload: { name?: string; global_blueprint?: string; options?: DeckOptions }
  ) =>
    request<Project>(`/api/projects/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteProject: (id: string) =>
    request<{ deleted: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),

  uploadStyleReference: (projectId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<Project>(`/api/projects/${projectId}/style-reference`, {
      method: "POST",
      body: fd,
    });
  },

  clearStyleReference: (projectId: string) =>
    request<Project>(`/api/projects/${projectId}/style-reference`, {
      method: "DELETE",
    }),

  uploadGlobalBg: (projectId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<Project>(`/api/projects/${projectId}/bg-template`, {
      method: "POST",
      body: fd,
    });
  },

  clearGlobalBg: (projectId: string) =>
    request<Project>(`/api/projects/${projectId}/bg-template`, {
      method: "DELETE",
    }),

  addPage: (
    projectId: string,
    payload: {
      type?: "text" | "image";
      page_role?: PageRole;
      title?: string;
      content?: string;
      custom_prompt?: string;
      insert_index?: number;
    }
  ) =>
    request<Project>(`/api/projects/${projectId}/pages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  patchPage: (
    projectId: string,
    pageId: string,
    payload: {
      page_role?: PageRole;
      render_mode?: RenderMode;
      title?: string;
      content?: string;
      custom_prompt?: string;
      transparent_asset_prompt?: string;
      clear_generated?: boolean;
    }
  ) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  applyLayerModes: (projectId: string) =>
    request<Project>(`/api/projects/${projectId}/apply-layer-modes`, {
      method: "POST",
    }),

  deletePage: (projectId: string, pageId: string) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}`, {
      method: "DELETE",
    }),

  reorderPages: (projectId: string, pageIds: string[]) =>
    request<Project>(`/api/projects/${projectId}/pages/reorder`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_ids: pageIds }),
    }),

  uploadPageAsset: (projectId: string, pageId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<Project>(`/api/projects/${projectId}/pages/${pageId}/assets`, {
      method: "POST",
      body: fd,
    });
  },

  startGenerate: (
    projectId: string,
    payload: { page_ids?: string[]; regenerate_existing?: boolean } = {}
  ) =>
    request<JobState>(`/api/projects/${projectId}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  startExport: (
    projectId: string,
    payload: {
      mode: "native_layered_pptx" | "editable_pptx" | "reconstruct_pptx" | "image_pptx" | "pdf";
      page_ids?: string[];
      use_ai_inpaint?: boolean;
    }
  ) =>
    request<JobState>(`/api/projects/${projectId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getJob: (jobId: string) => request<JobState>(`/api/jobs/${jobId}`),

  cancelJob: (jobId: string) =>
    request<JobState>(`/api/jobs/${jobId}/cancel`, { method: "POST" }),

  getActiveJob: (projectId: string) =>
    request<{ job: JobState | null }>(`/api/projects/${projectId}/active-job`),

  runOcr: (projectId: string, pageId: string, force = false) =>
    request<{ items: OCRTextItem[]; project: Project }>(
      `/api/projects/${projectId}/pages/${pageId}/ocr?force=${force}`,
      { method: "POST" }
    ),

  refinePage: (
    projectId: string,
    pageId: string,
    payload: {
      instruction: string;
      mask_base64?: string;
      replacement_images_base64?: string[];
    }
  ) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/refine`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  recolorPage: (projectId: string, pageId: string, palette: ColorPalette) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/recolor`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ palette }),
    }),

  replacePageText: (projectId: string, pageId: string, items: OCRTextItem[]) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/replace-text`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    }),

  extractBg: (projectId: string, pageId: string) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/extract-bg`, {
      method: "POST",
    }),

  upscalePage: (projectId: string, pageId: string, targetSize = "4K") =>
    request<Project>(
      `/api/projects/${projectId}/pages/${pageId}/upscale?target_size=${targetSize}`,
      { method: "POST" }
    ),

  generateSvgLayer: (projectId: string, pageId: string) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/svg-layer`, {
      method: "POST",
    }),

  generateHybridLayer: (projectId: string, pageId: string, transparentPrompt = "") =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/hybrid-layer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transparent_prompt: transparentPrompt }),
    }),

  reconstructLayer: (projectId: string, pageId: string, extraHint = "") =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/reconstruct-layer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ extra_hint: extraHint }),
    }),
};
