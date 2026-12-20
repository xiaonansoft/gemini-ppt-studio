import React, { useState } from "react";
import {
  Boxes,
  ChevronDown,
  Clock,
  FileDown,
  Layers,
  Package,
  Sparkles,
  X,
} from "lucide-react";
import type { ExportHistoryItem } from "../types";

export type ExportMode =
  | "native_layered_pptx"
  | "editable_pptx"
  | "native_restyle_pptx"
  | "poster_layer_pptx"
  | "reconstruct_pptx"
  | "template_pptx"
  | "image_pptx"
  | "pdf"
  | "delivery_pack";

interface Props {
  open: boolean;
  totalPages: number;
  exportableCount: number;
  generatedCount: number;
  reconstructReadyCount: number;
  hasTextPages: boolean;
  pendingCount: number;
  dirtyCount: number;
  totalQaIssues: number;
  hasBrandKit: boolean;
  useAiInpaint: boolean;
  exportHistory: ExportHistoryItem[];
  onToggleAiInpaint: (val: boolean) => void;
  onExport: (mode: ExportMode) => void;
  onClose: () => void;
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export const ExportModal: React.FC<Props> = ({
  open,
  totalPages,
  exportableCount,
  generatedCount,
  reconstructReadyCount,
  hasTextPages,
  pendingCount,
  dirtyCount,
  totalQaIssues,
  hasBrandKit,
  useAiInpaint,
  exportHistory,
  onToggleAiInpaint,
  onExport,
  onClose,
}) => {
  const [advancedOpen, setAdvancedOpen] = useState(false);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <h3 className="text-base font-extrabold text-slate-900">导出与交付</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              共 {totalPages} 页 · 自动写入演讲备注{hasBrandKit ? "与品牌 Logo" : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭导出弹窗"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="scrollbar-thin flex-1 space-y-5 overflow-y-auto p-6">
          {/* Pre-flight Check Strip */}
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-[11px]">
            <span className="font-bold text-slate-700">快速自检：</span>
            <span className={pendingCount === 0 ? "font-semibold text-emerald-700" : "font-semibold text-amber-700"}>
              {pendingCount === 0 ? "✓ 全部已出图" : `待出图 ${pendingCount} 页（模板直出不受影响）`}
            </span>
            <span className={dirtyCount === 0 ? "text-emerald-700" : "font-semibold text-amber-700"}>
              {dirtyCount === 0 ? "✓ 文案与画面同步" : `${dirtyCount} 页文案已改未重绘`}
            </span>
            <span className={totalQaIssues === 0 ? "text-emerald-700" : "font-semibold text-amber-700"}>
              {totalQaIssues === 0 ? "✓ 无 QA 告警" : `${totalQaIssues} 处 QA 提醒`}
            </span>
          </div>

          {/* Primary 3-Option Scene Cards (Progressive Disclosure) */}
          <div className="space-y-3">
            {/* Option 1: Recommended Editable PPTX */}
            <button
              type="button"
              disabled={!hasTextPages}
              onClick={() => onExport("template_pptx")}
              className="flex w-full items-start gap-3.5 rounded-2xl border-2 border-indigo-500 bg-indigo-50/60 p-4 text-left transition hover:bg-indigo-50 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
                <Layers className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2 text-sm font-extrabold text-slate-900">
                  可编辑版 PPTX（推荐）
                  <span className="rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-bold text-white">
                    秒出 · 零残影
                  </span>
                </div>
                <p className="mt-1 text-xs leading-relaxed text-slate-600">
                  采用 10 套商业与解决方案版式（含多层总体架构栈、真实系统截图样机与已生成的 2.5D 透明分层页）直出 100% 原生形状、表格与文本框，零残影、点击即改。
                </p>
              </div>
            </button>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {/* Option 2: High-Fidelity Fixed PPTX */}
              <button
                type="button"
                disabled={generatedCount === 0}
                onClick={() => onExport("image_pptx")}
                className="flex flex-col items-start gap-2 rounded-2xl border border-slate-200 bg-white p-4 text-left transition hover:border-slate-300 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
                  <FileDown className="h-4 w-4 text-slate-700" />
                  高保真定稿 PPTX
                </div>
                <p className="text-xs leading-relaxed text-slate-500">
                  高清整图封装，大屏路演 100% 不跑版（需已生成画面）。
                </p>
              </button>

              {/* Option 3: Review PDF / Full Delivery Pack */}
              <button
                type="button"
                disabled={generatedCount === 0 && exportableCount === 0}
                onClick={() => onExport(exportableCount > 0 ? "delivery_pack" : "pdf")}
                className="flex flex-col items-start gap-2 rounded-2xl border border-slate-200 bg-white p-4 text-left transition hover:border-slate-300 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
                  <Package className="h-4 w-4 text-emerald-600" />
                  审阅 PDF / 交付套件
                </div>
                <p className="text-xs leading-relaxed text-slate-500">
                  一键打包可编辑 PPTX、审阅高清 PDF 与演讲提词卡。
                </p>
              </button>
            </div>
          </div>

          {/* Collapsible Advanced Export Pipelines */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/70">
            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              className="flex w-full items-center justify-between px-4 py-3 text-xs font-bold text-slate-700 hover:text-slate-900"
            >
              <span>高级导出选项（AI 分层 / 抠字 / 逆向拆解）</span>
              <ChevronDown
                className={`h-4 w-4 text-slate-400 transition-transform ${advancedOpen ? "rotate-180" : ""}`}
              />
            </button>

            {advancedOpen && (
              <div className="space-y-2 border-t border-slate-200 p-3">
                <button
                  type="button"
                  disabled={!hasTextPages}
                  onClick={() => onExport("native_restyle_pptx")}
                  className="flex w-full items-start gap-2.5 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-indigo-300 disabled:opacity-45"
                >
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
                  <div>
                    <div className="text-xs font-bold text-slate-900">AI 自由重排版 PPTX（SVG 原生形状）</div>
                    <div className="mt-0.5 text-[11px] text-slate-500">由大模型按文案逐页设计原生形状与卡片。</div>
                  </div>
                </button>

                <button
                  type="button"
                  disabled={generatedCount === 0}
                  onClick={() => onExport("poster_layer_pptx")}
                  className="flex w-full items-start gap-2.5 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-indigo-300 disabled:opacity-45"
                >
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                  <div>
                    <div className="text-xs font-bold text-slate-900">海报分层版 PPTX（原图挖字 + 原生文字）</div>
                    <div className="mt-0.5 text-[11px] text-slate-500">保留 2K 视觉背景，仅对文字区域透明挖空并叠文本框。</div>
                  </div>
                </button>

                <button
                  type="button"
                  disabled={exportableCount === 0}
                  onClick={() => onExport("native_layered_pptx")}
                  className="flex w-full items-start gap-2.5 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-indigo-300 disabled:opacity-45"
                >
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                  <div>
                    <div className="text-xs font-bold text-slate-900">混合分层 PPTX（矢量表 + 无痕擦字）</div>
                    <div className="mt-0.5 text-[11px] text-slate-500">结构页输出矢量，海报页自动擦字重建文本框。</div>
                  </div>
                </button>

                <button
                  type="button"
                  disabled={reconstructReadyCount === 0}
                  onClick={() => onExport("reconstruct_pptx")}
                  className="flex w-full items-start gap-2.5 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-indigo-300 disabled:opacity-45"
                >
                  <Boxes className="mt-0.5 h-4 w-4 shrink-0 text-sky-700" />
                  <div>
                    <div className="text-xs font-bold text-slate-900">深度逆向拆解 PPTX</div>
                    <div className="mt-0.5 text-[11px] text-slate-500">将整页效果图逆向拆解为独立原生卡片、表格与文本框。</div>
                  </div>
                </button>

                <button
                  type="button"
                  disabled={generatedCount === 0}
                  onClick={() => onExport("pdf")}
                  className="flex w-full items-center gap-2.5 rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-left text-xs font-bold text-slate-800 transition hover:border-indigo-300 disabled:opacity-45"
                >
                  <FileDown className="h-4 w-4 text-slate-600" />
                  仅导出审阅高清 PDF
                </button>

                <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-[11px] text-slate-600">
                  <input
                    type="checkbox"
                    checked={useAiInpaint}
                    onChange={(e) => onToggleAiInpaint(e.target.checked)}
                    className="accent-indigo-600"
                  />
                  <span>擦字时启用 AI 重绘复杂照片纹理（较慢，常规纯色/卡片无需勾选）</span>
                </label>
              </div>
            )}
          </div>

          {/* Export History */}
          {exportHistory.length > 0 && (
            <div className="rounded-xl border border-slate-200 p-3.5">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-bold text-slate-700">
                <Clock className="h-3.5 w-3.5 text-slate-400" />
                历史导出文件（可直接下载）
              </div>
              <div className="scrollbar-thin max-h-32 space-y-1.5 overflow-y-auto">
                {exportHistory.slice(0, 6).map((item) => (
                  <a
                    key={item.filename}
                    href={item.download_url}
                    download={item.filename}
                    className="flex items-center justify-between rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-1.5 text-xs hover:border-indigo-200 hover:bg-indigo-50/40"
                  >
                    <span className="truncate font-semibold text-slate-800">{item.filename}</span>
                    <span className="ml-2 shrink-0 text-[10px] text-slate-500">
                      {formatBytes(item.size_bytes)} · 下载
                    </span>
                  </a>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
