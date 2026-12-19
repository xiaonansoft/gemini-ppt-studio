import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCopy,
  FileCode2,
  FileSpreadsheet,
  FileText,
  FileUp,
  Globe,
  ImagePlus,
  Loader2,
  Mic,
  PlusSquare,
  Sparkles,
  Wand2,
} from "lucide-react";
import { api } from "../api";
import { apiV2 } from "../api_v2";
import type { MetaPayload, Project } from "../types";
import type { MarkdownPreviewResult, ResolvedRenderMode } from "../types_v2";

interface Props {
  meta: MetaPayload;
  onProjectCreated: (project: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

type CreateTab = "topic" | "doc" | "pdf";

const SCENARIO_PRESETS = [
  {
    id: "exec",
    label: "高管汇报",
    style: "政企汇报",
    pages: 10,
    hint: "面向高管与决策层汇报，结论先行、金字塔结构，重点突出关键成效数据、痛点突破与下一步推进请求。",
  },
  {
    id: "proposal",
    label: "方案提案",
    style: "简洁商务",
    pages: 12,
    hint: "面向客户或评审专家的解决方案提案，包含背景痛点、总体架构、核心创新、实施路线与投资回报。",
  },
  {
    id: "pitch",
    label: "发布会 / 路演",
    style: "会场路演",
    pages: 8,
    hint: "大屏演讲型视觉风格，每页聚焦 1 个核心数字或金句，少字强视觉冲击，突出市场机会与商业模式。",
  },
  {
    id: "review",
    label: "项目复盘",
    style: "信息图表",
    pages: 8,
    hint: "阶段性复盘总结，用量化对比表格展示目标 vs 达成、关键里程碑、经验沉淀与下阶段计划。",
  },
  {
    id: "course",
    label: "培训授课",
    style: "教学课件",
    pages: 10,
    hint: "面向学习者的结构化课件，概念清晰、步骤拆解清楚，配合生动案例与随堂小结。",
  },
];

const DELIVERY_MODES = [
  {
    id: "speech",
    label: "演讲型（少字强视觉）",
    prompt: "演讲型版式：单页正文精炼控制在 80 字以内，留白充足，突出核心数字与视觉焦点，细节放入演讲备注。",
  },
  {
    id: "reading",
    label: "阅读型（高密度材料）",
    prompt: "阅读型版式：适合打印或微信传阅，结构化卡片与对比表格完整承载论据与指标，信息自解释。",
  },
];

const SCRIPT_PROMPT_TEMPLATE = `请把以下资料改写为 Gemini PPT Studio 确定性剧本 Markdown：
---
title: 演示标题
preset_style: 简洁商务
main_color: "#1E3A8A"
accent_color: "#0EA5E9"
---

## 【P1｜封面页】 主标题
**副标题**：一句话核心价值
> 讲稿备注：开场白（80~120字），点明汇报目的与核心结论。

## 【P2｜对比页】 核心数据与阶段目标
| 阶段 | 核心目标 | 里程碑交付 |
| --- | --- | --- |
| 第一阶段 | 建骨架 | 架构白皮书 |
排版建议：清爽三列对比表，表头深蓝
> 讲稿备注：逐项解读三阶段推进节奏。
`;

const MODE_BADGE: Record<ResolvedRenderMode, { label: string; cls: string }> = {
  vector_svg: { label: "原生矢量/表格", cls: "bg-indigo-100 text-indigo-800" },
  hybrid_layered: { label: "分层可编辑", cls: "bg-emerald-100 text-emerald-800" },
  raster_editable: { label: "海报+抠字", cls: "bg-amber-100 text-amber-800" },
};

function looksLikeStructuredScript(text: string): boolean {
  const s = text.trim();
  if (!s) return false;
  return /^---\s*\n/.test(s) || /^#{1,3}\s*[【\[]?\s*(?:P|Page\s*|Slide\s*|第\s*)\d+/im.test(s);
}

export const CreationHub: React.FC<Props> = ({ meta, onProjectCreated, onNotify }) => {
  const [tab, setTab] = useState<CreateTab>("topic");

  // Topic tab state
  const [theme, setTheme] = useState("");
  const [requirements, setRequirements] = useState("");
  const [pageCount, setPageCount] = useState(10);
  const [presetStyle, setPresetStyle] = useState("简洁商务");
  const [useSearch, setUseSearch] = useState(true);
  const [activeScenario, setActiveScenario] = useState<string>("proposal");
  const [deliveryMode, setDeliveryMode] = useState<"speech" | "reading">("speech");

  // Doc / Script tab state (unified)
  const [rawText, setRawText] = useState("");
  const [mdPreview, setMdPreview] = useState<MarkdownPreviewResult | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);

  const [busyMode, setBusyMode] = useState<string | null>(null);
  const [busyHint, setBusyHint] = useState("");

  const wordRef = useRef<HTMLInputElement>(null);
  const pdfRef = useRef<HTMLInputElement>(null);

  const isScriptMode = looksLikeStructuredScript(rawText);

  useEffect(() => {
    if (tab !== "doc" || !rawText.trim() || !isScriptMode) {
      setMdPreview(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setLoadingPreview(true);
      apiV2
        .previewMarkdown(rawText)
        .then((res) => {
          if (!cancelled) setMdPreview(res);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setLoadingPreview(false);
        });
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [rawText, tab, isScriptMode]);

  const applyScenario = (sc: (typeof SCENARIO_PRESETS)[number]) => {
    setActiveScenario(sc.id);
    setPresetStyle(sc.style);
    setPageCount(sc.pages);
    if (!requirements.trim() || SCENARIO_PRESETS.some((x) => x.hint === requirements.trim())) {
      setRequirements(sc.hint);
    }
  };

  const handleOutline = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!theme.trim()) {
      onNotify("请输入演示主题", true);
      return;
    }
    const modeSpec = DELIVERY_MODES.find((d) => d.id === deliveryMode)?.prompt || "";
    const mergedReq = [requirements.trim(), modeSpec].filter(Boolean).join("\n");
    setBusyMode("outline");
    setBusyHint("Gemini 正在构思金字塔大纲、结论型标题与智能分层方案…");
    try {
      const proj = await api.createFromOutline({
        theme: theme.trim(),
        page_count: pageCount,
        requirements: mergedReq,
        options: {
          preset_style: presetStyle,
          use_google_search: useSearch,
        },
      });
      onNotify(`已生成 ${proj.pages.length} 页结构化大纲（已自动启用最优智能分层路由）！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "大纲生成失败", true);
    } finally {
      setBusyMode(null);
      setBusyHint("");
    }
  };

  const handleSplitText = async () => {
    if (!rawText.trim()) {
      onNotify("请先粘贴报告、讲稿或 Markdown 剧本", true);
      return;
    }
    setBusyMode("split");
    setBusyHint(isScriptMode ? "正在 1-to-1 编译结构化剧本并提取讲稿备注…" : "正在无损切片拆分长文档为成套页面…");
    try {
      const targetStyle = mdPreview?.meta?.preset_style || presetStyle;
      const proj = await api.createFromText({
        text: rawText,
        options: { preset_style: targetStyle },
      });
      onNotify(
        isScriptMode
          ? `已确定性编译 ${proj.pages.length} 页剧本（含讲稿备注与智能分层）！`
          : `已无损拆分为 ${proj.pages.length} 页 PPT 卡片！`
      );
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "导入失败", true);
    } finally {
      setBusyMode(null);
      setBusyHint("");
    }
  };

  const handleWordUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setBusyMode("word");
    setBusyHint(`正在解析「${f.name}」并无损拆分为 PPT 卡片…`);
    try {
      const proj = await api.createFromWord(f, presetStyle);
      onNotify(`Word 文档已转为 ${proj.pages.length} 页 PPT 卡片！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "Word 导入失败", true);
    } finally {
      setBusyMode(null);
      setBusyHint("");
    }
  };

  const handlePdfUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setBusyMode("pdf");
    setBusyHint("正在渲染原稿页面并准备双通保图美化…");
    try {
      const proj = await api.createFromPdfOrImages(
        files,
        files[0].name.replace(/\.[^.]+$/, ""),
        presetStyle
      );
      onNotify(`已导入 ${proj.pages.length} 页原稿，进入工作台即可一键美化！`);
      onProjectCreated(proj);
    } catch (err: any) {
      onNotify(err.message || "原稿导入失败", true);
    } finally {
      setBusyMode(null);
      setBusyHint("");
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

  const copyPromptTemplate = async () => {
    try {
      await navigator.clipboard.writeText(SCRIPT_PROMPT_TEMPLATE);
      onNotify("已复制剧本规范 Prompt，粘贴给任意大模型即可产出零漂移剧本！");
    } catch {
      onNotify("复制失败，请手动复制", true);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-6 py-8">
      {/* Compact Hero Header */}
      <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs sm:flex-row sm:items-center">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-[11px] font-bold text-indigo-700">
            <Sparkles className="h-3.5 w-3.5" />
            智能分层 · 默认可编辑 PPT 工作台
          </div>
          <h1 className="mt-2 text-2xl font-black tracking-tight text-slate-900">
            今天想做一份什么 PPT？
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            输入主题、导入文档或上传旧 PPT，系统自动完成结构拆解、智能分层出图与原生可编辑 PPTX 交付。
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <select
            value={presetStyle}
            onChange={(e) => setPresetStyle(e.target.value)}
            title="默认视觉风格"
            className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none focus:border-indigo-500"
          >
            {meta.preset_styles.map((s) => (
              <option key={s.name} value={s.name}>
                风格：{s.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={busyMode !== null}
            onClick={handleBlank}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            <PlusSquare className="h-3.5 w-3.5" />
            空白新建
          </button>
        </div>
      </div>

      {/* Unified 3-Tab Creation Card */}
      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
        {/* Tabs */}
        <div className="grid grid-cols-3 border-b border-slate-200 bg-slate-50/70 p-1.5">
          <button
            type="button"
            onClick={() => setTab("topic")}
            className={`flex items-center justify-center gap-2 rounded-xl py-2.5 text-xs font-extrabold transition ${
              tab === "topic"
                ? "bg-white text-indigo-700 shadow-xs ring-1 ring-slate-200/80"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Wand2 className="h-4 w-4" />
            一句话生成
          </button>
          <button
            type="button"
            onClick={() => setTab("doc")}
            className={`flex items-center justify-center gap-2 rounded-xl py-2.5 text-xs font-extrabold transition ${
              tab === "doc"
                ? "bg-white text-emerald-700 shadow-xs ring-1 ring-slate-200/80"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <FileText className="h-4 w-4" />
            文档 / Word / 剧本转 PPT
          </button>
          <button
            type="button"
            onClick={() => setTab("pdf")}
            className={`flex items-center justify-center gap-2 rounded-xl py-2.5 text-xs font-extrabold transition ${
              tab === "pdf"
                ? "bg-white text-amber-700 shadow-xs ring-1 ring-slate-200/80"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <ImagePlus className="h-4 w-4" />
            旧 PPT / PDF 保图美化
          </button>
        </div>

        {/* Busy Inline Banner */}
        {busyMode && busyHint && (
          <div className="flex items-center gap-2.5 border-b border-indigo-100 bg-indigo-50/80 px-6 py-3 text-xs font-bold text-indigo-800">
            <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
            <span>{busyHint}</span>
          </div>
        )}

        {/* Tab 1: Topic */}
        {tab === "topic" && (
          <form onSubmit={handleOutline} className="space-y-5 p-6">
            {/* Quick Scenario Chips */}
            <div>
              <div className="mb-2 text-[11px] font-bold text-slate-500">选择汇报场景（自动匹配结构与页数）</div>
              <div className="flex flex-wrap gap-2">
                {SCENARIO_PRESETS.map((sc) => (
                  <button
                    key={sc.id}
                    type="button"
                    onClick={() => applyScenario(sc)}
                    className={`rounded-full border px-3.5 py-1.5 text-xs font-bold transition ${
                      activeScenario === sc.id
                        ? "border-indigo-500 bg-indigo-50 text-indigo-700"
                        : "border-slate-200 bg-white text-slate-600 hover:border-indigo-300"
                    }`}
                  >
                    {sc.label}
                  </button>
                ))}
                <div className="ml-auto flex items-center gap-1 rounded-full bg-slate-100 p-0.5">
                  {DELIVERY_MODES.map((dm) => (
                    <button
                      key={dm.id}
                      type="button"
                      onClick={() => setDeliveryMode(dm.id as "speech" | "reading")}
                      className={`rounded-full px-3 py-1 text-[11px] font-bold transition ${
                        deliveryMode === dm.id
                          ? "bg-white text-slate-900 shadow-2xs"
                          : "text-slate-500 hover:text-slate-800"
                      }`}
                    >
                      {dm.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-bold text-slate-700">演示主题</label>
              <input
                type="text"
                value={theme}
                onChange={(e) => setTheme(e.target.value)}
                placeholder="例如：2026年具身智能机器人商业化趋势与产业机会"
                className="w-full rounded-xl border border-slate-300 bg-slate-50/50 px-4 py-3 text-sm font-medium outline-none focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-500/15"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-bold text-slate-700">
                汇报受众、关键论点或自定义大纲（可选）
              </label>
              <textarea
                rows={3}
                value={requirements}
                onChange={(e) => setRequirements(e.target.value)}
                placeholder="例如：面向公司高管与总工程师汇报，突出核心业务成效、关键里程碑与下一步推进计划"
                className="w-full resize-none rounded-xl border border-slate-300 bg-slate-50/50 p-3.5 text-sm outline-none focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-500/15"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
              <div className="flex flex-wrap items-center gap-3">
                <select
                  value={pageCount}
                  onChange={(e) => setPageCount(Number(e.target.value))}
                  className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800 outline-none"
                >
                  {[4, 6, 8, 10, 12, 15, 20].map((n) => (
                    <option key={n} value={n}>
                      目标 {n} 页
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
                  联网补充最新数据
                </label>
              </div>

              <button
                type="submit"
                disabled={busyMode !== null}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-6 py-2.5 text-sm font-bold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-50"
              >
                {busyMode === "outline" ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {busyMode === "outline" ? "构思大纲中…" : "生成可视大纲"}
              </button>
            </div>
          </form>
        )}

        {/* Tab 2: Unified Document / Word / Markdown Script */}
        {tab === "doc" && (
          <div className="space-y-4 p-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-xs text-slate-500">
                粘贴任意报告、长文或标准 Markdown 剧本——系统自动识别格式，
                <span className="font-bold text-emerald-700">普通长文走无损拆分</span>，
                <span className="font-bold text-indigo-700">结构化剧本自动展开实时校验面板</span>。
              </div>
              <div className="flex items-center gap-2">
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
                  导入 Word (.docx)
                </button>
                <button
                  type="button"
                  onClick={copyPromptTemplate}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-bold text-indigo-700 hover:bg-indigo-100"
                >
                  <ClipboardCopy className="h-3.5 w-3.5" />
                  复制剧本规范 Prompt
                </button>
              </div>
            </div>

            <div className={`grid grid-cols-1 gap-4 ${isScriptMode ? "lg:grid-cols-2" : ""}`}>
              <div className="flex flex-col">
                <textarea
                  rows={isScriptMode ? 14 : 9}
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                  placeholder="在此粘贴完整报告、讲稿或结构化 Markdown 剧本（支持标题、列表、表格、> 讲稿备注：…）"
                  className="scrollbar-thin w-full rounded-xl border border-slate-300 bg-slate-50/50 p-3.5 font-mono text-xs leading-relaxed text-slate-800 outline-none focus:border-emerald-500 focus:bg-white focus:ring-2 focus:ring-emerald-500/15"
                />
                <div className="mt-3 flex items-center justify-between">
                  <div className="flex items-center gap-2 text-xs text-slate-400">
                    <span>{rawText.length.toLocaleString()} 字</span>
                    {isScriptMode && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-700">
                        <FileCode2 className="h-3 w-3" />
                        已识别为结构化剧本（1-to-1 零漂移）
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={busyMode !== null || !rawText.trim()}
                    onClick={handleSplitText}
                    className={`inline-flex items-center gap-1.5 rounded-xl px-5 py-2.5 text-xs font-bold text-white shadow-sm disabled:opacity-45 ${
                      isScriptMode ? "bg-indigo-600 hover:bg-indigo-700" : "bg-emerald-600 hover:bg-emerald-700"
                    }`}
                  >
                    {busyMode === "split" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    {isScriptMode ? "确定性编译并进入工作台" : "无损拆分并进入工作台"}
                  </button>
                </div>
              </div>

              {/* Live Script Compiler Preview (auto-shown only when script syntax detected) */}
              {isScriptMode && (
                <div className="flex max-h-[380px] flex-col rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="mb-2.5 flex items-center justify-between">
                    <span className="text-xs font-bold text-slate-700">实时剧本编译校验</span>
                    {loadingPreview && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500" />}
                  </div>

                  {!mdPreview ? (
                    <div className="flex flex-1 items-center justify-center text-xs text-slate-400">
                      正在解析剧本结构…
                    </div>
                  ) : (
                    <div className="flex flex-1 flex-col gap-2.5 overflow-hidden">
                      <div className="grid grid-cols-3 gap-2">
                        <div className="rounded-lg border border-slate-200 bg-white p-2">
                          <div className="text-[10px] text-slate-400">页数</div>
                          <div className="text-base font-extrabold text-slate-800">{mdPreview.slide_count} 页</div>
                        </div>
                        <div className="rounded-lg border border-slate-200 bg-white p-2">
                          <div className="text-[10px] text-slate-400">讲稿覆盖</div>
                          <div className="flex items-center gap-1 text-base font-extrabold text-emerald-700">
                            <Mic className="h-3.5 w-3.5" />
                            {mdPreview.notes_coverage.with_notes}/{mdPreview.notes_coverage.total}
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-200 bg-white p-2">
                          <div className="text-[10px] text-slate-400">解析模式</div>
                          <div className="mt-0.5 flex items-center gap-1 text-[11px] font-bold text-indigo-700">
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            {mdPreview.is_structured ? "确定性编译" : "智能切片"}
                          </div>
                        </div>
                      </div>

                      {mdPreview.warnings.length > 0 && (
                        <div className="rounded-lg border border-amber-200 bg-amber-50 p-2 text-[11px] text-amber-800">
                          {mdPreview.warnings.map((w, i) => (
                            <div key={i} className="flex items-start gap-1">
                              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                              <span>{w}</span>
                            </div>
                          ))}
                        </div>
                      )}

                      <div className="scrollbar-thin flex-1 space-y-1.5 overflow-y-auto pr-1">
                        {mdPreview.slides.map((s) => {
                          const badge = MODE_BADGE[s.resolved_render_mode];
                          return (
                            <div key={s.page_num} className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                              <div className="flex items-center justify-between gap-2">
                                <span className="truncate text-xs font-bold text-slate-800">
                                  P{s.page_num} · {s.title}
                                </span>
                                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${badge.cls}`}>
                                  {badge.label}
                                </span>
                              </div>
                              <div className="mt-0.5 text-[10px] text-slate-400">{s.render_mode_reason}</div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Tab 3: PDF / Original Screenshot Beautify */}
        {tab === "pdf" && (
          <div className="space-y-4 p-6">
            <div className="rounded-xl border border-amber-200/80 bg-amber-50/50 p-3.5 text-xs text-amber-900">
              <span className="font-bold">双通保图美化引擎：</span>
              自动分离旧版 PPT 中的文案与真实照片/科研图表/产品图，重构现代商业版式后再将原始高清素材无损贴回；进入工作台后还可逐张勾选保留或剔除素材。
            </div>

            <input
              ref={pdfRef}
              type="file"
              accept=".pdf,image/png,image/jpeg,image/webp,image/gif"
              multiple
              className="hidden"
              onChange={handlePdfUpload}
            />
            <button
              type="button"
              disabled={busyMode !== null}
              onClick={() => pdfRef.current?.click()}
              className="flex w-full flex-col items-center justify-center gap-2.5 rounded-2xl border-2 border-dashed border-amber-300 bg-amber-50/30 px-6 py-12 text-center transition hover:border-amber-400 hover:bg-amber-50/70"
            >
              {busyMode === "pdf" ? (
                <Loader2 className="h-8 w-8 animate-spin text-amber-600" />
              ) : (
                <FileUp className="h-8 w-8 text-amber-600" />
              )}
              <span className="text-sm font-extrabold text-slate-800">
                {busyMode === "pdf" ? "正在渲染原稿页面…" : "点击上传 PDF 版 PPT 或单页/多页截图"}
              </span>
              <span className="text-xs text-slate-500">支持 .pdf / .png / .jpg / .webp，可多选批量导入</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
