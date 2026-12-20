import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  GripVertical,
  Layers,
  Plus,
  Sparkles,
  Trash2,
} from "lucide-react";
import type {
  ColorPalette,
  DeckConsistencyReport,
  PageRole,
  SlideCard,
} from "../types";
import {
  TEMPLATE_LAYOUT_OPTIONS,
  TemplateSlideThumb,
  inferClientTemplateSpec,
} from "./TemplateSlideRenderer";

const ROLE_PILL_CLS: Record<PageRole, string> = {
  封面页: "bg-indigo-50 text-indigo-700 border-indigo-200",
  目录页: "bg-sky-50 text-sky-700 border-sky-200",
  章节过渡页: "bg-violet-50 text-violet-700 border-violet-200",
  正文页: "bg-slate-50 text-slate-700 border-slate-200",
  结束页: "bg-emerald-50 text-emerald-700 border-emerald-200",
};

interface Props {
  pages: SlideCard[];
  roles: PageRole[];
  palette?: ColorPalette;
  aspectRatio?: string;
  auditReport: DeckConsistencyReport | null;
  onPatchPage: (pageId: string, patch: { title?: string; page_role?: PageRole }) => void;
  onReorderPages: (fromId: string, toId: string) => void;
  onInsertAfter: (pageId: string) => void;
  onDeletePage: (pageId: string) => void;
  onOpenTemplateStudio: (pageId: string) => void;
  onJumpToDetail: (pageId: string) => void;
  onAddEndPage: () => void;
}

export const StorylineBoard: React.FC<Props> = ({
  pages,
  roles,
  palette,
  aspectRatio = "16:9",
  auditReport,
  onPatchPage,
  onReorderPages,
  onInsertAfter,
  onDeletePage,
  onOpenTemplateStudio,
  onJumpToDetail,
  onAddEndPage,
}) => {
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [draftTitles, setDraftTitles] = useState<Record<string, string>>({});

  const storyline = auditReport?.storyline;
  const issuesByPage = new Map<string, string[]>();
  for (const iss of storyline?.issues || []) {
    const arr = issuesByPage.get(iss.page_id) || [];
    arr.push(`${iss.message}（${iss.suggestion}）`);
    issuesByPage.set(iss.page_id, arr);
  }

  return (
    <div className="space-y-3">
      {/* Storyline Health & Cadence Summary Strip */}
      <div className="rounded-2xl border border-slate-200 bg-white p-3.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="font-extrabold text-slate-900">全篇故事线脉络诊断</span>
            {storyline ? (
              storyline.issue_count === 0 ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-700">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  叙事闭环与版式节奏极佳（{storyline.health_score}/100）
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-bold text-amber-800">
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                  健康度 {storyline.health_score}/100 · 发现 {storyline.issue_count} 处标题或版式节奏优化点
                </span>
              )
            ) : (
              <span className="text-[11px] text-slate-400">按住卡片左上角手柄可自由拖拽重排章节顺序</span>
            )}
          </div>
          <span className="text-[11px] text-slate-400">
            提示：先在此视图审定每页「结论型标题」与版式交替节奏，再切回详编或精绘重点页
          </span>
        </div>

        {storyline && storyline.issues.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {storyline.issues.slice(0, 6).map((iss, i) => (
              <button
                key={i}
                type="button"
                onClick={() => onOpenTemplateStudio(iss.page_id)}
                title={iss.suggestion}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1 text-[11px] font-semibold text-amber-900 transition hover:bg-amber-100"
              >
                <span>{iss.message}</span>
                <span className="text-[10px] font-bold text-indigo-700">→ 调整版式</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* 4-Column Compact Storyboard Grid */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {pages.map((page, idx) => {
          const role: PageRole = page.page_role || (idx === 0 ? "封面页" : "正文页");
          const currentTitle = draftTitles[page.id] ?? page.title;
          const spec = inferClientTemplateSpec(page, idx, currentTitle, page.content);
          const layoutLabel =
            TEMPLATE_LAYOUT_OPTIONS.find((o) => o.id === spec.layout_id)?.label || spec.layout_id;
          const pageIssues = issuesByPage.get(page.id) || [];
          const isOver = overId === page.id && dragId !== page.id;

          return (
            <div
              key={page.id}
              onDragOver={(e) => {
                if (!dragId || dragId === page.id) return;
                e.preventDefault();
                if (overId !== page.id) setOverId(page.id);
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (dragId && dragId !== page.id) {
                  onReorderPages(dragId, page.id);
                }
                setDragId(null);
                setOverId(null);
              }}
              className={`group flex flex-col overflow-hidden rounded-2xl border bg-white shadow-xs transition ${
                isOver
                  ? "border-indigo-500 ring-2 ring-indigo-500/25"
                  : pageIssues.length > 0
                    ? "border-amber-300 hover:border-amber-400"
                    : "border-slate-200 hover:border-indigo-300"
              }`}
            >
              {/* Card Top Meta Strip */}
              <div className="flex items-center justify-between gap-1.5 border-b border-slate-100 bg-slate-50/80 px-2.5 py-1.5">
                <div className="flex items-center gap-1.5">
                  <div
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.effectAllowed = "move";
                      e.dataTransfer.setData("text/plain", page.id);
                      setDragId(page.id);
                    }}
                    onDragEnd={() => {
                      setDragId(null);
                      setOverId(null);
                    }}
                    title="拖拽调整顺序"
                    className="cursor-grab rounded p-0.5 text-slate-400 hover:bg-white hover:text-indigo-600"
                  >
                    <GripVertical className="h-3.5 w-3.5" />
                  </div>
                  <span className="font-mono text-xs font-black text-slate-800">
                    P{String(idx + 1).padStart(2, "0")}
                  </span>
                  <select
                    value={role}
                    onChange={(e) => onPatchPage(page.id, { page_role: e.target.value as PageRole })}
                    className={`rounded-md border px-1.5 py-0.5 text-[10px] font-bold outline-none ${ROLE_PILL_CLS[role]}`}
                  >
                    {roles.map((r) => (
                      <option key={r} value={r}>
                        {r}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => onOpenTemplateStudio(page.id)}
                  title="点击切换或精编本页原生模板版式"
                  className="inline-flex items-center gap-1 rounded-md bg-white px-1.5 py-0.5 text-[10px] font-bold text-indigo-700 ring-1 ring-slate-200 hover:ring-indigo-300"
                >
                  <Layers className="h-2.5 w-2.5" />
                  {layoutLabel}
                </button>
              </div>

              {/* Mini 16:9 Live Preview */}
              <div className="relative aspect-video w-full overflow-hidden border-b border-slate-100 bg-slate-100">
                {page.generated_image_url ? (
                  <img
                    src={page.generated_image_url}
                    alt={page.title}
                    onClick={() => onJumpToDetail(page.id)}
                    className="h-full w-full cursor-pointer object-cover"
                  />
                ) : (
                  <TemplateSlideThumb
                    spec={spec}
                    palette={palette}
                    aspectRatio={aspectRatio}
                    pageNum={idx + 1}
                    onClick={() => onOpenTemplateStudio(page.id)}
                  />
                )}
                {page.generated_image_url && (
                  <span className="pointer-events-none absolute right-1.5 top-1.5 rounded bg-slate-900/75 px-1.5 py-0.5 text-[9px] font-bold text-white">
                    AI 已成图
                  </span>
                )}
              </div>

              {/* Inline Action Title Editor + Quick Buttons */}
              <div className="flex flex-1 flex-col justify-between gap-2 p-2.5">
                <div>
                  <input
                    type="text"
                    value={currentTitle}
                    onChange={(e) =>
                      setDraftTitles((prev) => ({ ...prev, [page.id]: e.target.value }))
                    }
                    onBlur={() => {
                      const next = (draftTitles[page.id] ?? page.title).trim();
                      if (next && next !== page.title) {
                        onPatchPage(page.id, { title: next });
                      }
                    }}
                    placeholder="输入一句话结论标题…"
                    className="w-full rounded-lg border border-transparent bg-slate-50/70 px-2 py-1 text-xs font-bold text-slate-900 outline-none focus:border-indigo-400 focus:bg-white"
                  />
                  {pageIssues.length > 0 && (
                    <p
                      title={pageIssues.join("\n")}
                      className="mt-1 line-clamp-1 px-1 text-[10px] font-semibold text-amber-700"
                    >
                      ⚠ {pageIssues[0]}
                    </p>
                  )}
                </div>

                <div className="flex items-center justify-between border-t border-slate-100 pt-1.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => onJumpToDetail(page.id)}
                    className="inline-flex items-center gap-1 font-bold text-indigo-600 hover:text-indigo-800"
                  >
                    <Sparkles className="h-3 w-3" />
                    详编正文
                  </button>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => onInsertAfter(page.id)}
                      title="在后方插入新页"
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-indigo-600"
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onDeletePage(page.id)}
                      title="删除本页"
                      className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            </div>
          );
        })}

        {/* Add Slide Tile */}
        <button
          type="button"
          onClick={onAddEndPage}
          className="flex min-h-[210px] flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-slate-300 bg-white/50 p-4 text-xs font-bold text-slate-500 transition hover:border-indigo-400 hover:bg-indigo-50/40 hover:text-indigo-700"
        >
          <Plus className="h-5 w-5" />
          <span>新增一页幻灯片</span>
        </button>
      </div>
    </div>
  );
};
