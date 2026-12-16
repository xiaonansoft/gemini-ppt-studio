import React, { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  Download,
  FileDown,
  Image as ImageIcon,
  ImagePlus,
  Layers,
  Loader2,
  Palette,
  Play,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
  Boxes,
} from "lucide-react";
import { api } from "../api";
import type {
  ColorPalette,
  ConcreteRenderMode,
  DeckOptions,
  JobState,
  MetaPayload,
  PageRole,
  Project,
  RenderMode,
  SlideCard,
} from "../types";
import { ColorStudioModal } from "./ColorStudioModal";
import { SlideStudioModal } from "./SlideStudioModal";

const RENDER_MODE_LABELS: Record<RenderMode, string> = {
  auto: "自动 (海报整图)",
  vector_svg: "🔷 100% 原生矢量形状 (SVG)",
  hybrid_layered: "🧩 原生表格卡片 + 透明插画",
  raster_editable: "🖼️ 海报整图 + 无痕擦字",
};

const REC_BADGE_META: Record<ConcreteRenderMode, { label: string; cls: string }> = {
  vector_svg: {
    label: "AI推荐：100%原生矢量形状",
    cls: "bg-indigo-50 text-indigo-700 border-indigo-200",
  },
  hybrid_layered: {
    label: "AI推荐：原生表格+透明RGBA插画",
    cls: "bg-violet-50 text-violet-700 border-violet-200",
  },
  raster_editable: {
    label: "AI推荐：高视觉海报底图",
    cls: "bg-amber-50 text-amber-700 border-amber-200",
  },
};

interface Props {
  project: Project;
  meta: MetaPayload;
  onProjectUpdated: (proj: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

const ROLE_COLORS: Record<PageRole, string> = {
  封面页: "bg-indigo-50 text-indigo-700 border-indigo-200",
  目录页: "bg-sky-50 text-sky-700 border-sky-200",
  章节过渡页: "bg-amber-50 text-amber-700 border-amber-200",
  正文页: "bg-slate-100 text-slate-700 border-slate-200",
  结束页: "bg-emerald-50 text-emerald-700 border-emerald-200",
};

export const DeckWorkspace: React.FC<Props> = ({
  project,
  meta,
  onProjectUpdated,
  onNotify,
}) => {
  const [activeJob, setActiveJob] = useState<JobState | null>(null);
  const [colorModalOpen, setColorModalOpen] = useState(false);
  const [studioPageId, setStudioPageId] = useState<string | null>(null);
  const [styleUploading, setStyleUploading] = useState(false);
  const [bgUploading, setBgUploading] = useState(false);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [useAiInpaint, setUseAiInpaint] = useState(false);

  const styleRef = useRef<HTMLInputElement>(null);
  const bgRef = useRef<HTMLInputElement>(null);

  // Re-attach to any running backend job when opening/refreshing a project (and clear stale job from previous project)
  useEffect(() => {
    let cancelled = false;
    setActiveJob(null);
    api
      .getActiveJob(project.id)
      .then((res) => {
        if (!cancelled) {
          setActiveJob(res.job || null);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [project.id]);

  // Poll active background job (generation or export)
  useEffect(() => {
    if (!activeJob || activeJob.status === "completed" || activeJob.status === "failed") {
      return;
    }
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.getJob(activeJob.id);
        setActiveJob(latest);
        if (latest.kind === "generate") {
          const fresh = await api.getProject(project.id);
          onProjectUpdated(fresh);
        }
        if (latest.status === "completed") {
          window.clearInterval(timer);
          if (latest.kind === "export" && latest.result?.download_url) {
            onNotify(`导出成功：${latest.result.filename}`);
            const a = document.createElement("a");
            a.href = latest.result.download_url;
            a.download = latest.result.filename || "export.pptx";
            document.body.appendChild(a);
            a.click();
            a.remove();
          } else if (latest.kind === "generate") {
            onNotify("成套幻灯片生成完成！");
          }
        } else if (latest.status === "failed") {
          window.clearInterval(timer);
          onNotify(latest.error || "任务执行失败", true);
        }
      } catch {
        // Keep polling on transient error
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeJob?.id, activeJob?.status, project.id]);

  const updateOptions = async (patch: Partial<DeckOptions>) => {
    try {
      const updated = await api.patchProject(project.id, {
        options: { ...project.options, ...patch },
      });
      onProjectUpdated(updated);
    } catch (e: any) {
      onNotify(e.message || "更新参数失败", true);
    }
  };

  const handleApplyColor = async (useSmartColor: boolean, colorPalette: ColorPalette) => {
    await updateOptions({ use_smart_color: useSmartColor, color_palette: colorPalette });
    onNotify("全局配色基因已更新");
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

  const handleGenerate = async (pageIds?: string[], regenerateExisting = false) => {
    try {
      const job = await api.startGenerate(project.id, {
        page_ids: pageIds,
        regenerate_existing: regenerateExisting,
      });
      setActiveJob(job);
    } catch (err: any) {
      onNotify(err.message || "启动生成失败", true);
    }
  };

  const handleExport = async (
    mode: "native_layered_pptx" | "editable_pptx" | "reconstruct_pptx" | "image_pptx" | "pdf",
    pageIds?: string[]
  ) => {
    setExportMenuOpen(false);
    try {
      const job = await api.startExport(project.id, {
        mode,
        page_ids: pageIds,
        use_ai_inpaint: useAiInpaint,
      });
      setActiveJob(job);
    } catch (err: any) {
      onNotify(err.message || "启动导出失败", true);
    }
  };

  const [reconstructingIds, setReconstructingIds] = useState<string[]>([]);

  const handleReconstructAll = async () => {
    if (isJobRunning) return;
    const ids = project.pages
      .filter((p) => p.generated_image_url && !p.reconstruct_spec)
      .map((p) => p.id);
    if (ids.length === 0) {
      onNotify("所有已生成页面都已完成逆向重建");
      return;
    }
    setReconstructingIds(ids);
    try {
      for (let i = 0; i < ids.length; i++) {
        onNotify(`正在逆向重建第 ${i + 1}/${ids.length} 页（拆解原生形状与文本框）…`);
        const updated = await api.reconstructLayer(project.id, ids[i]);
        onProjectUpdated(updated);
      }
      onNotify(`逆向重建完成：${ids.length} 页已变为 100% 原生可编辑 PPT 元素`);
    } catch (err: any) {
      onNotify(err.message || "逆向重建失败", true);
    } finally {
      setReconstructingIds([]);
    }
  };

  const handleReconstructOne = async (pageId: string) => {
    setReconstructingIds((prev) => [...prev, pageId]);
    try {
      const updated = await api.reconstructLayer(project.id, pageId);
      onProjectUpdated(updated);
      onNotify("本页已逆向重建为原生可编辑元素");
    } catch (err: any) {
      onNotify(err.message || "逆向重建失败", true);
    } finally {
      setReconstructingIds((prev) => prev.filter((x) => x !== pageId));
    }
  };

  const handleApplyAiLayerModes = async () => {
    try {
      const updated = await api.applyLayerModes(project.id);
      onProjectUpdated(updated);
      const vec = updated.pages.filter((p) => p.render_mode === "vector_svg").length;
      const hyb = updated.pages.filter((p) => p.render_mode === "hybrid_layered").length;
      const ras = updated.pages.filter((p) => p.render_mode === "raster_editable").length;
      onNotify(`已套用 AI 智能分层方案：${vec} 页 100%原生矢量 · ${hyb} 页 原生表格+透明插画 · ${ras} 页 海报整图`);
    } catch (err: any) {
      onNotify(err.message || "套用分层方案失败", true);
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
    const updated = await api.reorderPages(project.id, ids);
    onProjectUpdated(updated);
  };

  const handleDeletePage = async (pageId: string) => {
    const updated = await api.deletePage(project.id, pageId);
    onProjectUpdated(updated);
  };

  const handleAddPage = async () => {
    const updated = await api.addPage(project.id, {
      type: "text",
      page_role: "正文页",
      title: `新页面 ${project.pages.length + 1}`,
      content: "",
    });
    onProjectUpdated(updated);
  };

  const generatedCount = project.pages.filter((p) => !!p.generated_image_url).length;
  const nativeLayeredReadyCount = project.pages.filter((p) => !!p.svg_url || !!p.hybrid_spec).length;
  const reconstructReadyCount = project.pages.filter((p) => !!p.reconstruct_spec).length;
  const exportableCount = project.pages.filter(
    (p) => !!p.generated_image_url || !!p.svg_url || !!p.hybrid_spec || !!p.reconstruct_spec
  ).length;
  const pendingCount = project.pages.length - generatedCount;
  const isJobRunning = activeJob?.status === "running" || activeJob?.status === "queued";
  const studioSlide = project.pages.find((p) => p.id === studioPageId) || null;

  return (
    <div className="mx-auto max-w-7xl space-y-5 px-5 py-6">
      {/* Top Action & Visual DNA Bar */}
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <input
              key={project.id}
              type="text"
              defaultValue={project.name}
              onBlur={(e) => {
                const v = e.target.value.trim();
                if (v && v !== project.name) {
                  api.patchProject(project.id, { name: v }).then(onProjectUpdated);
                }
              }}
              className="w-full max-w-xl bg-transparent text-xl font-black tracking-tight text-slate-900 outline-none focus:underline"
            />
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span>共 {project.pages.length} 页</span>
              <span>·</span>
              <span className="font-semibold text-emerald-700">已生成 {generatedCount} 页</span>
              <span>·</span>
              <span>画幅 {project.options.aspect_ratio} / {project.options.image_size}</span>
              {project.options.seed && (
                <>
                  <span>·</span>
                  <span className="font-mono text-[11px] text-slate-400">Seed #{project.options.seed}</span>
                </>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              disabled={isJobRunning || project.pages.length === 0}
              onClick={handleApplyAiLayerModes}
              title="按每页内容结构自动分配：100%原生矢量形状 / 原生表格+透明RGBA插画 / 高视觉海报"
              className="inline-flex items-center gap-1.5 rounded-xl border border-violet-200 bg-violet-50 px-3.5 py-2.5 text-xs font-bold text-violet-800 shadow-2xs transition hover:bg-violet-100 disabled:opacity-50"
            >
              <Layers className="h-3.5 w-3.5 text-violet-600" />
              套用 AI 分层方案
            </button>

            <button
              type="button"
              disabled={isJobRunning || reconstructingIds.length > 0 || generatedCount === 0}
              onClick={handleReconstructAll}
              title="把已生成的效果图逆向拆解为 100% 原生可编辑 PPT 元素（形状/表格/文本框）"
              className="inline-flex items-center gap-1.5 rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs font-bold text-sky-800 shadow-2xs transition hover:bg-sky-100 disabled:opacity-50"
            >
              {reconstructingIds.length > 0 ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-600" />
              ) : (
                <Boxes className="h-3.5 w-3.5 text-sky-600" />
              )}
              {reconstructingIds.length > 0
                ? `逆向重建中 (${reconstructingIds.length})`
                : `逆向重建原生元素 (${reconstructReadyCount}/${generatedCount})`}
            </button>

            <button
              type="button"
              disabled={isJobRunning || project.pages.length === 0}
              onClick={() => handleGenerate(undefined, pendingCount === 0)}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-50"
            >
              {isJobRunning && activeJob?.kind === "generate" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4 fill-current" />
              )}
              {pendingCount > 0 ? `一键批量生成待生图 (${pendingCount} 页)` : "全部重新生成"}
            </button>

            {/* One-Click Best Default Export + Dropdown for Other Formats */}
            <div className="relative inline-flex rounded-xl shadow-sm">
              <button
                type="button"
                disabled={isJobRunning || exportableCount === 0}
                onClick={() => handleExport("native_layered_pptx")}
                title="一键导出最优可编辑 PPTX（有分层页自动转原生形状/表格，海报页自动无痕抠字变文本框）"
                className="inline-flex items-center gap-2 rounded-l-xl bg-emerald-600 px-4 py-2.5 text-xs font-bold text-white transition hover:bg-emerald-700 disabled:opacity-45"
              >
                <Download className="h-4 w-4" />
                一键导出可编辑 PPTX
              </button>
              <button
                type="button"
                disabled={isJobRunning || exportableCount === 0}
                onClick={() => setExportMenuOpen((v) => !v)}
                title="更多导出格式（纯图片版 PPTX / PDF / 高级选项）"
                className="inline-flex items-center rounded-r-xl border-l border-emerald-500/60 bg-emerald-600 px-2.5 py-2.5 text-white transition hover:bg-emerald-700 disabled:opacity-45"
              >
                <ChevronDown className="h-4 w-4" />
              </button>

              {exportMenuOpen && (
                <div className="absolute right-0 top-full z-30 mt-2 w-84 rounded-2xl border border-slate-200 bg-white p-3 shadow-xl">
                  <div className="mb-2 border-b border-slate-100 pb-2 text-xs font-bold text-slate-500">
                    选择导出格式（共 {exportableCount} 页）
                  </div>
                  <div className="space-y-1.5">
                    <button
                      type="button"
                      onClick={() => handleExport("native_layered_pptx")}
                      className="flex w-full items-start gap-3 rounded-xl border border-emerald-200 bg-emerald-50/80 p-3 text-left transition hover:bg-emerald-100/80"
                    >
                      <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700" />
                      <div>
                        <div className="text-xs font-extrabold text-emerald-950">
                          可编辑 PPTX（默认最优 · 推荐）
                        </div>
                        <div className="mt-0.5 text-[11px] leading-snug text-emerald-900/80">
                          文字和标题全部变成 PPT 文本框可直接改字；分层页自动输出原生表格与形状
                        </div>
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={() => handleExport("reconstruct_pptx")}
                      className="flex w-full items-start gap-3 rounded-xl border border-sky-200 bg-sky-50/70 p-3 text-left transition hover:bg-sky-100/70"
                    >
                      <Boxes className="mt-0.5 h-4 w-4 shrink-0 text-sky-700" />
                      <div>
                        <div className="text-xs font-extrabold text-sky-950">
                          原生重建版 PPTX（100% 完全可编辑 · 效果图拆解）
                        </div>
                        <div className="mt-0.5 text-[11px] leading-snug text-sky-900/80">
                          把整页效果图逆向拆成原生形状 / 表格 / 文本框，每个卡片与数字都能点选改色改字（未重建的页会自动补做）
                        </div>
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={() => handleExport("image_pptx")}
                      className="flex w-full items-start gap-3 rounded-xl border border-slate-200 p-2.5 text-left transition hover:bg-slate-50"
                    >
                      <FileDown className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
                      <div>
                        <div className="text-xs font-bold text-slate-800">
                          纯图片版 PPTX（大屏播放 100% 零偏差）
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-500">
                          每页是一张 2K 超清整图（不可改字），定稿上台放映绝不跑版
                        </div>
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={() => handleExport("pdf")}
                      className="flex w-full items-start gap-3 rounded-xl border border-slate-200 p-2.5 text-left transition hover:bg-slate-50"
                    >
                      <FileDown className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                      <div>
                        <div className="text-xs font-bold text-slate-800">
                          高清 PDF 文档
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-500">
                          适合微信 / 邮件发给领导审阅或打印存档
                        </div>
                      </div>
                    </button>

                    <label className="mt-1 flex cursor-pointer items-start gap-2 rounded-lg bg-slate-50 px-2.5 py-2 text-[11px] text-slate-500">
                      <input
                        type="checkbox"
                        checked={useAiInpaint}
                        onChange={(e) => setUseAiInpaint(e.target.checked)}
                        className="mt-0.5 accent-emerald-600"
                      />
                      <span>
                        高级：用 AI 重绘补全擦字后的复杂照片纹理（耗时慢且额外计费，常规纯色/渐变/卡片 PPT 无需勾选）
                      </span>
                    </label>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Visual Control Strip: Style Preset, Color Studio, Style Reference Clone, Fixed BG, Image Size */}
        <div className="mt-4 grid grid-cols-1 gap-3 border-t border-slate-100 pt-4 md:grid-cols-2 lg:grid-cols-5">
          {/* Preset Style */}
          <div>
            <label className="mb-1 flex items-center gap-1 text-[11px] font-bold text-slate-500">
              <SlidersHorizontal className="h-3 w-3" />
              预设风格
            </label>
            <select
              value={project.options.preset_style}
              onChange={(e) => updateOptions({ preset_style: e.target.value })}
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none focus:border-indigo-500"
            >
              {meta.preset_styles.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>

          {/* Color Studio */}
          <div>
            <label className="mb-1 flex items-center gap-1 text-[11px] font-bold text-slate-500">
              <Palette className="h-3 w-3" />
              全局配色基因
            </label>
            <button
              type="button"
              onClick={() => setColorModalOpen(true)}
              className="flex w-full items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 hover:border-indigo-300"
            >
              <span className="flex items-center gap-2 truncate">
                {project.options.use_smart_color ? (
                  <>
                    <span className="h-3.5 w-3.5 rounded-full bg-gradient-to-br from-indigo-500 to-pink-500" />
                    AI 智能配色
                  </>
                ) : (
                  <>
                    <span className="flex -space-x-1">
                      <span
                        className="h-3.5 w-3.5 rounded-full border border-white"
                        style={{ background: project.options.color_palette.main }}
                      />
                      <span
                        className="h-3.5 w-3.5 rounded-full border border-white"
                        style={{ background: project.options.color_palette.secondary }}
                      />
                      <span
                        className="h-3.5 w-3.5 rounded-full border border-white"
                        style={{ background: project.options.color_palette.accent }}
                      />
                    </span>
                    锁定三色
                  </>
                )}
              </span>
              <span className="text-[10px] text-indigo-600">编辑</span>
            </button>
          </div>

          {/* Resolution & Aspect */}
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-[11px] font-bold text-slate-500">比例</label>
              <select
                value={project.options.aspect_ratio}
                onChange={(e) => updateOptions({ aspect_ratio: e.target.value as any })}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-bold text-slate-800"
              >
                {["16:9", "4:3", "1:1", "9:16", "21:9"].map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-bold text-slate-500">分辨率</label>
              <select
                value={project.options.image_size}
                onChange={(e) => updateOptions({ image_size: e.target.value as any })}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-bold text-slate-800"
              >
                {["1K", "2K", "4K"].map((sz) => (
                  <option key={sz} value={sz}>
                    {sz}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* 5. Style Reference Clone */}
          <div>
            <label className="mb-1 flex items-center gap-1 text-[11px] font-bold text-slate-500">
              <Wand2 className="h-3 w-3 text-indigo-600" />
              ⑤ 参考图/PDF 风格克隆
            </label>
            <input
              ref={styleRef}
              type="file"
              accept="image/*,.pdf"
              className="hidden"
              onChange={handleStyleUpload}
            />
            {project.style_gene ? (
              <div className="flex items-center justify-between gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-2.5 py-1.5">
                <div className="min-w-0">
                  <div className="truncate text-[11px] font-bold text-indigo-800">
                    {project.style_gene.name}
                  </div>
                  <div className="text-[10px] text-indigo-600">
                    {project.style_gene.regions.length} 页型切片 · {project.style_gene.background_tone || "auto"}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleClearStyle}
                  className="rounded p-1 text-indigo-400 hover:bg-indigo-100 hover:text-indigo-700"
                  title="清除风格克隆"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={styleUploading}
                onClick={() => styleRef.current?.click()}
                className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-indigo-300 bg-indigo-50/40 px-3 py-2 text-xs font-bold text-indigo-700 hover:bg-indigo-50"
              >
                {styleUploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                {styleUploading ? "解析页型切片…" : "上传参考图 / PDF"}
              </button>
            )}
          </div>

          {/* Fixed Background Canvas */}
          <div>
            <label className="mb-1 flex items-center gap-1 text-[11px] font-bold text-slate-500">
              <Layers className="h-3 w-3" />
              固定空白底图画布
            </label>
            <input ref={bgRef} type="file" accept="image/*" className="hidden" onChange={handleBgUpload} />
            {project.options.bg_image_url ? (
              <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-2.5 py-1.5">
                <span className="truncate text-[11px] font-bold text-emerald-800">已锁定固定画布</span>
                <button
                  type="button"
                  onClick={() => api.clearGlobalBg(project.id).then(onProjectUpdated)}
                  className="rounded p-1 text-emerald-600 hover:bg-emerald-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={bgUploading}
                onClick={() => bgRef.current?.click()}
                className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-600 hover:border-slate-400"
              >
                {bgUploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ImagePlus className="h-3.5 w-3.5" />}
                上传企业母版底图
              </button>
            )}
          </div>
        </div>

        {/* Active Job Progress Bar */}
        {activeJob && (activeJob.status === "running" || activeJob.status === "queued") && (
          <div className="mt-4 rounded-xl border border-indigo-200 bg-indigo-50/70 p-3.5">
            <div className="mb-1.5 flex items-center justify-between text-xs font-bold text-indigo-900">
              <span className="flex items-center gap-2">
                <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
                {activeJob.message}
              </span>
              <span className="flex items-center gap-2.5">
                <span className="font-mono">
                  {activeJob.done} / {activeJob.total}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    api
                      .cancelJob(activeJob.id)
                      .then((j) => {
                        setActiveJob(j);
                        onNotify("已发送取消指令，已完成页进度已自动保留");
                      })
                      .catch(() => {})
                  }
                  className="rounded-lg border border-rose-200 bg-white px-2.5 py-0.5 text-[11px] font-bold text-rose-600 hover:bg-rose-50"
                >
                  暂停 / 取消
                </button>
              </span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-indigo-200/70">
              <div
                className="h-full rounded-full bg-indigo-600 transition-all duration-300"
                style={{
                  width: `${Math.max(8, Math.round((activeJob.done / Math.max(1, activeJob.total)) * 100))}%`,
                }}
              />
            </div>
          </div>
        )}
      </div>

      {/* Slide Cards List */}
      <div className="space-y-4">
        {project.pages.map((page, idx) => (
          <SlideRowCard
            key={page.id}
            projectId={project.id}
            page={page}
            index={idx}
            total={project.pages.length}
            roles={meta.page_roles}
            disabled={isJobRunning}
            onPatch={(patch) => handlePatchPage(page.id, patch)}
            onMove={(dir) => handleMovePage(idx, dir)}
            onDelete={() => handleDeletePage(page.id)}
            onGenerateSingle={() => handleGenerate([page.id], true)}
            onOpenStudio={() => setStudioPageId(page.id)}
            onUploadAsset={async (f) => {
              const updated = await api.uploadPageAsset(project.id, page.id, f);
              onProjectUpdated(updated);
              onNotify("已添加本页专属配图");
            }}
          />
        ))}

        <button
          type="button"
          onClick={handleAddPage}
          className="flex w-full items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-slate-300 bg-white/70 py-4 text-xs font-bold text-slate-500 transition hover:border-indigo-400 hover:bg-indigo-50/40 hover:text-indigo-700"
        >
          <Plus className="h-4 w-4" />
          新增一页幻灯片卡片
        </button>
      </div>

      <ColorStudioModal
        open={colorModalOpen}
        curated={meta.curated_palettes}
        useSmartColor={project.options.use_smart_color}
        palette={project.options.color_palette}
        onClose={() => setColorModalOpen(false)}
        onApply={handleApplyColor}
      />

      {studioSlide && (
        <SlideStudioModal
          project={project}
          slide={studioSlide}
          curatedPalettes={meta.curated_palettes}
          onClose={() => setStudioPageId(null)}
          onProjectUpdated={onProjectUpdated}
          onNotify={onNotify}
          onExportSingleEditable={(pid) => {
            setStudioPageId(null);
            handleExport("editable_pptx", [pid]);
          }}
          onExportSingleNativeLayered={(pid) => {
            setStudioPageId(null);
            handleExport("native_layered_pptx", [pid]);
          }}
        />
      )}
    </div>
  );
};

interface RowProps {
  projectId: string;
  page: SlideCard;
  index: number;
  total: number;
  roles: PageRole[];
  disabled: boolean;
  onPatch: (p: any) => void;
  onMove: (dir: -1 | 1) => void;
  onDelete: () => void;
  onGenerateSingle: () => void;
  onOpenStudio: () => void;
  onUploadAsset: (file: File) => void;
}

const SlideRowCard: React.FC<RowProps> = ({
  page,
  index,
  total,
  roles,
  disabled,
  onPatch,
  onMove,
  onDelete,
  onGenerateSingle,
  onOpenStudio,
  onUploadAsset,
}) => {
  const [title, setTitle] = useState(page.title);
  const [content, setContent] = useState(page.content);
  const [customPrompt, setCustomPrompt] = useState(page.custom_prompt);
  const [transparentPrompt, setTransparentPrompt] = useState(
    page.layer_plan?.transparent_asset_prompt || ""
  );
  const assetRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setTitle(page.title);
    setContent(page.content);
    setCustomPrompt(page.custom_prompt);
    setTransparentPrompt(page.layer_plan?.transparent_asset_prompt || "");
  }, [
    page.id,
    page.title,
    page.content,
    page.custom_prompt,
    page.layer_plan?.transparent_asset_prompt,
  ]);

  const role: PageRole = page.page_role || "正文页";
  const renderMode: RenderMode = page.render_mode || "auto";
  const plan = page.layer_plan;
  const recMeta = plan ? REC_BADGE_META[plan.recommended_mode] : null;

  return (
    <div className="flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs transition hover:border-indigo-300/80 md:flex-row">
      {/* Page Index + Move Strip */}
      <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/80 px-3 py-2 md:w-14 md:flex-col md:justify-center md:gap-2 md:border-b-0 md:border-r">
        <button
          type="button"
          disabled={index === 0}
          onClick={() => onMove(-1)}
          className="rounded-md p-1 text-slate-400 hover:bg-white hover:text-indigo-600 disabled:opacity-25"
        >
          <ArrowUp className="h-3.5 w-3.5" />
        </button>
        <div className="text-center">
          <div className="text-[9px] font-bold uppercase text-slate-400">Page</div>
          <div className="text-base font-black text-slate-700">{index + 1}</div>
        </div>
        <button
          type="button"
          disabled={index === total - 1}
          onClick={() => onMove(1)}
          className="rounded-md p-1 text-slate-400 hover:bg-white hover:text-indigo-600 disabled:opacity-25"
        >
          <ArrowDown className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Middle: Content & Custom Prompt */}
      <div className="grid flex-1 grid-cols-1 gap-4 p-4 lg:grid-cols-12">
        <div className="flex flex-col space-y-2 lg:col-span-7">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={role}
              onChange={(e) => onPatch({ page_role: e.target.value })}
              className={`rounded-lg border px-2 py-1 text-[11px] font-bold outline-none ${ROLE_COLORS[role]}`}
            >
              {roles.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
            {page.type === "text" && (
              <select
                value={renderMode}
                onChange={(e) => onPatch({ render_mode: e.target.value as RenderMode })}
                title="选择本页分层渲染与 PPTX 组装方式"
                className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-bold text-slate-700 outline-none focus:border-indigo-500"
              >
                {(Object.keys(RENDER_MODE_LABELS) as RenderMode[]).map((m) => (
                  <option key={m} value={m}>
                    {RENDER_MODE_LABELS[m]}
                  </option>
                ))}
              </select>
            )}
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onBlur={() => title !== page.title && onPatch({ title })}
              placeholder="输入页面标题…"
              className="min-w-0 flex-1 border-b border-slate-200 pb-1 text-sm font-bold text-slate-900 outline-none focus:border-indigo-500"
            />
            <button
              type="button"
              onClick={onDelete}
              title="删除页面"
              className="rounded-lg p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>

          {page.type === "text" && plan && recMeta && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-slate-100 bg-slate-50/90 px-2.5 py-1.5 text-[11px]">
              <span className={`rounded-md border px-1.5 py-0.5 font-bold ${recMeta.cls}`}>
                {recMeta.label}
              </span>
              {renderMode !== plan.recommended_mode && (
                <button
                  type="button"
                  onClick={() => onPatch({ render_mode: plan.recommended_mode })}
                  className="rounded-md bg-indigo-600 px-1.5 py-0.5 text-[10px] font-bold text-white hover:bg-indigo-500"
                >
                  一键套用
                </button>
              )}
              {plan.native_components?.slice(0, 4).map((comp, ci) => (
                <span
                  key={ci}
                  className="rounded bg-white px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 ring-1 ring-slate-200/80"
                >
                  {comp}
                </span>
              ))}
              {plan.layer_summary && (
                <span className="truncate text-[10px] text-slate-500" title={plan.layer_summary}>
                  {plan.layer_summary}
                </span>
              )}
            </div>
          )}

          {page.type === "image" && page.source_image_url ? (
            <div className="flex items-center gap-3 rounded-xl border border-amber-200 bg-amber-50/40 p-2.5">
              <img
                src={page.source_image_url}
                alt="原稿截图"
                className="h-24 w-40 shrink-0 rounded-lg border border-amber-200 object-cover"
              />
              <div className="text-xs leading-relaxed text-amber-900">
                <div className="font-bold">PDF / 截图原稿美化模式</div>
                <p className="mt-1 text-[11px] text-amber-800/80">
                  生成时自动执行双通保图：先用 Gemini 抽离排版文案与真实照片/图表并裁切，出图后二次定位并无损贴回原始高清配图。
                </p>
                {page.extracted_assets.length > 0 && (
                  <div className="mt-1.5 text-[11px] font-bold text-emerald-700">
                    已提取并保留 {page.extracted_assets.length} 个真实素材
                  </div>
                )}
              </div>
            </div>
          ) : (
            <textarea
              rows={4}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              onBlur={() => content !== page.content && onPatch({ content })}
              placeholder="输入页面正文内容（支持 Markdown 列表与表格）…"
              className="w-full flex-1 resize-none rounded-xl border border-slate-200 bg-slate-50/50 p-2.5 text-xs leading-relaxed text-slate-700 outline-none focus:border-indigo-400 focus:bg-white"
            />
          )}
        </div>

        {/* Custom Page Prompt + Per-Page Assets */}
        <div className="flex flex-col space-y-2 border-t border-slate-100 pt-3 lg:col-span-5 lg:border-l lg:border-t-0 lg:pl-4 lg:pt-0">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold text-amber-700">排版与配图提示词</span>
            <div>
              <input
                ref={assetRef}
                type="file"
                accept="image/*"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) onUploadAsset(f);
                }}
              />
              <button
                type="button"
                onClick={() => assetRef.current?.click()}
                className="inline-flex items-center gap-1 rounded-md bg-indigo-50 px-2 py-0.5 text-[10px] font-bold text-indigo-700 hover:bg-indigo-100"
              >
                <ImagePlus className="h-3 w-3" />
                添加配图 ({page.asset_paths?.length || 0}/5)
              </button>
            </div>
          </div>

          <textarea
            rows={renderMode === "hybrid_layered" ? 3 : 4}
            value={customPrompt}
            onChange={(e) => setCustomPrompt(e.target.value)}
            onBlur={() => customPrompt !== page.custom_prompt && onPatch({ custom_prompt: customPrompt })}
            placeholder="例如：左文右图布局，右侧绘制三阶段里程碑路线图（无需写配色，由全局色板统一控制）"
            className="w-full flex-1 resize-none rounded-xl border border-amber-200/70 bg-amber-50/30 p-2.5 text-xs leading-relaxed text-amber-900 placeholder:text-amber-600/50 outline-none focus:border-amber-400 focus:bg-white"
          />

          {page.type === "text" &&
            (renderMode === "hybrid_layered" ||
              (renderMode === "auto" && plan?.recommended_mode === "hybrid_layered")) && (
              <div className="rounded-xl border border-violet-200/80 bg-violet-50/40 p-2">
                <div className="mb-1 text-[10px] font-bold text-violet-800">
                  🧩 透明 RGBA 独立插画提示词（Nano Banana 3 抠图独立图层）
                </div>
                <input
                  type="text"
                  value={transparentPrompt}
                  onChange={(e) => setTransparentPrompt(e.target.value)}
                  onBlur={() =>
                    transparentPrompt !== (page.layer_plan?.transparent_asset_prompt || "") &&
                    onPatch({ transparent_asset_prompt: transparentPrompt })
                  }
                  placeholder="例如：2.5D isometric industrial drone & robot inspection scene, pure transparent background"
                  className="w-full rounded-lg border border-violet-200 bg-white px-2 py-1 text-[11px] text-violet-950 outline-none focus:border-violet-500"
                />
              </div>
            )}

          {page.asset_urls && page.asset_urls.length > 0 && (
            <div className="flex gap-1.5 overflow-x-auto">
              {page.asset_urls.map((u, i) => (
                <img
                  key={i}
                  src={u}
                  alt=""
                  className="h-10 w-10 rounded-md border border-slate-200 object-cover"
                />
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Right: 16:9 Generated Slide Preview */}
      <div className="relative flex w-full shrink-0 flex-col items-center justify-center border-t border-slate-100 bg-slate-950/5 p-3 md:w-80 md:border-l md:border-t-0">
        <div className="group relative aspect-video w-full overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          {(page.hybrid_spec || page.svg_url) && (
            <div className="pointer-events-none absolute left-2 top-2 z-10 flex gap-1">
              {page.hybrid_spec && (
                <span className="rounded-md bg-violet-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs backdrop-blur-xs">
                  🧩 原生表格+RGBA插画
                </span>
              )}
              {!page.hybrid_spec && page.svg_url && (
                <span className="rounded-md bg-indigo-600/90 px-2 py-0.5 text-[10px] font-bold text-white shadow-xs backdrop-blur-xs">
                  🔷 100% 矢量形状就绪
                </span>
              )}
            </div>
          )}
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
                  进入精修工作台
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
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 p-4 text-center">
              <ImageIcon className="h-7 w-7 text-slate-300" />
              <button
                type="button"
                disabled={disabled}
                onClick={onGenerateSingle}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-1.5 text-xs font-bold text-white shadow-xs hover:bg-amber-600 disabled:opacity-45"
              >
                <Sparkles className="h-3.5 w-3.5" />
                单独生成本页
              </button>
            </div>
          )}

          {page.status === "generating" && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-white/90 backdrop-blur-xs">
              <Loader2 className="h-7 w-7 animate-spin text-indigo-600" />
              <span className="text-xs font-bold text-indigo-700">Nano Banana 3 绘图中…</span>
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
