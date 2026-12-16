import React, { useRef, useState } from "react";
import {
  FileSpreadsheet,
  FileText,
  FileUp,
  Globe,
  ImagePlus,
  Loader2,
  PlusSquare,
  Sparkles,
  Wand2,
} from "lucide-react";
import { api } from "../api";
import type { MetaPayload, Project } from "../types";

interface Props {
  meta: MetaPayload;
  onProjectCreated: (project: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

export const CreationHub: React.FC<Props> = ({ meta, onProjectCreated, onNotify }) => {
  const [theme, setTheme] = useState("");
  const [requirements, setRequirements] = useState("");
  const [pageCount, setPageCount] = useState(10);
  const [presetStyle, setPresetStyle] = useState("简洁商务");
  const [useSearch, setUseSearch] = useState(true);

  const [rawText, setRawText] = useState("");
  const [busyMode, setBusyMode] = useState<string | null>(null);

  const wordRef = useRef<HTMLInputElement>(null);
  const pdfRef = useRef<HTMLInputElement>(null);

  const handleOutline = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!theme.trim()) {
      onNotify("请输入演示主题", true);
      return;
    }
    setBusyMode("outline");
    try {
      const proj = await api.createFromOutline({
        theme: theme.trim(),
        page_count: pageCount,
        requirements: requirements.trim(),
        options: {
          preset_style: presetStyle,
          use_google_search: useSearch,
        },
      });
      onNotify(`已生成 ${proj.pages.length} 页结构化大纲与排版建议！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "大纲生成失败", true);
    } finally {
      setBusyMode(null);
    }
  };

  const handleSplitText = async () => {
    if (!rawText.trim()) {
      onNotify("请先粘贴文本或 Markdown 内容", true);
      return;
    }
    setBusyMode("split");
    try {
      const proj = await api.createFromText({
        text: rawText,
        options: { preset_style: presetStyle },
      });
      onNotify(`已无损拆分为 ${proj.pages.length} 页 PPT 卡片！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "文本拆分失败", true);
    } finally {
      setBusyMode(null);
    }
  };

  const handleWordUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setBusyMode("word");
    try {
      const proj = await api.createFromWord(f, presetStyle);
      onNotify(`Word 文档已转为 Markdown 并无损拆分为 ${proj.pages.length} 页！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "Word 导入失败", true);
    } finally {
      setBusyMode(null);
    }
  };

  const handlePdfUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setBusyMode("pdf");
    try {
      const proj = await api.createFromPdfOrImages(
        files,
        files[0].name.replace(/\.[^.]+$/, ""),
        presetStyle
      );
      onNotify(`已导入 ${proj.pages.length} 页原稿，支持双通保图无损贴回美化！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "原稿导入失败", true);
    } finally {
      setBusyMode(null);
    }
  };

  const handleBlank = async () => {
    setBusyMode("blank");
    try {
      const proj = await api.createBlank("未命名演示文稿", { preset_style: presetStyle });
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "创建失败", true);
    } finally {
      setBusyMode(null);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-6 py-8">
      {/* Hero Header */}
      <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs sm:flex-row sm:items-center">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-[11px] font-bold text-indigo-700">
            <Sparkles className="h-3.5 w-3.5" />
            Gemini 4 Hydrogen + Nano Banana 3 全链路引擎
          </div>
          <h1 className="mt-2.5 text-2xl font-black tracking-tight text-slate-900">
            多模态 AI 整页生图 · 可编辑 PPTX 工作台
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            支持主题成套创作、Word/MD 无损拆分、PDF 原稿双通保图贴回、参考图按页型风格克隆与防幻觉擦字导出。
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2.5">
          <div>
            <label className="mb-1 block text-[10px] font-bold uppercase tracking-wider text-slate-400">
              默认视觉风格
            </label>
            <select
              value={presetStyle}
              onChange={(e) => setPresetStyle(e.target.value)}
              className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none focus:border-indigo-500"
            >
              {meta.preset_styles.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Top Grid: Theme Outline + PDF Beautify / Blank */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* 1. Theme Outline Card */}
        <form
          onSubmit={handleOutline}
          className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6 shadow-xs lg:col-span-7"
        >
          <div>
            <div className="mb-4 flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
                <Wand2 className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-extrabold text-slate-900">① 输入主题一键生成成套 PPT</h2>
                <p className="text-xs text-slate-500">
                  Gemini 自动联网构思叙事大纲、详实文案与每页排版/配图提示词
                </p>
              </div>
            </div>

            <div className="space-y-3.5">
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">演示主题</label>
                <input
                  type="text"
                  value={theme}
                  onChange={(e) => setTheme(e.target.value)}
                  placeholder="例如：2026年具身智能机器人商业化趋势与产业机会"
                  className="w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2.5 text-sm outline-none focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-500/15"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">
                  内容要求、受众或自定义大纲（可选）
                </label>
                <textarea
                  rows={3}
                  value={requirements}
                  onChange={(e) => setRequirements(e.target.value)}
                  placeholder="例如：面向投资委员会汇报，重点突出核心市场规模数据、商业落地场景与未来3年路线图"
                  className="w-full resize-none rounded-xl border border-slate-300 bg-slate-50/50 p-3 text-sm outline-none focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-500/15"
                />
              </div>
            </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
            <div className="flex items-center gap-3">
              <select
                value={pageCount}
                onChange={(e) => setPageCount(Number(e.target.value))}
                className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none"
              >
                {[4, 6, 8, 10, 12, 15, 20].map((n) => (
                  <option key={n} value={n}>
                    生成 {n} 页
                  </option>
                ))}
              </select>

              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-semibold text-slate-600">
                <input
                  type="checkbox"
                  checked={useSearch}
                  onChange={(e) => setUseSearch(e.target.checked)}
                  className="h-4 w-4 rounded accent-indigo-600"
                />
                <Globe className="h-3.5 w-3.5 text-indigo-600" />
                Google Search 联网增强
              </label>
            </div>

            <button
              type="submit"
              disabled={busyMode !== null}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-bold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-50"
            >
              {busyMode === "outline" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Sparkles className="h-4 w-4" />
              )}
              {busyMode === "outline" ? "Gemini 构思中…" : "生成 PPT 页面卡片"}
            </button>
          </div>
        </form>

        {/* 2. PDF Original Beautify + Blank Project */}
        <div className="flex flex-col gap-5 lg:col-span-5">
          <div className="flex flex-1 flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <div>
              <div className="mb-3 flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-500 text-white shadow-sm">
                  <ImagePlus className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-extrabold text-slate-900">③ PDF / 截图原稿保图美化</h2>
                  <p className="text-xs text-slate-500">
                    双通视觉定位：保留原稿真实照片/科研图并无损贴回，重构现代版式
                  </p>
                </div>
              </div>
              <input
                ref={pdfRef}
                type="file"
                accept=".pdf,image/*"
                multiple
                className="hidden"
                onChange={handlePdfUpload}
              />
              <button
                type="button"
                disabled={busyMode !== null}
                onClick={() => pdfRef.current?.click()}
                className="mt-2 flex w-full flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-amber-300/80 bg-amber-50/40 px-4 py-6 text-center transition hover:border-amber-400 hover:bg-amber-50"
              >
                {busyMode === "pdf" ? (
                  <Loader2 className="h-6 w-6 animate-spin text-amber-600" />
                ) : (
                  <FileUp className="h-6 w-6 text-amber-600" />
                )}
                <span className="text-xs font-bold text-slate-800">
                  {busyMode === "pdf" ? "正在渲染 PDF 页面…" : "选择 PDF 版 PPT 或单页/多页原稿截图"}
                </span>
                <span className="text-[11px] text-slate-500">支持 .pdf / .png / .jpg / .webp</span>
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-2xl border border-slate-200 bg-white px-6 py-4 shadow-xs">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                <PlusSquare className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">新建空白成套项目</h3>
                <p className="text-xs text-slate-500">自由编排页面，并可随时挂载参考风格克隆</p>
              </div>
            </div>
            <button
              type="button"
              disabled={busyMode !== null}
              onClick={handleBlank}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
            >
              立即新建
            </button>
          </div>
        </div>
      </div>

      {/* Bottom Full Card: Long Text / Markdown / Word Lossless Split */}
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-sm">
              <FileText className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-extrabold text-slate-900">② 长文本 / Markdown / Word (.docx) 无损拆分</h2>
              <p className="text-xs text-slate-500">
                6000 字自动切片，保留全部原文与表格数据，自动剥离配图/排版建议与目录结构
              </p>
            </div>
          </div>

          <div>
            <input ref={wordRef} type="file" accept=".docx" className="hidden" onChange={handleWordUpload} />
            <button
              type="button"
              disabled={busyMode !== null}
              onClick={() => wordRef.current?.click()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-bold text-emerald-700 hover:bg-emerald-100"
            >
              {busyMode === "word" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileSpreadsheet className="h-3.5 w-3.5" />
              )}
              {busyMode === "word" ? "解析 Word 中…" : "导入 Word (.docx)"}
            </button>
          </div>
        </div>

        <textarea
          rows={5}
          value={rawText}
          onChange={(e) => setRawText(e.target.value)}
          placeholder="在此粘贴完整报告、讲稿或 Markdown（支持标题、列表、表格；可标注“第1页”“Slide 2”或“配图建议：…”），AI 将原汁原味拆分为成套卡片…"
          className="w-full rounded-xl border border-slate-300 bg-slate-50/50 p-3.5 text-sm leading-relaxed outline-none focus:border-emerald-500 focus:bg-white focus:ring-2 focus:ring-emerald-500/15"
        />

        <div className="mt-3 flex items-center justify-between">
          <span className="text-xs text-slate-400">当前 {rawText.length.toLocaleString()} 字</span>
          <button
            type="button"
            disabled={busyMode !== null || !rawText.trim()}
            onClick={handleSplitText}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-5 py-2 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-45"
          >
            {busyMode === "split" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {busyMode === "split" ? "无损拆分中…" : "AI 智能拆分并导入"}
          </button>
        </div>
      </div>
    </div>
  );
};
