import type {
  ColorPalette,
  DeckConsistencyReport,
  DeckOptions,
  JobState,
  MaskedSettings,
  MetaPayload,
  OCRTextItem,
  PageRole,
  Project,
  PromptSkillDetail,
  PromptSkillSummary,
  RenderMode,
  SolutionBriefPayload,
  TemplateSlideSpec,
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

  listSkills: () => request<{ skills: PromptSkillSummary[] }>("/api/skills"),

  getSkillDetail: (skillId: string) =>
    request<PromptSkillDetail>(`/api/skills/${encodeURIComponent(skillId)}`),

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
    allow_cross_provider_ocr?: boolean;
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

  analyzeSolutionBrief: (payload: {
    theme: string;
    requirements: string;
    files: File[];
  }) => {
    const fd = new FormData();
    fd.append("theme", payload.theme);
    fd.append("requirements", payload.requirements);
    payload.files.forEach((f) => fd.append("files", f));
    return request<SolutionBriefPayload>("/api/projects/solution-brief", {
      method: "POST",
      body: fd,
    });
  },

  createFromSolutionBrief: (payload: {
    theme: string;
    page_count: number;
    requirements: string;
    answers: Record<string, string>;
    options?: Partial<DeckOptions>;
    files: File[];
  }) => {
    const fd = new FormData();
    fd.append("theme", payload.theme);
    fd.append("page_count", String(payload.page_count));
    fd.append("requirements", payload.requirements);
    fd.append("answers_json", JSON.stringify(payload.answers));
    fd.append("options_json", JSON.stringify(payload.options || {}));
    payload.files.forEach((f) => fd.append("files", f));
    return request<Project>("/api/projects/from-brief", {
      method: "POST",
      body: fd,
    });
  },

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

  createFromWord: (file: File, presetStyle: string, promptSkillId?: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("preset_style", presetStyle);
    if (promptSkillId) {
      fd.append("prompt_skill_id", promptSkillId);
    }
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
    payload: { name?: string; global_blueprint?: string; options?: DeckOptions; brand_kit_id?: string | null }
  ) =>
    request<Project>(`/api/projects/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  createTrialDraft: (
    projectId: string,
    payload: {
      page_ids?: string[];
      options?: DeckOptions;
      brand_kit_id?: string | null;
      style_gene?: Record<string, any> | null;
    }
  ) =>
    request<{ draft: any; project: Project }>(`/api/projects/${projectId}/trial-drafts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  applyTrialDraft: (projectId: string, trialId: string, pageIds?: string[]) =>
    request<Project>(`/api/projects/${projectId}/trial-drafts/${trialId}/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trial_id: trialId, page_ids: pageIds, save_snapshot: true }),
    }),

  revertSavedOptions: (projectId: string) =>
    request<Project>(`/api/projects/${projectId}/revert-options`, {
      method: "POST",
    }),

  deleteTrialDraft: (projectId: string, trialId: string) =>
    request<Project>(`/api/projects/${projectId}/trial-drafts/${trialId}`, {
      method: "DELETE",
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
      speaker_notes?: string;
      transparent_asset_prompt?: string;
      clear_generated?: boolean;
    }
  ) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  patchOcrFlags: (
    projectId: string,
    pageId: string,
    items: { id: string; is_artistic: boolean }[]
  ) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/ocr-flags`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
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

  deletePageAsset: (projectId: string, pageId: string, assetIndex: number) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/assets/${assetIndex}`, {
      method: "DELETE",
    }),

  toggleExtractedAsset: (projectId: string, pageId: string, assetIndex: number, enabled: boolean) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/extracted-assets/${assetIndex}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    }),

  aiRewritePage: (
    projectId: string,
    pageId: string,
    payload: { action: "concise" | "executive" | "to_table" | "add_notes" | "custom"; instruction?: string }
  ) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/ai-rewrite`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  addPageComment: (projectId: string, pageId: string, author: string, text: string) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/comments`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ author, text }),
    }),

  patchPageComment: (projectId: string, pageId: string, commentId: string, resolved: boolean) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/comments/${commentId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resolved }),
    }),

  deletePageComment: (projectId: string, pageId: string, commentId: string) =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/comments/${commentId}`, {
      method: "DELETE",
    }),

  listExports: (projectId: string) =>
    request<{ items: { filename: string; size_bytes: number; created_at: number; download_url: string }[] }>(
      `/api/projects/${projectId}/exports`
    ),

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
      mode: "native_layered_pptx" | "editable_pptx" | "native_restyle_pptx" | "poster_layer_pptx" | "reconstruct_pptx" | "template_pptx" | "image_pptx" | "pdf" | "delivery_pack";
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

  generateTemplateSpec: (projectId: string, pageId: string) =>
    request<{ project: Project; template_spec: TemplateSlideSpec; warnings: string[] }>(
      `/api/projects/${projectId}/pages/${pageId}/template-spec`,
      { method: "POST" }
    ),

  updateTemplateSpec: (projectId: string, pageId: string, spec: TemplateSlideSpec) =>
    request<{ project: Project; template_spec: TemplateSlideSpec; warnings: string[] }>(
      `/api/projects/${projectId}/pages/${pageId}/template-spec`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(spec),
      }
    ),

  autoFixTemplates: (projectId: string) =>
    request<{
      project: Project;
      fixed_pages: number;
      split_suggested_pages: number;
      warnings_before: number;
      warnings_after: number;
      pages: {
        page_id: string;
        page_num: number;
        title: string;
        before_count: number;
        after_count: number;
        before_warnings: string[];
        after_warnings: string[];
        actions_applied: string[];
        split_suggested: boolean;
        fixed: boolean;
      }[];
    }>(`/api/projects/${projectId}/template-auto-fix`, {
      method: "POST",
    }),

  reconstructLayer: (projectId: string, pageId: string, extraHint = "") =>
    request<Project>(`/api/projects/${projectId}/pages/${pageId}/reconstruct-layer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ extra_hint: extraHint }),
    }),

  getConsistencyAudit: (projectId: string) =>
    request<DeckConsistencyReport>(`/api/projects/${projectId}/consistency-audit`),

  batchReplaceProject: (
    projectId: string,
    payload: {
      find_text: string;
      replace_text: string;
      include_notes?: boolean;
      page_ids?: string[];
    }
  ) =>
    request<{
      project: Project;
      affected_pages: {
        page_id: string;
        page_num: number;
        title: string;
        count: number;
        fields: string[];
      }[];
      total_replacements: number;
      audit: DeckConsistencyReport;
    }>(`/api/projects/${projectId}/batch-replace`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
};
