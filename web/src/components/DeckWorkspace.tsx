import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Anchor,
  Archive,
  ArrowDown,
  ArrowUp,
  Calculator,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Eye,
  FileText,
  GripVertical,
  Image as ImageIcon,
  ImagePlus,
  Layers,
  LayoutGrid,
  List,
  Loader2,
  MessageSquare,
  Mic,
  Palette,
  Play,
  Plus,
  RefreshCw,
  Replace,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { api } from "../api";
import { apiV2 } from "../api_v2";
import { useJobStream } from "../hooks/useJobStream";
import type {
  ColorPalette,
  ConcreteRenderMode,
  DeckConsistencyReport,
  DeckOptions,
  ExportHistoryItem,
  JobState,
  MetaPayload,
  PageRole,
  Project,
  RenderMode,
  SlideCard,
  TrialDraft,
} from "../types";
import type { CostEstimate, DeckQAReport } from "../types_v2";
import { BrandKitModal } from "./BrandKitModal";
import { ColorStudioModal } from "./ColorStudioModal";
import { ConsistencyCopilotModal } from "./ConsistencyCopilotModal";
import { ExportModal } from "./ExportModal";
import { ReviewShareModal } from "./ReviewShareModal";
import { SkillInspectorModal } from "./SkillInspectorModal";
import { SlideStudioModal } from "./SlideStudioModal";
import { StorylineBoard } from "./StorylineBoard";
import {
  TemplateSlideThumb,
  inferClientTemplateSpec,
  isVisualHeroPage,
} from "./TemplateSlideRenderer";
import { DIAGRAM_OPTIONS } from "../utils/diagramSvg";

const RENDER_MODE_LABELS: Record<RenderMode, string> = {
  auto: "智能路由（推荐 · 自动选最优分层）",
  vector_svg: "🔷 100% 原生矢量形状 (SVG)",
  hybrid_layered: "🧩 原生表格卡片 + 透明插画",
  raster_editable: "🖼️ 高视觉海报 + 无痕抠字",
};

const REC_BADGE_META: Record<ConcreteRenderMode, { label: string; cls: string }> = {
  vector_svg: {
    label: "自动路由：原生矢量/表格",
    cls: "bg-indigo-50 text-indigo-700 border-indigo-200",
  },
  hybrid_layered: {
    label: "自动路由：分层卡片+透明插画",
    cls: "bg-violet-50 text-violet-700 border-violet-200",
  },
  raster_editable: {
    label: "自动路由：高视觉海报+抠字",
    cls: "bg-amber-50 text-amber-700 border-amber-200",
  },
};

const ROLE_COLORS: Record<PageRole, string> = {
  封面页: "bg-indigo-50 text-indigo-700 border-indigo-200",
  目录页: "bg-sky-50 text-sky-700 border-sky-200",
  章节过渡页: "bg-amber-50 text-amber-700 border-amber-200",
  正文页: "bg-slate-100 text-slate-700 border-slate-200",
  结束页: "bg-emerald-50 text-emerald-700 border-emerald-200",
};

interface Props {
  project: Project;
  meta: MetaPayload;
  onProjectUpdated: (proj: Project) => void;
  onProjectImported?: (proj: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

export const DeckWorkspace: React.FC<Props> = ({
  project,
  meta,
  onProjectUpdated,
  onProjectImported,
  onNotify,
}) => {
  // Legacy poll fallback + SSE stream unified state
  const [fallbackJob, setFallbackJob] = useState<JobState | null>(null);
  const [appearanceOpen, setAppearanceOpen] = useState(false);
  // Non-destructive trial draft state (test style/aspect/brand on 2 pages before saving)
  const [trialDraftOptions, setTrialDraftOptions] = useState<Partial<DeckOptions>>({});
  const [trialBrandKitId, setTrialBrandKitId] = useState<string | null | undefined>(undefined);
  const [trialColorPalette, setTrialColorPalette] = useState<ColorPalette | null>(null);
  const [trialUseSmartColor, setTrialUseSmartColor] = useState<boolean | null>(null);
  const [trialPageIds, setTrialPageIds] = useState<string[]>([]);
  const [trialRunning, setTrialRunning] = useState(false);
  const [trialApplyingId, setTrialApplyingId] = useState<string | null>(null);
  const [trialColorModalOpen, setTrialColorModalOpen] = useState(false);
  const [trialPreviewDraft, setTrialPreviewDraft] = useState<TrialDraft | null>(null);
  const [trialComparePageId, setTrialComparePageId] = useState<string | null>(null);
  const [brandKitOpen, setBrandKitOpen] = useState(false);
  const [skillInspectorOpen, setSkillInspectorOpen] = useState(false);
  const [studioPageId, setStudioPageId] = useState<string | null>(null);
  const [studioInitialMode, setStudioInitialMode] = useState<"view" | "template">("view");
  const [studioSeedInstruction, setStudioSeedInstruction] = useState<string>("");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewInitialPageId, setReviewInitialPageId] = useState<string | null>(null);

  const [styleUploading, setStyleUploading] = useState(false);
  const [bgUploading, setBgUploading] = useState(false);
  const [exportDrawerOpen, setExportDrawerOpen] = useState(false);
  const [exportHistory, setExportHistory] = useState<ExportHistoryItem[]>([]);
  const [useAiInpaint, setUseAiInpaint] = useState(false);
  const [moreToolsOpen, setMoreToolsOpen] = useState(false);

  const [estimate, setEstimate] = useState<CostEstimate | null>(null);
  const [qaResult, setQaResult] = useState<{ report: DeckQAReport; contact_sheet_url: string | null } | null>(null);
  const [qaLoading, setQaLoading] = useState(false);
  const [autoFixLoading, setAutoFixLoading] = useState(false);
  const [autoFixReport, setAutoFixReport] = useState<{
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
      actions_applied: string[];
      split_suggested: boolean;
      fixed: boolean;
    }[];
  } | null>(null);
  const [draggedPageId, setDraggedPageId] = useState<string | null>(null);
  const [dragOverPageId, setDragOverPageId] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"detail" | "storyline">("detail");
  const [consistencyOpen, setConsistencyOpen] = useState(false);
  const [consistencyReport, setConsistencyReport] = useState<DeckConsistencyReport | null>(null);

  const styleRef = useRef<HTMLInputElement>(null);
  const bgRef = useRef<HTMLInputElement>(null);

  const loadExportHistory = () => {
    api
      .listExports(project.id)
      .then((res) => setExportHistory(res.items || []))
      .catch(() => {});
  };

  useEffect(() => {
    let cancelled = false;
    api
      .getConsistencyAudit(project.id)
      .then((res) => {
        if (!cancelled) setConsistencyReport(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [project.id, project.updated_at, project.pages.length]);

  // Auto-open review modal if URL has ?review=<project.id>
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("review") === project.id) {
      setReviewOpen(true);
    }
  }, [project.id]);

  // SSE Job Stream (v0.4 native real-time progress + refresh recovery + failed-page retry)
  const {
    activeJob: sseJob,
    stageLabel,
    subscribe: subscribeJobStream,
    clearJob: clearSseJob,
  } = useJobStream({
    projectId: project.id,
    onProgress: (evt) => {
      if (evt.kind === "generate") {
        api.getProject(project.id).then(onProjectUpdated).catch(() => {});
      }
    },
    onFinished: (evt) => {
      setFallbackJob(null);
      api.getProject(project.id).then(onProjectUpdated).catch(() => {});
      if (evt.status === "completed") {
        if (evt.kind === "export" && evt.result?.download_url) {
          onNotify(`导出成功：${evt.result.filename}`);
          loadExportHistory();
          const a = document.createElement("a");
          a.href = evt.result.download_url;
          a.download = evt.result.filename || "export.pptx";
          document.body.appendChild(a);
          a.click();
          a.remove();
        } else if (evt.kind === "generate") {
          onNotify("幻灯片生成完成！");
        }
      } else if (evt.status === "partial") {
        onNotify(`部分页面生成失败（${evt.failed_page_ids.length} 页），可点击「仅重试失败页」`, true);
      } else if (evt.status === "failed") {
        onNotify(evt.error || evt.message || "任务执行失败", true);
      }
    },
  });

  // Fallback polling only if SSE isn't connected yet
  useEffect(() => {
    if (!fallbackJob || sseJob) return;
    if (fallbackJob.status === "completed" || fallbackJob.status === "failed") return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.getJob(fallbackJob.id);
        setFallbackJob(latest);
        if (latest.kind === "generate") {
          const fresh = await api.getProject(project.id);
          onProjectUpdated(fresh);
        }
        if (latest.status === "completed") {
          window.clearInterval(timer);
          if (latest.kind === "export" && latest.result?.download_url) {
            onNotify(`导出成功：${latest.result.filename}`);
            loadExportHistory();
            const a = document.createElement("a");
            a.href = latest.result.download_url;
            a.download = latest.result.filename || "export.pptx";
            document.body.appendChild(a);
            a.click();
            a.remove();
          } else if (latest.kind === "generate") {
            onNotify("幻灯片生成完成！");
          }
        } else if (latest.status === "failed") {
          window.clearInterval(timer);
          onNotify(latest.error || "任务执行失败", true);
        }
      } catch {
        // transient
      }
    }, 1800);
    return () => window.clearInterval(timer);
  }, [fallbackJob, sseJob, project.id]);

  useEffect(() => {
    if (exportDrawerOpen) loadExportHistory();
  }, [exportDrawerOpen, project.id]);

  const runningJobId = sseJob?.status === "running" || sseJob?.status === "queued"
    ? sseJob.job_id
    : fallbackJob?.status === "running" || fallbackJob?.status === "queued"
      ? fallbackJob.id
      : null;
  const isJobRunning = Boolean(runningJobId);
  const displayJobKind = sseJob?.kind || fallbackJob?.kind || "";
  const displayJobMsg = sseJob?.message || fallbackJob?.message || "";
  const displayJobDone = sseJob ? sseJob.done : fallbackJob?.done || 0;
  const displayJobTotal = sseJob ? sseJob.total : fallbackJob?.total || 1;
  const errorPageIdSet = new Set(
    project.pages.filter((p) => p.status === "error" || !!p.error).map((p) => p.id)
  );
  const failedPageIds = sseJob?.failed_page_ids?.length
    ? sseJob.failed_page_ids.filter((id) => errorPageIdSet.has(id))
    : Array.from(errorPageIdSet);

  const attachJob = (job: JobState) => {
    clearSseJob();
    setFallbackJob(job);
    subscribeJobStream(job.id);
  };

  const handleStyleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setStyleUploading(true);
    try {
      const updated = await api.uploadStyleReference(project.id, f);
      onProjectUpdated(updated);
      const count = updated.style_gene?.regions?.length || 0;
      onNotify(`风格克隆已启用！识别 ${count} 个页型参考区域与三色色板`);
    } catch (err: any) {
      onNotify(err.message || "参考风格解析失败", true);
    } finally {
      setStyleUploading(false);
    }
  };

  const handleClearStyle = async () => {
    try {
      const updated = await api.clearStyleReference(project.id);
      onProjectUpdated(updated);
      onNotify("已清除参考风格克隆");
    } catch (err: any) {
      onNotify(err.message || "清除失败", true);
    }
  };

  const handleBgUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setBgUploading(true);
    try {
      const updated = await api.uploadGlobalBg(project.id, f);
      onProjectUpdated(updated);
      onNotify("已设置全局固定背景底图画布");
    } catch (err: any) {
      onNotify(err.message || "底图上传失败", true);
    } finally {
      setBgUploading(false);
    }
  };

  // Effective candidate options assembled from local trial overrides + saved project options
  const candidateTrialOptions = (): DeckOptions => ({
    ...project.options,
    ...trialDraftOptions,
    ...(trialColorPalette
      ? { color_palette: trialColorPalette, use_smart_color: trialUseSmartColor ?? false }
      : trialUseSmartColor !== null
        ? { use_smart_color: trialUseSmartColor }
        : {}),
  });
  const candidateBrandKitId =
    trialBrandKitId !== undefined ? (trialBrandKitId || null) : (project.brand_kit_id || null);
  const hasUnsavedStyleChanges =
    Object.keys(trialDraftOptions).filter((k) => k !== "color_palette" && k !== "use_smart_color").length > 0 ||
    trialColorPalette !== null ||
    trialUseSmartColor !== null ||
    trialBrandKitId !== undefined;

  const persistCurrentAppearance = async (): Promise<boolean> => {
    if (!hasUnsavedStyleChanges) return true;
    try {
      const opts = candidateTrialOptions();
      // Apply BrandKit first (when newly bound), then patch explicit option overrides so overrides win!
      if (trialBrandKitId !== undefined) {
        if (candidateBrandKitId && candidateBrandKitId !== project.brand_kit_id) {
          const withBrand = await apiV2.applyBrandKit(project.id, candidateBrandKitId);
          onProjectUpdated(withBrand);
        } else if (!candidateBrandKitId && project.brand_kit_id) {
          const unbound = await api.patchProject(project.id, { brand_kit_id: null });
          onProjectUpdated(unbound);
        }
      }
      const updated = await api.patchProject(project.id, { options: opts });
      onProjectUpdated(updated);
      setTrialDraftOptions({});
      setTrialBrandKitId(undefined);
      setTrialColorPalette(null);
      setTrialUseSmartColor(null);
      return true;
    } catch (err: any) {
      onNotify(err.message || "保存外观配置失败", true);
      return false;
    }
  };

  const handleRunTrialDraft = async () => {
    if (trialRunning) return;
    setTrialRunning(true);
    try {
      const opts = candidateTrialOptions();
      const res = await api.createTrialDraft(project.id, {
        page_ids: trialPageIds.length > 0 ? trialPageIds : undefined,
        options: opts,
        brand_kit_id: candidateBrandKitId,
      });
      onProjectUpdated(res.project);
      setTrialPreviewDraft(res.draft);
      const firstDraftPage = (res.draft?.page_ids || [])[0] || null;
      setTrialComparePageId(firstDraftPage);
      const imgCount = Object.keys(res.draft?.images || {}).length;
      if (imgCount === 0) {
        const firstErr = (res.draft?.summary?.pages || []).find((p: any) => p.error)?.error;
        onNotify(firstErr ? `试跑未生成效果图：${firstErr}` : "试跑未能生成有效效果图，请检查配置后重试", true);
      } else {
        onNotify(`试跑草稿生成 ${imgCount} 张效果图（尚未保存到正式项目），请对比预览`);
      }
    } catch (err: any) {
      onNotify(err.message || "试跑草稿生成失败", true);
    } finally {
      setTrialRunning(false);
    }
  };

  const handleApplyTrialDraft = async (draft: TrialDraft) => {
    setTrialApplyingId(draft.id);
    try {
      const updated = await api.applyTrialDraft(project.id, draft.id, draft.page_ids);
      onProjectUpdated(updated);
      // Clear local overrides because they are now saved into project options
      setTrialDraftOptions({});
      setTrialBrandKitId(undefined);
      setTrialColorPalette(null);
      setTrialUseSmartColor(null);
      setTrialPreviewDraft(null);
      setTrialComparePageId(null);
      onNotify(`已将试跑效果图保存为正式画面，并更新项目外观配置！可继续在此调整再试跑，或点击顶部「全部重新生成」`);
    } catch (err: any) {
      onNotify(err.message || "应用试跑草稿失败", true);
    } finally {
      setTrialApplyingId(null);
    }
  };

  const handleDiscardAllOverrides = () => {
    setTrialDraftOptions({});
    setTrialBrandKitId(undefined);
    setTrialColorPalette(null);
    setTrialUseSmartColor(null);
    setTrialPreviewDraft(null);
    setTrialComparePageId(null);
    onNotify("已放弃未保存的外观调整");
  };

  const handleRevertSavedOptions = async () => {
    try {
      const updated = await api.revertSavedOptions(project.id);
      onProjectUpdated(updated);
      onNotify("已撤回上一步保存的外观配置");
    } catch (err: any) {
      onNotify(err.message || "撤回失败", true);
    }
  };

  const handleGenerate = async (pageIds?: string[], regenerateExisting = false) => {
    try {
      const job = await api.startGenerate(project.id, {
        page_ids: pageIds,
        regenerate_existing: regenerateExisting,
      });
      attachJob(job);
    } catch (err: any) {
      onNotify(err.message || "启动生成失败", true);
    }
  };

  const handleGenerateAllWithCurrent = async () => {
    const ok = await persistCurrentAppearance();
    if (!ok) return;
    setTrialPreviewDraft(null);
    setTrialComparePageId(null);
    setAppearanceOpen(false);
    await handleGenerate(undefined, true);
  };

  const handleRunAnchorPilot = async () => {
    if (!project.pages.length) return;
    const cover = project.pages[0]?.id;
    const body =
      project.pages.find((p, i) => i > 0 && p.page_role !== "目录页" && p.page_role !== "章节过渡页")?.id ||
      project.pages[1]?.id;
    const pilotIds = [cover, body].filter(Boolean) as string[];
    onNotify(`开始试跑 ${pilotIds.length} 页锚点样张（确认画风后一键锁定再批量生成其余页）…`);
    await handleGenerate(pilotIds, true);
  };

  const handleToggleAnchorLock = async () => {
    try {
      const nextLocked = !project.anchor_locked;
      // Pass empty array when locking so backend auto-picks valid generated anchor pages (filtering out deleted IDs)
      const updated = await apiV2.setAnchorLock(project.id, [], nextLocked);
      onProjectUpdated(updated);
      onNotify(
        nextLocked
          ? "视觉锚点已真锁定！后续生成的所有页面将自动对齐锚点页网格与风格"
          : "已解锁视觉锚点"
      );
    } catch (err: any) {
      onNotify(err.message || "锚点设置失败", true);
    }
  };

  const handleRetryFailed = async () => {
    try {
      const job = await apiV2.retryFailedPages(project.id, {
        job_id: sseJob?.job_id,
        page_ids: failedPageIds,
      });
      attachJob(job);
      onNotify(`正在重试 ${failedPageIds.length} 页失败任务…`);
    } catch (err: any) {
      onNotify(err.message || "重试失败", true);
    }
  };

  const handleRunQA = async () => {
    setQaLoading(true);
    try {
      const res = await apiV2.runDeckQA(project.id);
      setQaResult(res);
      const fresh = await api.getProject(project.id);
      onProjectUpdated(fresh);
      onNotify(`全套视觉体检完成：${res.report.overall_score}/100 分（发现 ${res.report.issues.length} 处优化点）`);
    } catch (err: any) {
      onNotify(err.message || "视觉体检失败", true);
    } finally {
      setQaLoading(false);
    }
  };

  const handleRunAutoFix = async () => {
    setAutoFixLoading(true);
    try {
      const res = await api.autoFixTemplates(project.id);
      onProjectUpdated(res.project);
      setAutoFixReport({
        fixed_pages: res.fixed_pages,
        split_suggested_pages: res.split_suggested_pages,
        warnings_before: res.warnings_before,
        warnings_after: res.warnings_after,
        pages: res.pages,
      });
      onNotify(
        `排版体检修复完成：告警 ${res.warnings_before} → ${res.warnings_after}，自动优化 ${res.fixed_pages} 页`
      );
    } catch (err: any) {
      onNotify(err.message || "一键体检并修复失败", true);
    } finally {
      setAutoFixLoading(false);
    }
  };

  const handleLoadEstimate = async () => {
    try {
      const res = await apiV2.estimateCost(project.id, [], "draft");
      setEstimate(res);
    } catch (err: any) {
      onNotify(err.message || "预估失败", true);
    }
  };

  const handleExport = async (
    mode: "native_layered_pptx" | "editable_pptx" | "native_restyle_pptx" | "poster_layer_pptx" | "reconstruct_pptx" | "template_pptx" | "image_pptx" | "pdf" | "delivery_pack",
    pageIds?: string[]
  ) => {
    setExportDrawerOpen(false);
    try {
      const job = await api.startExport(project.id, {
        mode,
        page_ids: pageIds,
        use_ai_inpaint: useAiInpaint,
      });
      attachJob(job);
    } catch (err: any) {
      onNotify(err.message || "启动导出失败", true);
    }
  };

  const handleImportBundle = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const proj = await apiV2.importProjectBundle(f);
      if (onProjectImported) {
        onProjectImported(proj);
      } else {
        onProjectUpdated(proj);
      }
      onNotify(`已导入工程包：${proj.name || proj.id}`);
    } catch (err: any) {
      onNotify(err.message || "导入工程包失败", true);
    }
  };

  const handlePatchPage = async (
    pageId: string,
    patch: {
      page_role?: PageRole;
      render_mode?: RenderMode;
      title?: string;
      content?: string;
      custom_prompt?: string;
      speaker_notes?: string;
      transparent_asset_prompt?: string;
      clear_generated?: boolean;
    }
  ) => {
    try {
      const updated = await api.patchPage(project.id, pageId, patch);
      onProjectUpdated(updated);
    } catch (err: any) {
      onNotify(err.message || "保存页面失败", true);
    }
  };

  const handleMovePage = async (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= project.pages.length) return;
    const ids = project.pages.map((p) => p.id);
    [ids[idx], ids[target]] = [ids[target], ids[idx]];
    try {
      const updated = await api.reorderPages(project.id, ids);
      onProjectUpdated(updated);
    } catch (err: any) {
      onNotify(err.message || "调整页序失败", true);
    }
  };

  const handleDropReorder = async (sourceId: string, targetId: string) => {
    if (!sourceId || !targetId || sourceId === targetId) return;
    const ids = project.pages.map((p) => p.id);
    const fromIdx = ids.indexOf(sourceId);
    const toIdx = ids.indexOf(targetId);
    if (fromIdx < 0 || toIdx < 0) return;
    ids.splice(fromIdx, 1);
    ids.splice(toIdx, 0, sourceId);
    try {
      const updated = await api.reorderPages(project.id, ids);
      onProjectUpdated(updated);
    } catch (err: any) {
      onNotify(err.message || "调整页序失败", true);
    }
  };

  const handleDuplicatePage = async (pageId: string) => {
    try {
      const updated = await apiV2.duplicatePage(project.id, pageId);
      onProjectUpdated(updated);
      onNotify("已复制本页并插入下方");
    } catch (err: any) {
      onNotify(err.message || "复制失败", true);
    }
  };

  const handleInsertPageAfter = async (afterPageId: string) => {
    try {
      const updated = await apiV2.insertPage(project.id, {
        after_page_id: afterPageId,
        page_role: "正文页",
        title: "新增页面",
        content: "",
      });
      onProjectUpdated(updated);
      onNotify("已在下方插入新页");
    } catch (err: any) {
      onNotify(err.message || "插入页面失败", true);
    }
  };

  const handleDeletePage = async (pageId: string) => {
    try {
      const updated = await api.deletePage(project.id, pageId);
      onProjectUpdated(updated);
    } catch (err: any) {
      onNotify(err.message || "删除页面失败", true);
    }
  };

  const handleAddPage = async () => {
    try {
      const updated = await api.addPage(project.id, {
        type: "text",
        page_role: "正文页",
        title: `新页面 ${project.pages.length + 1}`,
        content: "",
      });
      onProjectUpdated(updated);
    } catch (err: any) {
      onNotify(err.message || "新增页面失败", true);
    }
  };

  const generatedCount = project.pages.filter((p) => !!p.generated_image_url).length;
  const dirtyCount = project.pages.filter((p) => p.content_dirty && !!p.generated_image_url).length;
  const exportableCount = project.pages.filter(
    (p) => !!p.generated_image_url || !!p.svg_url || !!p.hybrid_spec
  ).length;
  const reconstructReadyCount = project.pages.filter(
    (p) => !!p.generated_image_url || !!p.reconstruct_spec
  ).length;
  const hasTextPages = project.pages.some(
    (p) => Boolean(p.title?.trim() || p.content?.trim() || p.generated_image_url)
  );
  const canOpenExport = exportableCount > 0 || reconstructReadyCount > 0 || hasTextPages;
  const pendingCount = project.pages.length - generatedCount;
  const totalQaIssues = project.pages.reduce((acc, p) => acc + (p.qa_warnings?.length || 0), 0);
  const unresolvedComments = project.pages.reduce(
    (acc, p) => acc + (p.comments?.filter((c) => !c.resolved).length || 0),
    0
  );

  const studioSlideIndex = studioPageId ? project.pages.findIndex((p) => p.id === studioPageId) : -1;
  const studioSlide = studioSlideIndex >= 0 ? project.pages[studioSlideIndex] : null;
  const promptSkills = meta.prompt_skills || [];
  const activeProjectSkill =
    promptSkills.find((s) => s.id === (candidateTrialOptions().prompt_skill_id || "")) || null;
  const pendingVisualHeroIds = project.pages
    .filter((p, idx) => !p.generated_image_url && isVisualHeroPage(p, idx))
    .map((p) => p.id);
  const nativeInstantReadyCount = project.pages.filter(
    (p, idx) => !p.generated_image_url && p.type === "text" && !isVisualHeroPage(p, idx)
  ).length;

  return (
    <div className="mx-auto max-w-7xl space-y-4 px-5 py-5">
      {/* Slim Top Command Bar (3 Primary Actions + Appearance Summary) */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Left: Editable Title + Single-Line Status */}
          <div className="min-w-0 flex-1">
            <input
              key={project.id}
              type="text"
              defaultValue={project.name}
              onBlur={(e) => {
                const v = e.target.value.trim();
                if (v && v !== project.name) {
                  api
                    .patchProject(project.id, { name: v })
                    .then(onProjectUpdated)
                    .catch((err: any) => onNotify(err.message || "重命名项目失败", true));
                }
              }}
              className="w-full max-w-xl bg-transparent text-lg font-black tracking-tight text-slate-900 outline-none focus:underline"
            />
            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
              <span>共 {project.pages.length} 页</span>
              <span>·</span>
              <span className="font-bold text-emerald-700">已成图 {generatedCount}/{project.pages.length}</span>
              {nativeInstantReadyCount > 0 && (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700 ring-1 ring-emerald-200/80">
                  ⚡ {nativeInstantReadyCount} 页原生版式秒出就绪
                </span>
              )}
              {activeProjectSkill && (
                <>
                  <span>·</span>
                  <button
                    type="button"
                    onClick={() => setSkillInspectorOpen(true)}
                    className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-bold text-indigo-700 ring-1 ring-indigo-200/70 hover:bg-indigo-100"
                  >
                    Skill: {activeProjectSkill.short_label}
                  </button>
                </>
              )}
              {dirtyCount > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    handleGenerate(
                      project.pages.filter((p) => p.content_dirty).map((p) => p.id),
                      true
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 font-bold text-amber-800 hover:bg-amber-200"
                >
                  {dirtyCount} 页文案已改 · 点击更新画面
                </button>
              )}
              {hasUnsavedStyleChanges && (
                <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-bold text-indigo-700">
                  外观有未保存试跑调整
                </span>
              )}
              <span>·</span>
              <button
                type="button"
                onClick={() => setAppearanceOpen(true)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-semibold transition ${
                  hasUnsavedStyleChanges
                    ? "border-indigo-400 bg-indigo-50 text-indigo-800"
                    : "border-slate-200 bg-slate-50 text-slate-700 hover:border-indigo-300 hover:bg-indigo-50/60"
                }`}
              >
                {!(candidateTrialOptions().use_smart_color) && (
                  <span className="flex -space-x-1">
                    <span className="h-2.5 w-2.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.main }} />
                    <span className="h-2.5 w-2.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.secondary }} />
                    <span className="h-2.5 w-2.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.accent }} />
                  </span>
                )}
                <span>
                  {candidateTrialOptions().preset_style} · {candidateTrialOptions().aspect_ratio} {candidateTrialOptions().image_size}
                  {candidateBrandKitId ? " · 已绑品牌规范" : ""}
                  {project.style_gene ? " · 风格克隆" : ""}
                </span>
                <SlidersHorizontal className="h-3 w-3 text-indigo-600" />
              </button>
            </div>
          </div>

          {/* Right: 3 Primary Actions + Compact Overflow */}
          <div className="flex flex-wrap items-center gap-2">
            {/* Step 1: Pilot 2 Anchor Pages or Lock Anchors (only relevant when deck has > 2 pages, or lock once >=1 generated) */}
            {project.pages.length > 2 && generatedCount === 0 ? (
              <button
                type="button"
                disabled={isJobRunning}
                onClick={handleRunAnchorPilot}
                title="先试跑封面 + 1 页正文，确认风格满意后再锁死锚点生成全套"
                className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs font-bold text-indigo-700 transition hover:bg-indigo-100 disabled:opacity-50"
              >
                <Anchor className="h-3.5 w-3.5" />
                试跑 2 页样张
              </button>
            ) : generatedCount >= 1 && project.pages.length > 1 ? (
              <button
                type="button"
                onClick={handleToggleAnchorLock}
                title="锁定后，后续生成的页面将自动参考锚点样张保持风格一致"
                className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-bold transition ${
                  project.anchor_locked
                    ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-300"
                    : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                <Anchor className="h-3.5 w-3.5" />
                {project.anchor_locked ? "✓ 锚点画风已锁" : "锁定锚点画风"}
              </button>
            ) : null}

            {/* Step 2: 80/20 Smart Generate CTA (Visual Hero Pages first, Full Raster optional) */}
            {pendingCount > 0 && pendingVisualHeroIds.length > 0 && pendingVisualHeroIds.length < pendingCount ? (
              <>
                <button
                  type="button"
                  disabled={isJobRunning}
                  onClick={() => handleGenerate(pendingVisualHeroIds, false)}
                  title={`仅对封面与 2.5D 立体插画等重点视觉页调用 AI 生图，其余 ${pendingCount - pendingVisualHeroIds.length} 页直接走 0-Token 原生版式直出，省时且零残影`}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
                >
                  {isJobRunning && displayJobKind === "generate" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  智能精绘重点页 ({pendingVisualHeroIds.length}页)
                </button>
                <button
                  type="button"
                  disabled={isJobRunning}
                  onClick={() => handleGenerate(undefined, false)}
                  title="将所有未生图页面（含常规目录/表格/文本页）全部调用 AI 生图"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-45"
                >
                  <Play className="h-3 w-3" />
                  全量生图 ({pendingCount}页)
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={isJobRunning || project.pages.length === 0}
                onClick={() => (pendingCount > 0 ? handleGenerate(undefined, false) : handleGenerateAllWithCurrent())}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
              >
                {isJobRunning && displayJobKind === "generate" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5 fill-current" />
                )}
                {pendingCount > 0 ? `生成全部 (${pendingCount}页)` : "重新生成全套"}
              </button>
            )}

            {/* Only show explicit "全部重新生成" secondary button once partial pilot pages exist */}
            {generatedCount > 0 && pendingCount > 0 && (
              <button
                type="button"
                disabled={isJobRunning}
                onClick={handleGenerateAllWithCurrent}
                title="不论已生成多少张，按当前外观把全部页面重新生成一遍"
                className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-300 bg-white px-3 py-2 text-xs font-bold text-indigo-700 hover:bg-indigo-50 disabled:opacity-45"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                全部重新生成
              </button>
            )}

            {/* Step 3: Primary Export Modal Button */}
            <button
              type="button"
              disabled={isJobRunning || !canOpenExport}
              onClick={() => setExportDrawerOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-bold text-white shadow-xs transition hover:bg-emerald-700 disabled:opacity-45"
            >
              <Download className="h-3.5 w-3.5" />
              导出 / 交付
            </button>

            {/* Secondary: Review & Share */}
            <button
              type="button"
              disabled={project.pages.length === 0}
              onClick={() => {
                setReviewInitialPageId(null);
                setReviewOpen(true);
              }}
              className="relative inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-45"
            >
              <Eye className="h-3.5 w-3.5 text-slate-500" />
              演示审阅
              {unresolvedComments > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 text-[10px] font-bold text-white">
                  {unresolvedComments}
                </span>
              )}
            </button>

            {/* Compact More Tools Popover */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setMoreToolsOpen((v) => !v)}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
              >
                更多
                <ChevronDown className="h-3.5 w-3.5" />
              </button>

              {moreToolsOpen && (
                <div
                  className="absolute right-0 top-full z-30 mt-2 w-60 rounded-2xl border border-slate-200 bg-white p-2 shadow-xl"
                  onMouseLeave={() => setMoreToolsOpen(false)}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setMoreToolsOpen(false);
                      setAppearanceOpen(true);
                    }}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <Palette className="h-3.5 w-3.5 text-indigo-600" />
                    外观、配色与品牌规范
                  </button>
                  <button
                    type="button"
                    disabled={autoFixLoading || project.pages.length === 0}
                    onClick={() => {
                      setMoreToolsOpen(false);
                      handleRunAutoFix();
                    }}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-bold text-indigo-700 hover:bg-indigo-50 disabled:opacity-40"
                  >
                    <Wand2 className="h-3.5 w-3.5 text-indigo-600" />
                    {autoFixLoading ? "体检修复中…" : "一键体检并修复（0 Token）"}
                  </button>
                  <button
                    type="button"
                    disabled={qaLoading || generatedCount === 0}
                    onClick={() => {
                      setMoreToolsOpen(false);
                      handleRunQA();
                    }}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                    全套视觉质量体检 (QA)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMoreToolsOpen(false);
                      handleLoadEstimate();
                    }}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <Calculator className="h-3.5 w-3.5 text-slate-500" />
                    生图耗时与调用预估
                  </button>
                  <div className="my-1 border-t border-slate-100" />
                  <a
                    href={apiV2.getTeleprompterDownloadUrl(project.id)}
                    onClick={() => setMoreToolsOpen(false)}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <FileText className="h-3.5 w-3.5 text-slate-500" />
                    下载演讲提词卡 (.md)
                  </a>
                  <a
                    href={apiV2.getBundleDownloadUrl(project.id)}
                    onClick={() => setMoreToolsOpen(false)}
                    className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <Archive className="h-3.5 w-3.5 text-slate-500" />
                    导出可迁移工程包 (.zip)
                  </a>
                  <label className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50">
                    <Upload className="h-3.5 w-3.5 text-slate-500" />
                    导入工程包 (.zip)
                    <input type="file" accept=".zip" className="hidden" onChange={handleImportBundle} />
                  </label>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Live SSE / Job Progress Bar */}
        {isJobRunning && (
          <div className="mt-3 rounded-xl border border-indigo-200 bg-indigo-50/75 p-3">
            <div className="mb-1.5 flex items-center justify-between gap-2 text-xs font-bold text-indigo-900">
              <span className="flex items-center gap-2">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
                {stageLabel && (
                  <span className="rounded bg-indigo-600 px-1.5 py-0.5 text-[10px] font-bold text-white">
                    {stageLabel}
                  </span>
                )}
                <span>{displayJobMsg || "正在执行任务…"}</span>
              </span>
              <span className="flex items-center gap-2.5">
                <span className="font-mono text-indigo-700">
                  {displayJobDone} / {displayJobTotal}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    if (!runningJobId) return;
                    api
                      .cancelJob(runningJobId)
                      .then(() => {
                        setFallbackJob(null);
                        clearSseJob();
                        onNotify("已中止当前后台任务（已完成页面已自动保留）");
                        api.getProject(project.id).then(onProjectUpdated).catch(() => {});
                      })
                      .catch((e: any) => onNotify(e.message || "取消失败", true));
                  }}
                  className="rounded-lg border border-red-200 bg-white px-2.5 py-0.5 text-[11px] font-bold text-red-600 hover:bg-red-50"
                >
                  停止任务
                </button>
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-indigo-200/70">
              <div
                className="h-full rounded-full bg-indigo-600 transition-all duration-300"
                style={{
                  width: `${Math.max(8, Math.round((displayJobDone / Math.max(1, displayJobTotal)) * 100))}%`,
                }}
              />
            </div>
          </div>
        )}

        {/* Partial Failure Quick-Retry Banner */}
        {!isJobRunning && failedPageIds.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs">
            <div className="flex items-center gap-2 font-bold text-amber-900">
              <AlertTriangle className="h-4 w-4 text-amber-600" />
              <span>有 {failedPageIds.length} 页生成失败，其余已完成页面已安全保存</span>
            </div>
            <button
              type="button"
              onClick={handleRetryFailed}
              className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-3 py-1 text-[11px] font-bold text-white hover:bg-amber-700"
            >
              <RefreshCw className="h-3 w-3" />
              仅重试失败页 ({failedPageIds.length})
            </button>
          </div>
        )}

        {/* Optional Estimate Box */}
        {estimate && (
          <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
            <div className="flex items-center justify-between font-bold text-slate-700">
              <span>
                预估：{estimate.page_count} 页 · 生图 {estimate.image_calls} 次 · 视觉解析 {estimate.vision_calls} 次 · 约 {estimate.estimated_seconds} 秒
              </span>
              <button type="button" onClick={() => setEstimate(null)} className="text-[11px] text-slate-400 hover:text-slate-600">
                收起
              </button>
            </div>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px] text-slate-500">
              {estimate.tips.map((t, i) => (
                <li key={i}>{t}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Optional Auto-Fix QA Report Summary */}
        {autoFixReport && (
          <div className="mt-3 rounded-xl border border-indigo-200 bg-indigo-50/50 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-bold text-indigo-950">
                自动排版体检修复：告警 {autoFixReport.warnings_before} → {autoFixReport.warnings_after}
                （优化 {autoFixReport.fixed_pages} 页
                {autoFixReport.split_suggested_pages > 0 ? `，${autoFixReport.split_suggested_pages} 页建议拆页` : ""}）
              </span>
              <button
                type="button"
                onClick={() => setAutoFixReport(null)}
                className="text-[11px] text-slate-500 hover:text-slate-700"
              >
                关闭
              </button>
            </div>
            {autoFixReport.pages.some((p) => p.fixed || p.split_suggested) ? (
              <div className="mt-2 space-y-1">
                {autoFixReport.pages
                  .filter((p) => p.fixed || p.split_suggested)
                  .map((p) => (
                    <div
                      key={p.page_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-1.5"
                    >
                      <div className="min-w-0">
                        <span className="mr-1.5 font-bold text-indigo-700">P{p.page_num}</span>
                        <span className="font-semibold text-slate-800">{p.title}</span>
                        <span className="ml-2 text-[11px] text-slate-500">
                          {p.actions_applied.join("；") || (p.split_suggested ? "内容偏多，建议拆分为两页" : "")}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setStudioSeedInstruction("");
                          setStudioInitialMode("template");
                          setStudioPageId(p.page_id);
                        }}
                        className="shrink-0 rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-700 hover:bg-indigo-100"
                      >
                        打开模板直编
                      </button>
                    </div>
                  ))}
              </div>
            ) : (
              <div className="mt-1 text-[11px] text-emerald-700">全部页面版式健康，无需自动修复。</div>
            )}
          </div>
        )}

        {/* Optional Deck QA Report Summary */}
        {qaResult && (
          <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/50 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-bold text-emerald-900">
                视觉体检评分：{qaResult.report.overall_score}/100 — {qaResult.report.summary}
              </span>
              <div className="flex items-center gap-2">
                {qaResult.report.issues.some((x) => x.page_id) && (
                  <button
                    type="button"
                    onClick={() => {
                      const ids = Array.from(
                        new Set(qaResult.report.issues.map((x) => x.page_id).filter(Boolean) as string[])
                      );
                      handleGenerate(ids, true);
                    }}
                    className="rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-emerald-700"
                  >
                    一键重绘全部告警页
                  </button>
                )}
                <button type="button" onClick={() => setQaResult(null)} className="text-[11px] text-slate-500">
                  关闭
                </button>
              </div>
            </div>
            {qaResult.report.issues.length > 0 && (
              <div className="mt-2 space-y-1">
                {qaResult.report.issues.map((iss, idx) => (
                  <div key={idx} className="flex items-center justify-between rounded-lg bg-white px-2.5 py-1.5">
                    <div>
                      <span className="mr-1.5 font-bold text-amber-700">P{iss.page_num} [{iss.category}]</span>
                      <span className="text-slate-700">{iss.summary}</span>
                    </div>
                    {iss.page_id && (
                      <button
                        type="button"
                        onClick={() => {
                          setStudioSeedInstruction(iss.suggested_action || iss.summary);
                          setStudioPageId(iss.page_id!);
                        }}
                        className="rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-700 hover:bg-indigo-100"
                      >
                        带建议去修复
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Workflow View Switcher & Consistency / Layout Auto-Fix Sub-Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="inline-flex items-center rounded-xl border border-slate-200 bg-white p-1 shadow-2xs">
          <button
            type="button"
            onClick={() => setViewMode("detail")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              viewMode === "detail"
                ? "bg-indigo-600 text-white shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <List className="h-3.5 w-3.5" />
            分镜详编
          </button>
          <button
            type="button"
            onClick={() => setViewMode("storyline")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              viewMode === "storyline"
                ? "bg-indigo-600 text-white shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <LayoutGrid className="h-3.5 w-3.5" />
            一屏故事线俯瞰
            {(consistencyReport?.storyline.issue_count || 0) > 0 && (
              <span
                className={`rounded-full px-1.5 py-0.2 text-[10px] font-bold ${
                  viewMode === "storyline"
                    ? "bg-white/25 text-white"
                    : "bg-amber-100 text-amber-800"
                }`}
              >
                {consistencyReport!.storyline.issue_count}
              </span>
            )}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setConsistencyOpen(true)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-bold transition ${
              (consistencyReport?.consistency.conflict_count || 0) > 0
                ? "border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100"
                : "border-slate-200 bg-white text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
            }`}
          >
            <Replace className="h-3.5 w-3.5 text-indigo-600" />
            全篇口径管家 & 批量改稿
            {(consistencyReport?.consistency.conflict_count || 0) > 0 && (
              <span className="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-bold text-white">
                {consistencyReport!.consistency.conflict_count} 处冲突
              </span>
            )}
          </button>

          <button
            type="button"
            disabled={autoFixLoading || project.pages.length === 0}
            onClick={handleRunAutoFix}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-bold text-slate-700 transition hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-45"
          >
            {autoFixLoading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
            )}
            排版体检修复 (0 Token)
          </button>
        </div>
      </div>

      {/* Storyline Bird's-Eye Board OR Detailed Slide Cards Storyboard */}
      {viewMode === "storyline" ? (
        <StorylineBoard
          pages={project.pages}
          roles={meta.page_roles}
          palette={candidateTrialOptions().color_palette}
          aspectRatio={candidateTrialOptions().aspect_ratio}
          auditReport={consistencyReport}
          onPatchPage={(pageId, patch) => handlePatchPage(pageId, patch)}
          onReorderPages={(fromId, toId) => handleDropReorder(fromId, toId)}
          onInsertAfter={(pageId) => handleInsertPageAfter(pageId)}
          onDeletePage={(pageId) => handleDeletePage(pageId)}
          onOpenTemplateStudio={(pageId) => {
            setStudioSeedInstruction("");
            setStudioInitialMode("template");
            setStudioPageId(pageId);
          }}
          onJumpToDetail={(pageId) => {
            setViewMode("detail");
            window.setTimeout(() => {
              document
                .getElementById(`slide-card-${pageId}`)
                ?.scrollIntoView({ behavior: "smooth", block: "center" });
            }, 60);
          }}
          onAddEndPage={handleAddPage}
        />
      ) : (
      <div className="space-y-3">
        {project.pages.map((page, idx) => (
          <div
            key={page.id}
            id={`slide-card-${page.id}`}
            onDragOver={(e) => {
              if (!draggedPageId) return;
              e.preventDefault();
              if (dragOverPageId !== page.id) setDragOverPageId(page.id);
            }}
            onDragLeave={() => {
              if (dragOverPageId === page.id) setDragOverPageId(null);
            }}
            onDrop={(e) => {
              e.preventDefault();
              if (draggedPageId) handleDropReorder(draggedPageId, page.id);
              setDraggedPageId(null);
              setDragOverPageId(null);
            }}
            className={`transition ${
              dragOverPageId === page.id && draggedPageId !== page.id
                ? "ring-2 ring-indigo-500 ring-offset-2 rounded-2xl"
                : ""
            }`}
          >
            <SlideRowCard
              projectId={project.id}
              page={page}
              index={idx}
              total={project.pages.length}
              roles={meta.page_roles}
              palette={candidateTrialOptions().color_palette}
              aspectRatio={candidateTrialOptions().aspect_ratio}
              disabled={isJobRunning}
              onDragHandleStart={() => setDraggedPageId(page.id)}
              onDragHandleEnd={() => {
                setDraggedPageId(null);
                setDragOverPageId(null);
              }}
              onPatch={(patch) => handlePatchPage(page.id, patch)}
              onMove={(dir) => handleMovePage(idx, dir)}
              onDuplicate={() => handleDuplicatePage(page.id)}
              onInsertAfter={() => handleInsertPageAfter(page.id)}
              onDelete={() => handleDeletePage(page.id)}
              onGenerateSingle={() => handleGenerate([page.id], true)}
              onOpenStudio={() => {
                setStudioSeedInstruction("");
                setStudioInitialMode("view");
                setStudioPageId(page.id);
              }}
              onOpenTemplateStudio={() => {
                setStudioSeedInstruction("");
                setStudioInitialMode("template");
                setStudioPageId(page.id);
              }}
              onOpenReview={() => {
                setReviewInitialPageId(page.id);
                setReviewOpen(true);
              }}
              onUploadAsset={async (file) => {
                try {
                  const updated = await api.uploadPageAsset(project.id, page.id, file);
                  onProjectUpdated(updated);
                  onNotify("已添加本页配图");
                } catch (err: any) {
                  onNotify(err.message || "上传配图失败", true);
                }
              }}
              onDeleteAsset={async (assetIdx) => {
                try {
                  const updated = await api.deletePageAsset(project.id, page.id, assetIdx);
                  onProjectUpdated(updated);
                  onNotify("已移除该配图");
                } catch (err: any) {
                  onNotify(err.message || "删除配图失败", true);
                }
              }}
              onToggleExtractedAsset={async (assetIdx, enabled) => {
                try {
                  const updated = await api.toggleExtractedAsset(project.id, page.id, assetIdx, enabled);
                  onProjectUpdated(updated);
                } catch (err: any) {
                  onNotify(err.message || "切换素材状态失败", true);
                }
              }}
              onAiRewrite={async (action) => {
                try {
                  const updated = await api.aiRewritePage(project.id, page.id, { action });
                  onProjectUpdated(updated);
                  const labels = {
                    concise: "文案已精简并优化为结论型标题",
                    executive: "已升级为高管汇报口吻",
                    to_table: "已转为结构化对比表格",
                    add_notes: "已生成本页演讲备注",
                    custom: "改写完成",
                  };
                  onNotify(labels[action]);
                } catch (err: any) {
                  onNotify(err.message || "AI 改写失败", true);
                }
              }}
            />
          </div>
        ))}

        <button
          type="button"
          onClick={handleAddPage}
          className="flex w-full items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-slate-300 bg-white/60 py-3.5 text-xs font-bold text-slate-600 transition hover:border-indigo-400 hover:bg-indigo-50/40 hover:text-indigo-700"
        >
          <Plus className="h-4 w-4" />
          在末尾新增一页幻灯片
        </button>
      </div>
      )}

      {/* Unified Appearance & Brand Drawer (replaces 5 scattered panels) */}
      {appearanceOpen && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-slate-950/40 backdrop-blur-xs"
          onClick={() => setAppearanceOpen(false)}
        >
          <div
            className="flex h-full w-full max-w-md flex-col bg-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div className="flex items-center gap-2 font-bold text-slate-900">
                <Palette className="h-4 w-4 text-indigo-600" />
                外观、画幅与品牌规范
              </div>
              <button
                type="button"
                onClick={() => setAppearanceOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {hasUnsavedStyleChanges && (
              <div className="flex items-center justify-between gap-2 border-b border-indigo-100 bg-indigo-50/80 px-5 py-2 text-[11px] text-indigo-800">
                <span className="font-bold">当前为试跑预览模式：修改尚未保存到正式项目</span>
                <button
                  type="button"
                  onClick={handleDiscardAllOverrides}
                  className="shrink-0 rounded-md bg-white px-2 py-0.5 text-[10px] font-bold text-indigo-700 ring-1 ring-indigo-200 hover:bg-indigo-100"
                >
                  放弃未保存调整
                </button>
              </div>
            )}

            <div className="scrollbar-thin flex-1 space-y-5 overflow-y-auto p-5 text-xs">
              {/* 1. Brand Kit */}
              <div className="rounded-xl border border-indigo-200/80 bg-indigo-50/40 p-3.5">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="font-bold text-indigo-950">企业品牌规范库 (Brand Kit)</div>
                    <p className="mt-0.5 text-[11px] text-indigo-800/75">
                      一键锁死企业三色、字体族与角落原生 Logo 贴图
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setBrandKitOpen(true)}
                    className="rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-700"
                  >
                    {candidateBrandKitId ? "切换规范" : "选择 / 新建"}
                  </button>
                </div>
                {candidateBrandKitId && (
                  <div className="mt-2 flex items-center justify-between rounded-lg bg-white/70 px-2.5 py-1 text-[10px] text-indigo-800 ring-1 ring-indigo-100">
                    <span className="truncate">当前候选规范 ID：{candidateBrandKitId}</span>
                    <button
                      type="button"
                      onClick={() => setTrialBrandKitId("")}
                      className="ml-2 shrink-0 font-bold text-indigo-600 hover:underline"
                    >
                      取消绑定试跑
                    </button>
                  </div>
                )}
              </div>

              {/* 2. Style & Color */}
              <div className="space-y-3">
                {promptSkills.length > 0 && (
                  <div>
                    <div className="mb-1 flex items-center justify-between">
                      <label className="font-bold text-slate-700">大师提示词 Skill</label>
                      <button
                        type="button"
                        onClick={() => setSkillInspectorOpen(true)}
                        className="text-[11px] font-bold text-indigo-600 hover:underline"
                      >
                        查看 SKILL.md
                      </button>
                    </div>
                    <select
                      value={candidateTrialOptions().prompt_skill_id || ""}
                      onChange={(e) => {
                        const nextId = e.target.value;
                        const sk = promptSkills.find((x) => x.id === nextId);
                        if (sk) {
                          setTrialDraftOptions((prev) => ({
                            ...prev,
                            prompt_skill_id: sk.id,
                            preset_style: sk.preset_style,
                          }));
                          setTrialColorPalette(sk.palette);
                          setTrialUseSmartColor(false);
                        } else {
                          setTrialDraftOptions((prev) => ({ ...prev, prompt_skill_id: "" }));
                        }
                      }}
                      className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none focus:border-indigo-500"
                    >
                      <option value="">自动智能（不限定专项 Skill）</option>
                      {promptSkills.map((sk) => (
                        <option key={sk.id} value={sk.id}>
                          {sk.title}（{sk.badge}）
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                <div>
                  <label className="mb-1 block font-bold text-slate-700">视觉预设风格</label>
                  <select
                    value={candidateTrialOptions().preset_style}
                    onChange={(e) => setTrialDraftOptions((prev) => ({ ...prev, preset_style: e.target.value }))}
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none focus:border-indigo-500"
                  >
                    {meta.preset_styles.map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block font-bold text-slate-700">全局配色基因</label>
                  <button
                    type="button"
                    onClick={() => setTrialColorModalOpen(true)}
                    className="flex w-full items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-bold text-slate-800 hover:border-indigo-300"
                  >
                    <span className="flex items-center gap-2">
                      {candidateTrialOptions().use_smart_color ? (
                        <>
                          <span className="h-3.5 w-3.5 rounded-full bg-gradient-to-br from-indigo-500 to-pink-500" />
                          AI 自动调配最佳配色
                        </>
                      ) : (
                        <>
                          <span className="flex -space-x-1">
                            <span className="h-3.5 w-3.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.main }} />
                            <span className="h-3.5 w-3.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.secondary }} />
                            <span className="h-3.5 w-3.5 rounded-full border border-white" style={{ background: candidateTrialOptions().color_palette.accent }} />
                          </span>
                          锁定三色 ({candidateTrialOptions().color_palette.main})
                        </>
                      )}
                    </span>
                    <span className="text-indigo-600">打开配色工作室</span>
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block font-bold text-slate-700">画幅比例</label>
                    <select
                      value={candidateTrialOptions().aspect_ratio}
                      onChange={(e) => setTrialDraftOptions((prev) => ({ ...prev, aspect_ratio: e.target.value as any }))}
                      className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800"
                    >
                      {["16:9", "4:3", "1:1", "9:16", "21:9"].map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block font-bold text-slate-700">出图清晰度</label>
                    <select
                      value={candidateTrialOptions().image_size}
                      onChange={(e) => setTrialDraftOptions((prev) => ({ ...prev, image_size: e.target.value as any }))}
                      className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800"
                    >
                      <option value="1K">1K（极速草稿）</option>
                      <option value="2K">2K（默认高清）</option>
                      <option value="4K">4K（印刷/超大屏）</option>
                    </select>
                  </div>
                </div>
              </div>

              {/* 3. Style Reference Clone */}
              <div className="rounded-xl border border-slate-200 p-3.5">
                <div className="mb-1.5 flex items-center gap-1.5 font-bold text-slate-800">
                  <Wand2 className="h-3.5 w-3.5 text-indigo-600" />
                  参考图 / PDF 风格克隆
                </div>
                <p className="mb-2.5 text-[11px] text-slate-500">
                  上传优秀 PPT 的 PDF 或长图，自动按页型（封面/目录/正文）继承其视觉基因，不抄原文字。
                </p>
                <input ref={styleRef} type="file" accept="image/png,image/jpeg,image/webp,image/gif,.pdf" className="hidden" onChange={handleStyleUpload} />
                {project.style_gene ? (
                  <div className="flex items-center justify-between rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2">
                    <div className="min-w-0">
                      <div className="truncate font-bold text-indigo-900">{project.style_gene.name}</div>
                      <div className="text-[10px] text-indigo-700">
                        已识别 {project.style_gene.regions.length} 个页型参考区
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={handleClearStyle}
                      className="rounded-lg p-1 text-indigo-500 hover:bg-indigo-100"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={styleUploading}
                    onClick={() => styleRef.current?.click()}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-indigo-300 bg-indigo-50/40 py-2.5 font-bold text-indigo-700 hover:bg-indigo-50"
                  >
                    {styleUploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                    {styleUploading ? "正在提取视觉基因…" : "上传参考图或参考 PDF"}
                  </button>
                )}
              </div>

              {/* 4. Fixed Background Canvas */}
              <div className="rounded-xl border border-slate-200 p-3.5">
                <div className="mb-1.5 flex items-center gap-1.5 font-bold text-slate-800">
                  <ImageIcon className="h-3.5 w-3.5 text-slate-600" />
                  全局固定底图画布（可选）
                </div>
                <p className="mb-2.5 text-[11px] text-slate-500">
                  如果公司强制使用指定空白母版背景图，上传后仅在空白区域排版。
                </p>
                <input ref={bgRef} type="file" accept="image/png,image/jpeg,image/webp,image/gif" className="hidden" onChange={handleBgUpload} />
                {project.options.bg_image_url ? (
                  <div className="flex items-center justify-between rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2">
                    <div className="flex items-center gap-2">
                      <img src={project.options.bg_image_url} alt="" className="h-8 w-14 rounded object-cover" />
                      <span className="font-bold text-emerald-800">已锁定固定底图</span>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        api
                          .clearGlobalBg(project.id)
                          .then(onProjectUpdated)
                          .catch((err: any) => onNotify(err.message || "清除底图失败", true))
                      }
                      className="rounded-lg p-1 text-emerald-700 hover:bg-emerald-100"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={bgUploading}
                    onClick={() => bgRef.current?.click()}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-slate-50 py-2.5 font-semibold text-slate-600 hover:bg-slate-100"
                  >
                    <Upload className="h-3.5 w-3.5" />
                    {bgUploading ? "上传中…" : "上传固定模板底图"}
                  </button>
                )}
              </div>

              {/* 5. Non-Destructive Trial Draft Sandbox (Test 2 pages BEFORE saving!) */}
              <div className="rounded-xl border-2 border-indigo-200 bg-indigo-50/40 p-3.5">
                <div className="mb-1.5 flex items-center justify-between">
                  <div className="flex items-center gap-1.5 font-bold text-indigo-950">
                    <Sparkles className="h-3.5 w-3.5 text-indigo-600" />
                    先试跑效果图（不保存，可反复对比）
                  </div>
                  <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-bold text-indigo-700">
                    无损沙盒
                  </span>
                </div>
                <p className="mb-2.5 text-[11px] leading-relaxed text-indigo-800/80">
                  选 1~2 页用上面的新外观/画幅/品牌规范试跑效果图；满意再点“保存为新正式画面”，不满意可继续调或丢弃，不影响现有成图。
                </p>

                {/* Select candidate pages to trial */}
                <div className="mb-2.5">
                  <div className="mb-1 text-[11px] font-bold text-slate-700">选择要试跑的页面（不选默认前 2 页）</div>
                  <div className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
                    {project.pages.map((p, i) => {
                      const checked = trialPageIds.includes(p.id);
                      return (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() =>
                            setTrialPageIds((prev) =>
                              prev.includes(p.id)
                                ? prev.filter((x) => x !== p.id)
                                : prev.length >= 2
                                  ? [prev[1], p.id]
                                  : [...prev, p.id]
                            )
                          }
                          className={`rounded-lg border px-2 py-0.5 text-[11px] font-bold transition ${
                            checked
                              ? "border-indigo-500 bg-indigo-600 text-white"
                              : "border-slate-200 bg-white text-slate-600 hover:border-indigo-300"
                          }`}
                        >
                          P{i + 1}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <button
                  type="button"
                  disabled={trialRunning || isJobRunning}
                  onClick={handleRunTrialDraft}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-indigo-600 py-2.5 text-xs font-bold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
                >
                  {trialRunning ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  {trialRunning
                    ? "正在试跑草稿效果图…"
                    : `试跑 ${trialPageIds.length > 0 ? `选中的 ${trialPageIds.length}` : "前 2"} 页效果图`}
                </button>

                {/* Trial Draft Inline Preview Result */}
                {trialPreviewDraft && (
                  <div className="mt-3 rounded-xl border border-indigo-200 bg-white p-2.5">
                    <div className="mb-1.5 flex items-center justify-between text-[11px] font-bold text-indigo-900">
                      <span>试跑结果（尚未保存）</span>
                      <span className="text-[10px] font-normal text-slate-500">
                        {trialPreviewDraft.summary?.preset_style} · {trialPreviewDraft.summary?.aspect_ratio}
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      {(trialPreviewDraft.page_ids || []).map((pid) => {
                        const pg = project.pages.find((x) => x.id === pid);
                        const trialUrl = trialPreviewDraft.image_urls?.[pid];
                        const pageErr = trialPreviewDraft.summary?.pages?.find((p) => p.page_id === pid)?.error;
                        return (
                          <div key={pid} className="overflow-hidden rounded-lg border border-indigo-200 bg-slate-100">
                            {trialUrl ? (
                              <img src={trialUrl} alt={pg?.title || "试跑图"} className="aspect-video w-full object-cover" />
                            ) : (
                              <div className="flex aspect-video flex-col items-center justify-center p-2 text-center text-[10px] text-rose-500">
                                <span>未生成成功</span>
                                {pageErr && <span className="mt-0.5 line-clamp-2 text-[9px] text-slate-400">{pageErr}</span>}
                              </div>
                            )}
                            <div className="truncate bg-white px-2 py-1 text-[10px] font-bold text-slate-700">
                              {pg?.title || pid}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                    {/* Side-by-side Current vs Trial comparison for selected trial page */}
                    {trialComparePageId && (
                      (() => {
                        const curPg = project.pages.find((x) => x.id === trialComparePageId);
                        const newUrl = trialPreviewDraft.image_urls?.[trialComparePageId];
                        const curUrl = curPg?.generated_image_url;
                        return (
                          <div className="mt-2.5 border-t border-slate-100 pt-2">
                            <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                              <span className="text-[10px] font-bold text-slate-500">对比：</span>
                              {(trialPreviewDraft.page_ids || []).map((pid) => {
                                const idx = project.pages.findIndex((x) => x.id === pid);
                                return (
                                  <button
                                    key={pid}
                                    type="button"
                                    onClick={() => setTrialComparePageId(pid)}
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                      trialComparePageId === pid
                                        ? "bg-indigo-600 text-white"
                                        : "bg-slate-100 text-slate-600 hover:bg-indigo-50"
                                    }`}
                                  >
                                    P{idx + 1}
                                  </button>
                                );
                              })}
                            </div>
                            <div className="grid grid-cols-2 gap-1.5">
                              <div className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50">
                                {curUrl ? (
                                  <img src={curUrl} alt="当前正式画面" className="aspect-video w-full object-cover" />
                                ) : (
                                  <div className="flex aspect-video items-center justify-center text-[10px] text-slate-400">
                                    暂无正式画面
                                  </div>
                                )}
                                <div className="bg-white px-1.5 py-0.5 text-center text-[9px] font-bold text-slate-500">
                                  当前正式画面
                                </div>
                              </div>
                              <div className="overflow-hidden rounded-lg border-2 border-indigo-400 bg-indigo-50">
                                {newUrl ? (
                                  <img src={newUrl} alt="新试跑草稿" className="aspect-video w-full object-cover" />
                                ) : (
                                  <div className="flex aspect-video items-center justify-center text-[10px] text-rose-500">
                                    试跑未生成
                                  </div>
                                )}
                                <div className="bg-indigo-600 px-1.5 py-0.5 text-center text-[9px] font-bold text-white">
                                  新试跑草稿（未保存）
                                </div>
                              </div>
                            </div>
                          </div>
                        );
                      })()
                    )}
                    <div className="mt-2.5 flex gap-2">
                      <button
                        type="button"
                        disabled={
                          trialApplyingId === trialPreviewDraft.id ||
                          Object.keys(trialPreviewDraft.image_urls || {}).length === 0
                        }
                        onClick={() => handleApplyTrialDraft(trialPreviewDraft)}
                        className="flex-1 rounded-lg bg-emerald-600 py-1.5 text-[11px] font-bold text-white hover:bg-emerald-700 disabled:opacity-50"
                      >
                        {trialApplyingId === trialPreviewDraft.id ? "保存中…" : "✓ 保存为正式画面"}
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            const updated = await api.deleteTrialDraft(project.id, trialPreviewDraft.id);
                            onProjectUpdated(updated);
                            setTrialPreviewDraft(null);
                            setTrialComparePageId(null);
                          } catch (err: any) {
                            onNotify(err.message || "丢弃试跑草稿失败", true);
                          }
                        }}
                        className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[11px] font-bold text-slate-600 hover:bg-slate-50"
                      >
                        丢弃
                      </button>
                    </div>
                  </div>
                )}

                {/* Historical trial drafts */}
                {(project.trial_drafts || []).length > 0 && !trialPreviewDraft && (
                  <div className="mt-2.5 space-y-1.5">
                    <div className="text-[10px] font-bold text-slate-500">
                      历史试跑草稿（{project.trial_drafts?.length}）
                    </div>
                    {project.trial_drafts?.slice(0, 3).map((d) => (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => {
                          setTrialPreviewDraft(d);
                          setTrialComparePageId((d.page_ids || [])[0] || null);
                        }}
                        className="flex w-full items-center justify-between rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-left text-[10px] hover:border-indigo-300"
                      >
                        <span className="truncate font-bold text-slate-700">
                          {d.summary?.preset_style} · {d.summary?.aspect_ratio} ({d.page_ids?.length}页)
                        </span>
                        <span className="ml-2 shrink-0 text-indigo-600">查看对比</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div className="space-y-2 border-t border-slate-200 p-4">
              {project.previous_saved_snapshot && (
                <button
                  type="button"
                  onClick={handleRevertSavedOptions}
                  className="w-full rounded-xl border border-amber-200 bg-amber-50 py-2 text-[11px] font-bold text-amber-800 hover:bg-amber-100"
                >
                  撤回上一步保存的外观配置
                </button>
              )}
              <button
                type="button"
                disabled={isJobRunning || trialRunning}
                onClick={handleGenerateAllWithCurrent}
                className="w-full rounded-xl bg-indigo-600 py-2.5 text-xs font-bold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                保存当前外观并全部重新生成（{project.pages.length}页）
              </button>
              <div className="flex gap-2">
                {hasUnsavedStyleChanges && (
                  <button
                    type="button"
                    onClick={handleDiscardAllOverrides}
                    className="w-1/2 rounded-xl border border-slate-300 bg-white py-2.5 text-xs font-bold text-slate-600 hover:bg-slate-50"
                  >
                    放弃试跑调整
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setAppearanceOpen(false)}
                  className={`${hasUnsavedStyleChanges ? "w-1/2" : "w-full"} rounded-xl bg-slate-900 py-2.5 text-xs font-bold text-white hover:bg-slate-800`}
                >
                  关闭
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Human-Friendly 3-Option Export & Delivery Modal (T1.1) */}
      <ExportModal
        open={exportDrawerOpen}
        totalPages={project.pages.length}
        exportableCount={exportableCount}
        generatedCount={generatedCount}
        reconstructReadyCount={reconstructReadyCount}
        hasTextPages={hasTextPages}
        pendingCount={pendingCount}
        dirtyCount={dirtyCount}
        totalQaIssues={totalQaIssues}
        hasBrandKit={Boolean(project.brand_kit_id)}
        useAiInpaint={useAiInpaint}
        exportHistory={exportHistory}
        onToggleAiInpaint={setUseAiInpaint}
        onExport={(mode) => handleExport(mode)}
        onClose={() => setExportDrawerOpen(false)}
      />

      {/* Cross-Slide Metric & Terminology Consistency Copilot Modal */}
      <ConsistencyCopilotModal
        open={consistencyOpen}
        projectId={project.id}
        initialReport={consistencyReport}
        onProjectUpdated={(updated, freshAudit) => {
          onProjectUpdated(updated);
          setConsistencyReport(freshAudit);
        }}
        onNotify={onNotify}
        onClose={() => setConsistencyOpen(false)}
      />

      {/* Prompt Skill Inspector Modal */}
      <SkillInspectorModal
        open={skillInspectorOpen}
        skill={activeProjectSkill || promptSkills[0] || null}
        allSkills={promptSkills}
        onSelectSkill={(sk) => {
          setTrialDraftOptions((prev) => ({
            ...prev,
            prompt_skill_id: sk.id,
            preset_style: sk.preset_style,
          }));
          setTrialColorPalette(sk.palette);
          setTrialUseSmartColor(false);
          onNotify(`已切入「${sk.short_label}」试跑配置，可在右侧抽屉试跑或直接保存外观！`);
        }}
        onNotify={onNotify}
        onClose={() => setSkillInspectorOpen(false)}
      />

      {/* Brand Kit Modal */}
      <BrandKitModal
        open={brandKitOpen}
        projectId={project.id}
        activeBrandKitId={candidateBrandKitId}
        onClose={() => setBrandKitOpen(false)}
        onApplied={(updated) => {
          onProjectUpdated(updated);
          setTrialDraftOptions({});
          setTrialBrandKitId(undefined);
          setTrialColorPalette(null);
          setTrialUseSmartColor(null);
          setTrialPreviewDraft(null);
          setTrialComparePageId(null);
        }}
        onSelectForTrial={(kitId) => {
          setTrialBrandKitId(kitId);
          setBrandKitOpen(false);
        }}
        onNotify={onNotify}
      />

      {/* Single Slide Studio Modal (with Prev/Next navigation & shortcuts) */}
      {studioSlide && (
        <SlideStudioModal
          key={studioSlide.id}
          project={project}
          slide={studioSlide}
          slideIndex={studioSlideIndex}
          totalSlides={project.pages.length}
          initialInstruction={studioSeedInstruction}
          initialMode={studioInitialMode}
          curatedPalettes={meta.curated_palettes}
          onNavigateSlide={(nextIdx) => {
            if (nextIdx >= 0 && nextIdx < project.pages.length) {
              setStudioSeedInstruction("");
              setStudioPageId(project.pages[nextIdx].id);
            }
          }}
          onClose={() => {
            setStudioPageId(null);
            setStudioSeedInstruction("");
            setStudioInitialMode("view");
          }}
          onProjectUpdated={onProjectUpdated}
          onNotify={onNotify}
          onExportSingleEditable={(pid) => handleExport("editable_pptx", [pid])}
          onExportSingleNativeLayered={(pid) => handleExport("native_layered_pptx", [pid])}
        />
      )}

      {/* Review & Comment Share Modal */}
      {reviewOpen && (
        <ReviewShareModal
          project={project}
          initialPageId={reviewInitialPageId}
          onClose={() => {
            setReviewOpen(false);
            const url = new URL(window.location.href);
            if (url.searchParams.has("review")) {
              url.searchParams.delete("review");
              window.history.replaceState({}, "", url.pathname + url.search + url.hash);
            }
          }}
          onProjectUpdated={onProjectUpdated}
          onApplyCommentToStudio={(pageId, instruction) => {
            setReviewOpen(false);
            setStudioSeedInstruction(instruction);
            setStudioPageId(pageId);
          }}
          onNotify={onNotify}
        />
      )}

      {/* Color Studio Modal for Trial Draft (does not save until user applies) */}
      <ColorStudioModal
        open={trialColorModalOpen}
        curated={meta.curated_palettes}
        useSmartColor={candidateTrialOptions().use_smart_color}
        palette={candidateTrialOptions().color_palette}
        onClose={() => setTrialColorModalOpen(false)}
        onApply={async (smart, palette) => {
          setTrialUseSmartColor(smart);
          setTrialColorPalette(palette);
          setTrialColorModalOpen(false);
          onNotify("已临时套用新配色方案（尚未保存），点击「试跑效果图」即刻预览");
        }}
      />
    </div>
  );
};

// ---------------------------------------------------------------------------
// Streamlined Slide Card Row (Clean primary view + collapsible advanced drawer)
// ---------------------------------------------------------------------------

interface RowProps {
  projectId: string;
  page: SlideCard;
  index: number;
  total: number;
  roles: PageRole[];
  palette?: ColorPalette;
  aspectRatio?: string;
  disabled: boolean;
  onDragHandleStart: () => void;
  onDragHandleEnd: () => void;
  onPatch: (patch: {
    page_role?: PageRole;
    render_mode?: RenderMode;
    title?: string;
    content?: string;
    custom_prompt?: string;
    speaker_notes?: string;
    transparent_asset_prompt?: string;
  }) => Promise<void> | void;
  onMove: (dir: -1 | 1) => void;
  onDuplicate: () => void;
  onInsertAfter: () => void;
  onDelete: () => void;
  onGenerateSingle: () => void;
  onOpenStudio: () => void;
  onOpenTemplateStudio: () => void;
  onOpenReview: () => void;
  onUploadAsset: (file: File) => void;
  onDeleteAsset: (assetIndex: number) => void;
  onToggleExtractedAsset: (assetIndex: number, enabled: boolean) => void;
  onAiRewrite: (action: "concise" | "executive" | "to_table" | "add_notes") => Promise<void>;
}

const SlideRowCard: React.FC<RowProps> = ({
  page,
  index,
  total,
  roles,
  palette,
  aspectRatio,
  disabled,
  onDragHandleStart,
  onDragHandleEnd,
  onPatch,
  onMove,
  onDuplicate,
  onInsertAfter,
  onDelete,
  onGenerateSingle,
  onOpenStudio,
  onOpenTemplateStudio,
  onOpenReview,
  onUploadAsset,
  onDeleteAsset,
  onToggleExtractedAsset,
  onAiRewrite,
}) => {
  const [title, setTitle] = useState(page.title);
  const [content, setContent] = useState(page.content);
  const [customPrompt, setCustomPrompt] = useState(page.custom_prompt);
  const [speakerNotes, setSpeakerNotes] = useState(page.speaker_notes || "");
  const [transparentPrompt, setTransparentPrompt] = useState(
    page.layer_plan?.transparent_asset_prompt || ""
  );
  const [notesOpen, setNotesOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [rewriting, setRewriting] = useState<string | null>(null);
  const assetRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setTitle(page.title);
    setContent(page.content);
    setCustomPrompt(page.custom_prompt);
    setSpeakerNotes(page.speaker_notes || "");
    setTransparentPrompt(page.layer_plan?.transparent_asset_prompt || "");
  }, [
    page.id,
    page.title,
    page.content,
    page.custom_prompt,
    page.speaker_notes,
    page.layer_plan?.transparent_asset_prompt,
  ]);

  const role: PageRole = page.page_role || "正文页";
  const renderMode: RenderMode = page.render_mode || "auto";
  const plan = page.layer_plan;
  const effectiveRec = (page.resolved_render_mode as ConcreteRenderMode | undefined) || plan?.recommended_mode;
  const recMeta = effectiveRec ? REC_BADGE_META[effectiveRec] : null;
  const qaWarnings = page.qa_warnings || [];
  const unresolvedComments = (page.comments || []).filter((c) => !c.resolved).length;

  const triggerRewrite = async (action: "concise" | "executive" | "to_table" | "add_notes") => {
    setRewriting(action);
    try {
      // Flush any unsaved local text edits before invoking AI rewrite
      const pendingPatch: { title?: string; content?: string; custom_prompt?: string; speaker_notes?: string } = {};
      if (title !== page.title) pendingPatch.title = title;
      if (content !== page.content) pendingPatch.content = content;
      if (customPrompt !== page.custom_prompt) pendingPatch.custom_prompt = customPrompt;
      if (speakerNotes !== (page.speaker_notes || "")) pendingPatch.speaker_notes = speakerNotes;
      if (Object.keys(pendingPatch).length > 0) {
        await onPatch(pendingPatch);
      }
      await onAiRewrite(action);
      if (action === "add_notes") setNotesOpen(true);
    } finally {
      setRewriting(null);
    }
  };

  return (
    <div className="flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs transition hover:border-indigo-300/80 md:flex-row">
      {/* Left: Drag Handle + Page Index + Move */}
      <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/80 px-3 py-2 md:w-14 md:flex-col md:justify-center md:gap-1.5 md:border-b-0 md:border-r">
        <div
          draggable
          onDragStart={(e) => {
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", page.id);
            onDragHandleStart();
          }}
          onDragEnd={onDragHandleEnd}
          className="cursor-grab rounded p-1 text-slate-400 hover:bg-white hover:text-indigo-600 active:cursor-grabbing"
          title="按住此手柄拖拽调整页面顺序"
        >
          <GripVertical className="h-4 w-4" />
        </div>
        <button
          type="button"
          disabled={index === 0}
          onClick={() => onMove(-1)}
          title="上移"
          className="rounded p-1 text-slate-400 hover:bg-white hover:text-indigo-600 disabled:opacity-25"
        >
          <ArrowUp className="h-3.5 w-3.5" />
        </button>
        <div className="text-center">
          <div className="text-[9px] font-bold uppercase text-slate-400">P</div>
          <div className="text-sm font-black text-slate-700">{index + 1}</div>
        </div>
        <button
          type="button"
          disabled={index === total - 1}
          onClick={() => onMove(1)}
          title="下移"
          className="rounded p-1 text-slate-400 hover:bg-white hover:text-indigo-600 disabled:opacity-25"
        >
          <ArrowDown className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Center: Clean Title + Content + Quick AI Actions + Collapsible Notes/Advanced */}
      <div className="flex flex-1 flex-col space-y-2.5 p-4">
        {/* Top Row: Role + Title + Page Actions */}
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={role}
            onChange={(e) => onPatch({ page_role: e.target.value as PageRole })}
            className={`rounded-lg border px-2 py-1 text-[11px] font-bold outline-none ${ROLE_COLORS[role]}`}
          >
            {roles.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>

          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => title !== page.title && onPatch({ title })}
            placeholder="输入本页结论型标题…"
            className="min-w-0 flex-1 border-b border-slate-200 pb-1 text-sm font-bold text-slate-900 outline-none focus:border-indigo-500"
          />

          <div className="flex items-center gap-0.5">
            <button
              type="button"
              onClick={onDuplicate}
              title="复制本页"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <Copy className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onInsertAfter}
              title="在下方插入空白页"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-indigo-600"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onOpenReview}
              title="查看或添加评审批注"
              className="relative rounded-lg p-1.5 text-slate-400 hover:bg-amber-50 hover:text-amber-600"
            >
              <MessageSquare className="h-3.5 w-3.5" />
              {unresolvedComments > 0 && (
                <span className="absolute -right-0.5 -top-0.5 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-amber-500 text-[9px] font-bold text-white">
                  {unresolvedComments}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={onDelete}
              title="删除本页"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* QA Warnings Banner (Surfaced directly on the card!) */}
        {qaWarnings.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] text-amber-900">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
            <span className="font-bold">QA 提醒：</span>
            <span>{qaWarnings.join("；")}</span>
          </div>
        )}

        {/* Content Body or Original PDF Image Mode */}
        {page.type === "image" && page.source_image_url ? (
          <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50/40 p-3">
            <div className="flex items-center gap-3">
              <img
                src={page.source_image_url}
                alt="原稿截图"
                className="h-20 w-36 shrink-0 rounded-lg border border-amber-200 object-cover"
              />
              <div className="text-xs text-amber-900">
                <div className="font-bold">PDF / 截图原稿保图美化</div>
                <p className="mt-1 text-[11px] text-amber-800/80">
                  自动提取原稿文案并无损贴回勾选的真实照片/图表。
                </p>
              </div>
            </div>
            {page.extracted_assets.length > 0 && (
              <div>
                <div className="mb-1.5 text-[11px] font-bold text-slate-700">
                  原稿提取素材（勾选保留贴回，取消勾选则不保留）
                </div>
                <div className="flex flex-wrap gap-2">
                  {page.extracted_assets.map((asset, ai) => {
                    const enabled = asset.enabled !== false;
                    return (
                      <button
                        key={ai}
                        type="button"
                        onClick={() => onToggleExtractedAsset(ai, !enabled)}
                        className={`flex items-center gap-2 rounded-lg border px-2 py-1 text-[11px] transition ${
                          enabled
                            ? "border-emerald-300 bg-white text-slate-800"
                            : "border-slate-200 bg-slate-100 text-slate-400 line-through opacity-60"
                        }`}
                      >
                        {asset.cropped_url && (
                          <img src={asset.cropped_url} alt="" className="h-7 w-10 rounded object-cover" />
                        )}
                        <span className="max-w-[110px] truncate font-semibold">{asset.label || asset.type_label}</span>
                        {enabled && <Check className="h-3 w-3 text-emerald-600" />}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        ) : (
          <textarea
            rows={4}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            onBlur={() => content !== page.content && onPatch({ content })}
            placeholder="输入本页正文要点（支持 Markdown 列表与表格）…"
            className="w-full resize-none rounded-xl border border-slate-200 bg-slate-50/50 p-2.5 text-xs leading-relaxed text-slate-700 outline-none focus:border-indigo-400 focus:bg-white"
          />
        )}

        {/* Inline AI Quick Actions + Per-page Assets + Collapsible Toggles */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {page.type === "text" && (
              <>
                <button
                  type="button"
                  disabled={rewriting !== null}
                  onClick={() => triggerRewrite("concise")}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-45"
                >
                  {rewriting === "concise" ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3 text-indigo-500" />}
                  精简提炼
                </button>
                <button
                  type="button"
                  disabled={rewriting !== null}
                  onClick={() => triggerRewrite("executive")}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-45"
                >
                  {rewriting === "executive" && <Loader2 className="h-3 w-3 animate-spin" />}
                  高管口吻
                </button>
                <button
                  type="button"
                  disabled={rewriting !== null}
                  onClick={() => triggerRewrite("to_table")}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-45"
                >
                  {rewriting === "to_table" && <Loader2 className="h-3 w-3 animate-spin" />}
                  转对比表
                </button>
                <button
                  type="button"
                  disabled={rewriting !== null}
                  onClick={() => triggerRewrite("add_notes")}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:border-emerald-300 hover:text-emerald-700 disabled:opacity-45"
                >
                  {rewriting === "add_notes" ? <Loader2 className="h-3 w-3 animate-spin" /> : <Mic className="h-3 w-3 text-emerald-600" />}
                  AI 写讲稿
                </button>
              </>
            )}

            <input
              ref={assetRef}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) onUploadAsset(f);
              }}
            />
            <button
              type="button"
              disabled={(page.asset_paths?.length || 0) >= 5}
              onClick={() => assetRef.current?.click()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <ImagePlus className="h-3 w-3 text-indigo-500" />
              配图 ({page.asset_paths?.length || 0}/5)
            </button>
          </div>

          <div className="flex items-center gap-2 text-[11px]">
            <button
              type="button"
              onClick={() => setNotesOpen((v) => !v)}
              className={`inline-flex items-center gap-1 font-semibold ${
                speakerNotes ? "text-emerald-700" : "text-slate-500 hover:text-slate-700"
              }`}
            >
              <Mic className="h-3 w-3" />
              演讲备注{speakerNotes ? ` (${speakerNotes.length}字)` : ""}
            </button>

            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              className="inline-flex items-center gap-0.5 font-semibold text-slate-500 hover:text-slate-800"
            >
              <ChevronRight className={`h-3.5 w-3.5 transition ${advancedOpen ? "rotate-90" : ""}`} />
              高级排版
            </button>
          </div>
        </div>

        {/* Uploaded Per-Page Assets with Delete Button! */}
        {page.asset_urls && page.asset_urls.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {page.asset_urls.map((u, i) => (
              <div key={i} className="group relative h-12 w-16 overflow-hidden rounded-lg border border-slate-200">
                <img src={u} alt="" className="h-full w-full object-cover" />
                <button
                  type="button"
                  onClick={() => onDeleteAsset(i)}
                  title="移除该配图"
                  className="absolute right-0.5 top-0.5 rounded bg-slate-900/75 p-0.5 text-white opacity-0 transition group-hover:opacity-100 hover:bg-red-600"
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}

        {/* Collapsible Speaker Notes Editor */}
        {notesOpen && (
          <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/35 p-2.5">
            <div className="mb-1 flex items-center justify-between text-[11px] font-bold text-emerald-800">
              <span>演讲备注（自动写入导出 PPTX 备注栏与提词卡）</span>
            </div>
            <textarea
              rows={2}
              value={speakerNotes}
              onChange={(e) => setSpeakerNotes(e.target.value)}
              onBlur={() => speakerNotes !== (page.speaker_notes || "") && onPatch({ speaker_notes: speakerNotes })}
              placeholder="在此输入本页口播提示，或点击上方「AI 写讲稿」自动生成…"
              className="w-full resize-none rounded-lg border border-emerald-200 bg-white p-2 text-xs text-slate-700 outline-none focus:border-emerald-500"
            />
          </div>
        )}

        {/* Collapsible Advanced Layout & Render Mode Drawer (Hidden by default to reduce clutter!) */}
        {advancedOpen && (
          <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-[11px] font-bold text-slate-600">渲染方式</span>
                {page.type === "text" && (
                  <select
                    value={renderMode}
                    onChange={(e) => onPatch({ render_mode: e.target.value as RenderMode })}
                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-bold text-slate-700 outline-none focus:border-indigo-500"
                  >
                    {(Object.keys(RENDER_MODE_LABELS) as RenderMode[]).map((m) => (
                      <option key={m} value={m}>
                        {RENDER_MODE_LABELS[m]}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              {recMeta && (
                <span className={`rounded-md border px-2 py-0.5 text-[10px] font-bold ${recMeta.cls}`}>
                  {recMeta.label}
                </span>
              )}
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-bold text-amber-700">
                本页排版与配图提示词（可选，无需写配色）
              </label>
              <textarea
                rows={2}
                value={customPrompt}
                onChange={(e) => setCustomPrompt(e.target.value)}
                onBlur={() => customPrompt !== page.custom_prompt && onPatch({ custom_prompt: customPrompt })}
                placeholder="例如：左文右图布局，右侧绘制三阶段里程碑路线图"
                className="w-full resize-none rounded-lg border border-amber-200 bg-white p-2 text-xs text-slate-700 outline-none focus:border-amber-400"
              />
            </div>

            {page.type === "text" &&
              (renderMode === "hybrid_layered" ||
                (renderMode === "auto" && plan?.recommended_mode === "hybrid_layered")) && (
                <div>
                  <label className="mb-1 block text-[11px] font-bold text-violet-800">
                    透明独立插画描述（RGBA 抠图层）
                  </label>
                  <input
                    type="text"
                    value={transparentPrompt}
                    onChange={(e) => setTransparentPrompt(e.target.value)}
                    onBlur={() =>
                      transparentPrompt !== (page.layer_plan?.transparent_asset_prompt || "") &&
                      onPatch({ transparent_asset_prompt: transparentPrompt })
                    }
                    placeholder="例如：2.5D isometric smart factory illustration, pure transparent background"
                    className="w-full rounded-lg border border-violet-200 bg-white px-2.5 py-1.5 text-[11px] text-violet-950 outline-none focus:border-violet-500"
                  />
                </div>
              )}
          </div>
        )}
      </div>

      {/* Right: 16:9 Generated Slide Preview */}
      <div className="relative flex w-full shrink-0 flex-col items-center justify-center border-t border-slate-100 bg-slate-950/5 p-3 md:w-80 md:border-l md:border-t-0">
        <div className="group relative aspect-video w-full overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          {/* Status / Layer Badges */}
          <div className="pointer-events-none absolute left-2 top-2 z-10 flex flex-wrap gap-1">
            {page.content_dirty && page.generated_image_url && (
              <span className="rounded-md bg-amber-500 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                文案已改 · 待更新
              </span>
            )}
            {page.hybrid_spec && (
              <span className="rounded-md bg-violet-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                🧩 分层可编辑
              </span>
            )}
            {!page.hybrid_spec && page.svg_url && (
              <span className="rounded-md bg-indigo-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                🔷 原生矢量
              </span>
            )}
            {!page.generated_image_url && page.type === "text" && (() => {
              if (isVisualHeroPage(page, index)) {
                return (
                  <span className="rounded-md bg-indigo-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                    🎨 重点视觉页 · 建议 AI 精绘
                  </span>
                );
              }
              const previewSpec = inferClientTemplateSpec(page, index, title, content);
              if (previewSpec.layout_id === "smart_diagram") {
                const dName =
                  DIAGRAM_OPTIONS.find((d) => d.id === previewSpec.slots.diagram?.kind)?.name || "咨询关系图";
                return (
                  <span className="rounded-md bg-teal-600/95 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                    🔷 {dName} (0 Token)
                  </span>
                );
              }
              return (
                <span className="rounded-md bg-emerald-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs">
                  ⚡ 原生版式就绪 (0 Token)
                </span>
              );
            })()}
          </div>

          {page.generated_image_url ? (
            <>
              <img
                src={page.generated_image_url}
                alt={page.title}
                onClick={onOpenStudio}
                className="h-full w-full cursor-pointer object-cover transition group-hover:scale-[1.02]"
              />
              <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-1.5 bg-gradient-to-t from-slate-950/85 via-slate-950/50 to-transparent p-2 opacity-0 transition group-hover:opacity-100">
                <button
                  type="button"
                  onClick={onOpenStudio}
                  className="flex-1 rounded-lg bg-indigo-600 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-500"
                >
                  精修此页
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={onGenerateSingle}
                  title="重新生成本页"
                  className="rounded-lg bg-white/20 p-1.5 text-white backdrop-blur-xs hover:bg-white/30"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </button>
              </div>
            </>
          ) : page.type === "text" ? (
            <>
              <TemplateSlideThumb
                spec={inferClientTemplateSpec(page, index, title, content)}
                palette={palette}
                aspectRatio={aspectRatio}
                pageNum={index + 1}
                onClick={onOpenTemplateStudio}
              />
              <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-1.5 bg-gradient-to-t from-slate-950/85 via-slate-950/55 to-transparent p-2 opacity-0 transition group-hover:opacity-100">
                <button
                  type="button"
                  onClick={onOpenTemplateStudio}
                  className="flex-1 rounded-lg bg-white/95 py-1.5 text-[11px] font-bold text-slate-900 shadow-xs hover:bg-white"
                >
                  模板直编
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={onGenerateSingle}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-500 disabled:opacity-45"
                >
                  <Sparkles className="h-3 w-3" />
                  AI 精绘
                </button>
              </div>
            </>
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 p-4 text-center">
              <ImageIcon className="h-7 w-7 text-slate-300" />
              <button
                type="button"
                disabled={disabled}
                onClick={onGenerateSingle}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-1.5 text-xs font-bold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-45"
              >
                <Sparkles className="h-3.5 w-3.5" />
                美化原稿
              </button>
            </div>
          )}

          {page.status === "generating" && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-white/90 backdrop-blur-xs">
              <Loader2 className="h-7 w-7 animate-spin text-indigo-600" />
              <span className="text-xs font-bold text-indigo-700">AI 绘图中…</span>
            </div>
          )}
        </div>

        {page.status === "error" && page.error && (
          <div className="mt-2 w-full rounded-lg bg-red-50 px-2.5 py-1.5 text-[10px] font-medium text-red-700">
            {page.error}
          </div>
        )}
      </div>
    </div>
  );
};
