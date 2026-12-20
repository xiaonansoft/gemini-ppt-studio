import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Loader2,
  Replace,
  ShieldCheck,
  X,
} from "lucide-react";
import { api } from "../api";
import type { DeckConsistencyReport, Project } from "../types";

interface Props {
  open: boolean;
  projectId: string;
  initialReport: DeckConsistencyReport | null;
  onProjectUpdated: (proj: Project, freshAudit: DeckConsistencyReport) => void;
  onNotify: (msg: string, isError?: boolean) => void;
  onClose: () => void;
}

export const ConsistencyCopilotModal: React.FC<Props> = ({
  open,
  projectId,
  initialReport,
  onProjectUpdated,
  onNotify,
  onClose,
}) => {
  const [report, setReport] = useState<DeckConsistencyReport | null>(initialReport);
  const [loading, setLoading] = useState(false);
  const [findText, setFindText] = useState("");
  const [replaceText, setReplaceText] = useState("");
  const [includeNotes, setIncludeNotes] = useState(true);
  const [replacing, setReplacing] = useState(false);
  const [lastResult, setLastResult] = useState<{
    total: number;
    pages: { page_num: number; title: string; count: number; fields: string[] }[];
  } | null>(null);

  useEffect(() => {
    if (!open) return;
    setLastResult(null);
    setLoading(true);
    api
      .getConsistencyAudit(projectId)
      .then((res) => setReport(res))
      .catch((e: any) => onNotify(e.message || "一致性扫描失败", true))
      .finally(() => setLoading(false));
  }, [open, projectId]);

  if (!open) return null;

  const executeBatchReplace = async (needle: string, target: string) => {
    if (!needle.trim()) {
      onNotify("请先输入需要查找的原词或数字", true);
      return;
    }
    setReplacing(true);
    try {
      const res = await api.batchReplaceProject(projectId, {
        find_text: needle.trim(),
        replace_text: target,
        include_notes: includeNotes,
      });
      setReport(res.audit);
      onProjectUpdated(res.project, res.audit);
      setLastResult({
        total: res.total_replacements,
        pages: res.affected_pages,
      });
      if (res.total_replacements > 0) {
        onNotify(
          `全篇联动替换完成：共更新 ${res.affected_pages.length} 页、${res.total_replacements} 处！`
        );
      } else {
        onNotify(`未在当前项目中找到「${needle.trim()}」`);
      }
    } catch (e: any) {
      onNotify(e.message || "批量替换失败", true);
    } finally {
      setReplacing(false);
    }
  };

  const unifyVariantsTo = async (allValues: string[], canonical: string) => {
    const others = allValues.filter((v) => v !== canonical);
    if (!others.length) return;
    setReplacing(true);
    let totalHits = 0;
    let latestAudit = report;
    let latestProj: Project | null = null;
    try {
      for (const oldVal of others) {
        const res = await api.batchReplaceProject(projectId, {
          find_text: oldVal,
          replace_text: canonical,
          include_notes: true,
        });
        totalHits += res.total_replacements;
        latestAudit = res.audit;
        latestProj = res.project;
      }
      if (latestProj && latestAudit) {
        setReport(latestAudit);
        onProjectUpdated(latestProj, latestAudit);
      }
      onNotify(`已全篇统一口径为「${canonical}」（共修正 ${totalHits} 处）！`);
    } catch (e: any) {
      onNotify(e.message || "统一口径失败", true);
    } finally {
      setReplacing(false);
    }
  };

  const metricConflicts = report?.consistency.metric_conflicts || [];
  const termVariants = report?.consistency.term_variants || [];
  const trackedNumbers = report?.consistency.tracked_numbers || [];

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
        <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50/80 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-base font-extrabold text-slate-900">
                全篇数据与术语口径管家
              </h3>
              <p className="text-xs text-slate-500">
                0 Token 扫描跨页金额/指标冲突、同义术语混用，并支持标题 + 正文 + 原生模板 + 演讲备注一键联动改稿
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭口径管家"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200/60 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="scrollbar-thin flex-1 space-y-5 overflow-y-auto p-6">
          {/* 1. Automated Conflict & Terminology Drift Audit */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between text-xs font-extrabold text-slate-800">
              <span>1. 自动一致性排查结果</span>
              {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />}
            </div>

            {!loading && metricConflicts.length === 0 && termVariants.length === 0 ? (
              <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50/60 px-3.5 py-2.5 text-xs font-semibold text-emerald-800">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                <span>未发现跨页核心指标冲突或常见同义术语混用，全篇口径一致。</span>
              </div>
            ) : (
              <div className="space-y-2.5">
                {metricConflicts.map((mc, idx) => (
                  <div
                    key={idx}
                    className="space-y-2 rounded-xl border border-amber-200 bg-amber-50/60 p-3.5 text-xs"
                  >
                    <div className="flex items-start gap-2 font-bold text-amber-950">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                      <span>{mc.message}</span>
                    </div>
                    <div className="space-y-1 pl-6 text-[11px] text-amber-900/80">
                      {mc.variants.flatMap((v) => v.snippets).slice(0, 4).map((sn, si) => (
                        <div key={si} className="truncate">
                          · {sn}
                        </div>
                      ))}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 pl-6 pt-1">
                      <span className="text-[11px] font-semibold text-slate-500">一键统一为：</span>
                      {mc.variants.map((v) => (
                        <button
                          key={v.normalized}
                          type="button"
                          disabled={replacing}
                          onClick={() =>
                            unifyVariantsTo(
                              mc.variants.map((x) => x.value),
                              v.value
                            )
                          }
                          className="rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-bold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                        >
                          统一为「{v.value}」
                        </button>
                      ))}
                    </div>
                  </div>
                ))}

                {termVariants.map((tv, idx) => (
                  <div
                    key={idx}
                    className="space-y-2 rounded-xl border border-indigo-200 bg-indigo-50/50 p-3.5 text-xs"
                  >
                    <div className="font-bold text-indigo-950">{tv.message}</div>
                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                      <span className="text-[11px] font-semibold text-slate-500">一键统一称谓：</span>
                      {tv.variants.map((v) => (
                        <button
                          key={v.term}
                          type="button"
                          disabled={replacing}
                          onClick={() =>
                            unifyVariantsTo(
                              tv.variants.map((x) => x.term),
                              v.term
                            )
                          }
                          className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-[11px] font-bold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                        >
                          全篇统一用「{v.term}」
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 2. Key Numbers Quick Anchor Index */}
          {trackedNumbers.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-extrabold text-slate-800">
                2. 全篇关键数字锚点（点击任意数字即可带入下方联动替换）
              </div>
              <div className="flex flex-wrap gap-1.5">
                {trackedNumbers.map((num) => (
                  <button
                    key={num.value}
                    type="button"
                    onClick={() => {
                      setFindText(num.value);
                      setReplaceText(num.value);
                    }}
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-bold transition ${
                      findText === num.value
                        ? "border-indigo-500 bg-indigo-50 text-indigo-700"
                        : "border-slate-200 bg-slate-50 text-slate-700 hover:border-indigo-300 hover:bg-white"
                    }`}
                  >
                    <span>{num.value}</span>
                    <span className="text-[10px] font-normal text-slate-400">
                      P{num.pages.join(",")}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* 3. Global Linked Find & Replace Form */}
          <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <div className="text-xs font-extrabold text-slate-800">
              3. 全篇联动查找与替换（防重叠污染保护）
            </div>
            <div className="grid grid-cols-1 items-center gap-2.5 sm:grid-cols-[1fr_auto_1fr]">
              <input
                type="text"
                value={findText}
                onChange={(e) => setFindText(e.target.value)}
                placeholder="查找原词或旧数字（如 680 万元 / 机器狗）"
                className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
              />
              <ArrowRight className="mx-auto hidden h-4 w-4 text-slate-400 sm:block" />
              <input
                type="text"
                value={replaceText}
                onChange={(e) => setReplaceText(e.target.value)}
                placeholder="替换为新口径（如 520 万元 / 轮式巡检机器人）"
                className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <label className="flex cursor-pointer items-center gap-2 text-[11px] text-slate-600">
                <input
                  type="checkbox"
                  checked={includeNotes}
                  onChange={(e) => setIncludeNotes(e.target.checked)}
                  className="accent-indigo-600"
                />
                <span>同步替换演讲者备注、原生模板槽位与已识别 OCR 图层</span>
              </label>

              <button
                type="button"
                disabled={replacing || !findText.trim()}
                onClick={() => executeBatchReplace(findText, replaceText)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-45"
              >
                {replacing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Replace className="h-3.5 w-3.5" />
                )}
                全篇联动替换
              </button>
            </div>

            {lastResult && lastResult.total > 0 && (
              <div className="rounded-lg border border-emerald-200 bg-white p-2.5 text-[11px] text-slate-700">
                <div className="font-bold text-emerald-800">
                  ✓ 已联动更新 {lastResult.pages.length} 页（共 {lastResult.total} 处）：
                </div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {lastResult.pages.map((pg) => (
                    <span
                      key={pg.page_num}
                      className="rounded bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-800"
                    >
                      P{pg.page_num}（{pg.fields.join("+")} ×{pg.count}）
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
