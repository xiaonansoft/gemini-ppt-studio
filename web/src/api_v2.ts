import type {
  BrandKit,
  CostEstimate,
  DeckQAReport,
  JobProgressEvent,
  MarkdownPreviewResult,
  RenderMode,
} from "./types_v2";

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      msg = body.detail || body.message || msg;
    } catch {
      // ignore non-json error
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const apiV2 = {
  previewMarkdown: (text: string) =>
    reqJson<MarkdownPreviewResult>("/api/markdown/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),

  rollbackSlideVersion: (projectId: string, pageId: string, versionId: string) =>
    reqJson<any>(`/api/projects/${projectId}/pages/${pageId}/rollback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version_id: versionId }),
    }),

  duplicatePage: (projectId: string, pageId: string) =>
    reqJson<any>(`/api/projects/${projectId}/pages/${pageId}/duplicate`, {
      method: "POST",
    }),

  insertPage: (
    projectId: string,
    payload: {
      after_page_id?: string | null;
      page_role?: string;
      title?: string;
      content?: string;
      speaker_notes?: string;
      render_mode?: RenderMode;
    }
  ) =>
    reqJson<any>(`/api/projects/${projectId}/pages/insert`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  setAnchorLock: (projectId: string, anchorPageIds: string[], locked = true) =>
    reqJson<any>(`/api/projects/${projectId}/anchor-lock`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ anchor_page_ids: anchorPageIds, locked }),
    }),

  estimateCost: (projectId: string, pageIds: string[], stage: "draft" | "final_4k" = "draft") =>
    reqJson<CostEstimate>(`/api/projects/${projectId}/estimate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_ids: pageIds, stage }),
    }),

  runDeckQA: (projectId: string) =>
    reqJson<{ report: DeckQAReport; contact_sheet_url: string | null }>(
      `/api/projects/${projectId}/qa-audit`,
      { method: "POST" }
    ),

  getActiveJobs: (projectId: string) =>
    reqJson<{ jobs: JobProgressEvent[] }>(`/api/projects/${projectId}/active-jobs`),

  retryFailedPages: (projectId: string, payload: { job_id?: string; page_ids?: string[] }) =>
    reqJson<any>(`/api/projects/${projectId}/retry-failed`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listBrandKits: () => reqJson<{ items: BrandKit[] }>("/api/brand-kits"),

  upsertBrandKit: (kit: Partial<BrandKit> & { name: string }) =>
    reqJson<BrandKit>("/api/brand-kits", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(kit),
    }),

  uploadBrandKitLogo: (kitId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<BrandKit>(`/api/brand-kits/${kitId}/logo`, {
      method: "POST",
      body: fd,
    });
  },

  uploadBrandKitMasterPptx: (kitId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<BrandKit & { detected_theme?: Record<string, string> }>(
      `/api/brand-kits/${kitId}/master-pptx`,
      {
        method: "POST",
        body: fd,
      }
    );
  },

  removeBrandKitMasterPptx: (kitId: string) =>
    reqJson<BrandKit>(`/api/brand-kits/${kitId}/master-pptx`, {
      method: "DELETE",
    }),

  deleteBrandKit: (kitId: string) =>
    reqJson<{ ok: boolean }>(`/api/brand-kits/${kitId}`, { method: "DELETE" }),

  applyBrandKit: (projectId: string, kitId: string) =>
    reqJson<any>(`/api/projects/${projectId}/apply-brand-kit/${kitId}`, {
      method: "POST",
    }),

  createBrandKitFromProject: (projectId: string, name?: string) => {
    const qs = name ? `?name=${encodeURIComponent(name)}` : "";
    return reqJson<BrandKit>(`/api/brand-kits/from-project/${projectId}${qs}`, {
      method: "POST",
    });
  },

  getBrandKitExportUrl: (kitId: string) => `/api/brand-kits/${kitId}/export`,

  importBrandKitPackage: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<BrandKit>("/api/brand-kits/import", {
      method: "POST",
      body: fd,
    });
  },

  eraseSelectedText: (
    projectId: string,
    pageId: string,
    itemIds: string[],
    useAiInpaint = false
  ) =>
    reqJson<any>(`/api/projects/${projectId}/pages/${pageId}/erase-text`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ item_ids: itemIds, use_ai_inpaint: useAiInpaint }),
    }),

  remasterWhiteBg: (projectId: string, pageId: string) =>
    reqJson<any>(`/api/projects/${projectId}/pages/${pageId}/white-bg`, {
      method: "POST",
    }),

  importProjectBundle: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<any>("/api/projects/import-bundle", {
      method: "POST",
      body: fd,
    });
  },

  getBundleDownloadUrl: (projectId: string) => `/api/projects/${projectId}/bundle`,
  getTeleprompterDownloadUrl: (projectId: string) => `/api/projects/${projectId}/teleprompter`,
};
