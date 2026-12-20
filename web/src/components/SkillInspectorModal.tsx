import React, { useEffect, useState } from "react";
import { BookOpen, Check, ClipboardCopy, Sparkles, X } from "lucide-react";
import { api } from "../api";
import type { PromptSkillDetail, PromptSkillSummary } from "../types";

interface Props {
  open: boolean;
  skill: PromptSkillSummary | null;
  allSkills?: PromptSkillSummary[];
  onSelectSkill?: (skill: PromptSkillSummary) => void;
  onNotify: (msg: string, isError?: boolean) => void;
  onClose: () => void;
}

export const SkillInspectorModal: React.FC<Props> = ({
  open,
  skill,
  allSkills = [],
  onSelectSkill,
  onNotify,
  onClose,
}) => {
  const [activeId, setActiveId] = useState<string>(skill?.id || allSkills[0]?.id || "");
  const [detail, setDetail] = useState<PromptSkillDetail | null>(null);
  const [viewTab, setViewTab] = useState<"structured" | "raw">("structured");
  const [copiedKind, setCopiedKind] = useState<"script" | "raw" | null>(null);

  useEffect(() => {
    if (!open) return;
    const nextId = skill?.id || allSkills[0]?.id || "";
    setActiveId(nextId);
    setViewTab("structured");
    setCopiedKind(null);
  }, [open, skill?.id]);

  const currentSummary =
    allSkills.find((s) => s.id === activeId) || skill || allSkills[0] || null;

  useEffect(() => {
    if (!open || !currentSummary) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    api
      .getSkillDetail(currentSummary.id)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch(() => {
        if (!cancelled) setDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [open, currentSummary?.id]);

  if (!open || !currentSummary) return null;

  const copyText = async (txt: string, kind: "script" | "raw", okMsg: string) => {
    try {
      await navigator.clipboard.writeText(txt);
      setCopiedKind(kind);
      onNotify(okMsg);
      window.setTimeout(() => setCopiedKind(null), 1800);
    } catch {
      onNotify("复制失败，请手动复制", true);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50/80 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
              <BookOpen className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-base font-extrabold text-slate-900">
                GitHub & X 精品 PPT 提示词 Skill 库
              </h3>
              <p className="text-xs text-slate-500">
                直接读取本地 <code className="rounded bg-slate-200/70 px-1 py-0.5 text-[11px]">skills/*/SKILL.md</code>，大纲、拆页与出图全链路自动生效
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭 Skill 预览"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200/60 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Skill Switcher Strip */}
        {allSkills.length > 1 && (
          <div className="flex flex-wrap gap-1.5 border-b border-slate-200 bg-white px-6 py-3">
            {allSkills.map((item) => {
              const active = item.id === currentSummary.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveId(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-bold transition ${
                    active
                      ? "border-indigo-500 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-slate-50/60 text-slate-600 hover:border-slate-300"
                  }`}
                >
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ background: item.palette.accent }}
                  />
                  {item.short_label}
                </button>
              );
            })}
          </div>
        )}

        {/* Body */}
        <div className="scrollbar-thin flex-1 space-y-4 overflow-y-auto p-6">
          <div className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-extrabold text-slate-900">
                  {currentSummary.title}
                </span>
                {currentSummary.badge && (
                  <span className="rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-bold text-white">
                    {currentSummary.badge}
                  </span>
                )}
                <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-semibold text-slate-600 ring-1 ring-slate-200">
                  默认风格：{currentSummary.preset_style} · {currentSummary.default_pages} 页
                </span>
              </div>
              <p className="text-xs text-slate-600">{currentSummary.tagline}</p>
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                <span className="text-[11px] font-semibold text-slate-400">来源沉淀：</span>
                {currentSummary.sources.map((src) => (
                  <span
                    key={src}
                    className="rounded-md bg-white px-2 py-0.5 text-[10px] font-medium text-slate-600 ring-1 ring-slate-200"
                  >
                    {src}
                  </span>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <span
                title={`主色 ${currentSummary.palette.main}`}
                className="h-5 w-5 rounded-full ring-1 ring-slate-300"
                style={{ background: currentSummary.palette.main }}
              />
              <span
                title={`画布底色 ${currentSummary.palette.secondary}`}
                className="h-5 w-5 rounded-full ring-1 ring-slate-300"
                style={{ background: currentSummary.palette.secondary }}
              />
              <span
                title={`焦点色 ${currentSummary.palette.accent}`}
                className="h-5 w-5 rounded-full ring-1 ring-slate-300"
                style={{ background: currentSummary.palette.accent }}
              />
            </div>
          </div>

          {/* View Mode Toggle */}
          <div className="flex items-center justify-between">
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-bold">
              <button
                type="button"
                onClick={() => setViewTab("structured")}
                className={`rounded-md px-3 py-1 transition ${
                  viewTab === "structured"
                    ? "bg-white text-slate-900 shadow-2xs"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                核心规则拆解
              </button>
              <button
                type="button"
                onClick={() => setViewTab("raw")}
                className={`rounded-md px-3 py-1 transition ${
                  viewTab === "raw"
                    ? "bg-white text-slate-900 shadow-2xs"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                原始 SKILL.md
              </button>
            </div>

            <div className="flex items-center gap-2">
              {currentSummary.external_script_prompt && (
                <button
                  type="button"
                  onClick={() =>
                    copyText(
                      currentSummary.external_script_prompt,
                      "script",
                      `已复制「${currentSummary.short_label}」外部大模型剧本生成 Prompt！`
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-100"
                >
                  {copiedKind === "script" ? (
                    <Check className="h-3.5 w-3.5" />
                  ) : (
                    <ClipboardCopy className="h-3.5 w-3.5" />
                  )}
                  复制外部大模型剧本 Prompt
                </button>
              )}
              {detail?.raw_markdown && (
                <button
                  type="button"
                  onClick={() =>
                    copyText(
                      detail.raw_markdown,
                      "raw",
                      `已复制完整 ${currentSummary.id}/SKILL.md！`
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50"
                >
                  {copiedKind === "raw" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-600" />
                  ) : (
                    <ClipboardCopy className="h-3.5 w-3.5" />
                  )}
                  复制 SKILL.md
                </button>
              )}
            </div>
          </div>

          {viewTab === "structured" ? (
            <div className="space-y-3 text-xs">
              <div className="rounded-xl border border-slate-200 p-3.5">
                <div className="mb-1.5 font-extrabold text-slate-800">1. 叙事与大纲注入提示词</div>
                <pre className="whitespace-pre-wrap font-sans leading-relaxed text-slate-600">
                  {currentSummary.outline_rules}
                </pre>
              </div>
              <div className="rounded-xl border border-slate-200 p-3.5">
                <div className="mb-1.5 font-extrabold text-slate-800">2. 视觉版式与反 AI 味护栏</div>
                <pre className="whitespace-pre-wrap font-sans leading-relaxed text-slate-600">
                  {currentSummary.visual_rules}
                </pre>
              </div>
              {currentSummary.external_script_prompt && (
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="mb-1.5 font-extrabold text-slate-800">
                    3. 外部大模型（Claude / DeepSeek / ChatGPT）剧本生成模板
                  </div>
                  <pre className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-slate-700">
                    {currentSummary.external_script_prompt}
                  </pre>
                </div>
              )}
            </div>
          ) : (
            <pre className="scrollbar-thin max-h-96 overflow-auto rounded-xl border border-slate-200 bg-slate-950 p-4 font-mono text-[11px] leading-relaxed text-slate-100">
              {detail?.raw_markdown || "加载 SKILL.md 中…"}
            </pre>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50/80 px-6 py-3.5">
          <span className="text-[11px] text-slate-500">
            适用场景：{currentSummary.recommended_for.join(" / ")}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 bg-white px-4 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50"
            >
              关闭
            </button>
            {onSelectSkill && (
              <button
                type="button"
                onClick={() => {
                  onSelectSkill(currentSummary);
                  onClose();
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-indigo-700"
              >
                <Sparkles className="h-3.5 w-3.5" />
                启用该 Skill
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
