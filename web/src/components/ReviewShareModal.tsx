import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Link2,
  MessageSquarePlus,
  Mic,
  Send,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api";
import type { Project, SlideCard } from "../types";

interface Props {
  project: Project;
  initialPageId?: string | null;
  onClose: () => void;
  onProjectUpdated: (proj: Project) => void;
  onApplyCommentToStudio: (pageId: string, instruction: string) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

export const ReviewShareModal: React.FC<Props> = ({
  project,
  initialPageId,
  onClose,
  onProjectUpdated,
  onApplyCommentToStudio,
  onNotify,
}) => {
  const initialIdx = Math.max(
    0,
    initialPageId ? project.pages.findIndex((p) => p.id === initialPageId) : 0
  );
  const [idx, setIdx] = useState(initialIdx);
  const [author, setAuthor] = useState("审阅人");
  const [commentText, setCommentText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const pages = project.pages;
  const current: SlideCard | undefined = pages[idx];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLElement &&
        (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")
      ) {
        return;
      }
      if (e.key === "ArrowLeft") setIdx((i) => Math.max(0, i - 1));
      if (e.key === "ArrowRight") setIdx((i) => Math.min(pages.length - 1, i + 1));
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pages.length, onClose]);

  if (!current) return null;

  const handleAddComment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!commentText.trim()) return;
    setSubmitting(true);
    try {
      const updated = await api.addPageComment(project.id, current.id, author, commentText.trim());
      onProjectUpdated(updated);
      setCommentText("");
      onNotify("批注已保存，可一键转为 AI 改稿指令");
    } catch (err: any) {
      onNotify(err.message || "添加批注失败", true);
    } finally {
      setSubmitting(false);
    }
  };

  const handleCopyShareLink = async () => {
    const url = `${window.location.origin}/?review=${encodeURIComponent(project.id)}`;
    try {
      await navigator.clipboard.writeText(url);
      onNotify("已复制本地评审演示链接（局域网同网段可直接打开查看与批注）");
    } catch {
      onNotify(url);
    }
  };

  const comments = current.comments || [];

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-slate-950/92 text-white backdrop-blur-md">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900 px-5 py-3">
        <div className="flex items-center gap-3 min-w-0">
          <span className="rounded-lg bg-emerald-500/20 px-2.5 py-1 text-xs font-bold text-emerald-300">
            审阅与批注演示模式
          </span>
          <h3 className="truncate text-sm font-bold">{project.name}</h3>
          <span className="text-xs text-slate-400">
            第 {idx + 1} / {pages.length} 页
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleCopyShareLink}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-700"
          >
            <Link2 className="h-3.5 w-3.5" />
            复制评审链接
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
      </div>

      {/* Main */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left: Slide Presentation Stage */}
        <div className="flex flex-1 flex-col items-center justify-between overflow-auto p-6">
          <div className="flex w-full max-w-4xl flex-1 items-center justify-center gap-3">
            <button
              type="button"
              disabled={idx === 0}
              onClick={() => setIdx((i) => Math.max(0, i - 1))}
              className="rounded-full bg-slate-800/80 p-2.5 text-white hover:bg-slate-700 disabled:opacity-30"
            >
              <ChevronLeft className="h-5 w-5" />
            </button>

            <div className="relative aspect-video w-full overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
              {current.generated_image_url ? (
                <img
                  src={current.generated_image_url}
                  alt={current.title}
                  className="h-full w-full object-contain"
                />
              ) : (
                <div className="flex h-full flex-col items-center justify-center p-8 text-center">
                  <div className="text-lg font-bold text-slate-200">{current.title}</div>
                  <p className="mt-2 max-w-xl whitespace-pre-wrap text-xs text-slate-400">
                    {current.content || "本页尚未生图"}
                  </p>
                </div>
              )}
            </div>

            <button
              type="button"
              disabled={idx >= pages.length - 1}
              onClick={() => setIdx((i) => Math.min(pages.length - 1, i + 1))}
              className="rounded-full bg-slate-800/80 p-2.5 text-white hover:bg-slate-700 disabled:opacity-30"
            >
              <ChevronRight className="h-5 w-5" />
            </button>
          </div>

          {/* Speaker Notes Strip */}
          {current.speaker_notes && (
            <div className="mt-4 w-full max-w-4xl rounded-xl border border-slate-800 bg-slate-900/90 p-3.5">
              <div className="mb-1 flex items-center gap-1.5 text-[11px] font-bold text-emerald-400">
                <Mic className="h-3.5 w-3.5" />
                本页演讲提词备注
              </div>
              <p className="whitespace-pre-wrap text-xs leading-relaxed text-slate-300">
                {current.speaker_notes}
              </p>
            </div>
          )}

          {/* Thumbnail filmstrip */}
          <div className="scrollbar-thin mt-4 flex w-full max-w-4xl gap-2 overflow-x-auto pb-1">
            {pages.map((p, pIdx) => {
              const unresolved = (p.comments || []).filter((c) => !c.resolved).length;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setIdx(pIdx)}
                  className={`relative aspect-video w-28 shrink-0 overflow-hidden rounded-lg border text-left transition ${
                    pIdx === idx ? "border-indigo-400 ring-2 ring-indigo-500/40" : "border-slate-700 opacity-75 hover:opacity-100"
                  }`}
                >
                  {p.generated_image_url ? (
                    <img src={p.generated_image_url} alt="" className="h-full w-full object-cover" />
                  ) : (
                    <div className="flex h-full items-center justify-center bg-slate-800 p-1 text-[10px] text-slate-400">
                      P{pIdx + 1}
                    </div>
                  )}
                  <span className="absolute left-1 top-1 rounded bg-black/70 px-1 text-[9px] font-bold">
                    P{pIdx + 1}
                  </span>
                  {unresolved > 0 && (
                    <span className="absolute right-1 top-1 rounded-full bg-amber-500 px-1.5 text-[9px] font-bold text-slate-950">
                      {unresolved}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Right: Comment-to-Edit Panel */}
        <div className="flex w-full shrink-0 flex-col border-t border-slate-800 bg-slate-900 lg:w-96 lg:border-l lg:border-t-0">
          <div className="border-b border-slate-800 px-5 py-3.5">
            <div className="flex items-center gap-2 text-sm font-bold">
              <MessageSquarePlus className="h-4 w-4 text-amber-400" />
              第 {idx + 1} 页评审批注（{comments.length}）
            </div>
            <p className="mt-0.5 text-[11px] text-slate-400">
              留言后可一键带入「单页精修工作台」执行 AI 改稿
            </p>
          </div>

          <div className="scrollbar-thin flex-1 space-y-2.5 overflow-y-auto p-4">
            {comments.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-700 p-6 text-center text-xs text-slate-500">
                本页暂无评审批注，在下方输入修改意见。
              </div>
            ) : (
              comments.map((c) => (
                <div
                  key={c.id}
                  className={`rounded-xl border p-3 text-xs ${
                    c.resolved
                      ? "border-slate-800 bg-slate-950/40 opacity-60"
                      : "border-slate-700 bg-slate-800/70"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
                    <span className="font-bold text-slate-200">{c.author}</span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            const updated = await api.patchPageComment(project.id, current.id, c.id, !c.resolved);
                            onProjectUpdated(updated);
                          } catch (err: any) {
                            onNotify(err.message || "更新批注状态失败", true);
                          }
                        }}
                        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-bold ${
                          c.resolved ? "bg-emerald-500/20 text-emerald-300" : "bg-slate-700 text-slate-300 hover:bg-slate-600"
                        }`}
                      >
                        <CheckCircle2 className="h-3 w-3" />
                        {c.resolved ? "已解决" : "标记完成"}
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            const updated = await api.deletePageComment(project.id, current.id, c.id);
                            onProjectUpdated(updated);
                          } catch (err: any) {
                            onNotify(err.message || "删除批注失败", true);
                          }
                        }}
                        className="rounded p-1 text-slate-500 hover:text-rose-400"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                  <p className="mt-1.5 leading-relaxed text-slate-200">{c.text}</p>
                  {!c.resolved && current.generated_image_url && (
                    <button
                      type="button"
                      onClick={() => onApplyCommentToStudio(current.id, c.text)}
                      className="mt-2.5 inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-indigo-500"
                    >
                      <Sparkles className="h-3 w-3" />
                      采纳并进入 AI 改稿
                    </button>
                  )}
                </div>
              ))
            )}
          </div>

          <form onSubmit={handleAddComment} className="space-y-2 border-t border-slate-800 p-4">
            <input
              type="text"
              value={author}
              onChange={(e) => setAuthor(e.target.value)}
              placeholder="您的称呼（如：总工 / 部门主管）"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white outline-none focus:border-indigo-500"
            />
            <textarea
              rows={3}
              value={commentText}
              onChange={(e) => setCommentText(e.target.value)}
              placeholder="输入对本页的修改建议，例如：把右侧数据改成柱状图，标题结论再突出 96% 准确率"
              className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-xs text-white outline-none focus:border-indigo-500"
            />
            <button
              type="submit"
              disabled={submitting || !commentText.trim()}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-amber-500 py-2 text-xs font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" />
              提交本页批注
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
