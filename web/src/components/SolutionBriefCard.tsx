import React from "react";
import { CheckCircle2, FileText, Image as ImageIcon, Sparkles, X } from "lucide-react";
import type { SolutionBriefPayload } from "../types";

interface Props {
  brief: SolutionBriefPayload;
  answers: Record<string, string>;
  onChangeAnswer: (id: string, val: string) => void;
  onClose: () => void;
}

export const SolutionBriefCard: React.FC<Props> = ({
  brief,
  answers,
  onChangeAnswer,
  onClose,
}) => {
  return (
    <div className="space-y-3.5 rounded-2xl border border-indigo-200 bg-indigo-50/45 p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 text-xs font-extrabold text-indigo-950">
            <Sparkles className="h-3.5 w-3.5 text-indigo-600" />
            <span>10 秒方案要素对齐卡（锁定立场与硬口径，避免全套推倒重来）</span>
          </div>
          {(brief.doc_summaries.length > 0 || brief.image_count > 0) && (
            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-indigo-800/85">
              {brief.doc_summaries.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-md bg-white px-2 py-0.5 font-semibold ring-1 ring-indigo-100">
                  <FileText className="h-3 w-3 text-indigo-600" />
                  已解析 {brief.doc_summaries.length} 份参考文档（{brief.total_doc_chars.toLocaleString()} 字）
                </span>
              )}
              {brief.image_count > 0 && (
                <span className="inline-flex items-center gap-1 rounded-md bg-white px-2 py-0.5 font-semibold ring-1 ring-indigo-100">
                  <ImageIcon className="h-3 w-3 text-emerald-600" />
                  已准备 {brief.image_count} 张真实配图（将自动挂载到样机/展示页）
                </span>
              )}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          title="收起对齐卡"
          className="rounded-lg p-1 text-slate-400 hover:bg-white hover:text-slate-700"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="space-y-3">
        {brief.questions.map((q) => {
          const val = answers[q.id] ?? q.default_value;
          return (
            <div key={q.id} className="space-y-1.5">
              <label className="block text-[11px] font-extrabold text-slate-800">
                {q.label}
              </label>
              {q.options && q.options.length > 0 ? (
                <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                  {q.options.map((opt) => {
                    const selected = val === opt;
                    return (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => onChangeAnswer(q.id, opt)}
                        className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-left text-[11px] font-semibold transition ${
                          selected
                            ? "border-indigo-500 bg-white text-indigo-900 shadow-2xs ring-1 ring-indigo-500/20"
                            : "border-slate-200/90 bg-white/70 text-slate-600 hover:border-indigo-300 hover:bg-white"
                        }`}
                      >
                        <CheckCircle2
                          className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                            selected ? "text-indigo-600" : "text-slate-300"
                          }`}
                        />
                        <span className="leading-snug">{opt}</span>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <input
                  type="text"
                  value={val}
                  onChange={(e) => onChangeAnswer(q.id, e.target.value)}
                  placeholder={q.placeholder}
                  className="w-full rounded-xl border border-indigo-200 bg-white px-3 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/15"
                />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
