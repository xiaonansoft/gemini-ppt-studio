import React, { useEffect, useRef, useState } from "react";
import {
  FolderKanban,
  KeyRound,
  Plus,
  Settings,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api } from "./api";
import { CreationHub } from "./components/CreationHub";
import { DeckWorkspace } from "./components/DeckWorkspace";
import { SettingsModal } from "./components/SettingsModal";
import type { MetaPayload, Project } from "./types";

export const App: React.FC = () => {
  const [meta, setMeta] = useState<MetaPayload | null>(null);
  const [initError, setInitError] = useState<string | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [view, setView] = useState<"create" | "workspace">("create");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const notify = (msg: string, isError = false) => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    setToast({ msg, isError });
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
    }, 4200);
  };

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    };
  }, []);

  const loadInitial = () => {
    setInitError(null);
    Promise.all([api.getMeta(), api.listProjects()])
      .then(([m, list]) => {
        setMeta(m);
        setProjects(list);
        const params = new URLSearchParams(window.location.search);
        const reviewId = params.get("review");
        if (reviewId && list.some((p) => p.id === reviewId)) {
          setActiveProjectId(reviewId);
          setView("workspace");
        }
      })
      .catch((err) => {
        const msg = err.message || "初始化加载失败";
        setInitError(msg);
        notify(msg, true);
      });
  };

  useEffect(() => {
    loadInitial();
  }, []);

  const activeProject = projects.find((p) => p.id === activeProjectId) || null;

  const handleProjectCreated = (proj: Project) => {
    setProjects((prev) => [proj, ...prev.filter((p) => p.id !== proj.id)]);
    setActiveProjectId(proj.id);
    setView("workspace");
  };

  const handleProjectUpdated = (proj: Project) => {
    setProjects((prev) =>
      prev.some((p) => p.id === proj.id) ? prev.map((p) => (p.id === proj.id ? proj : p)) : prev
    );
  };

  const handleProjectImported = (proj: Project) => {
    setProjects((prev) => [proj, ...prev.filter((p) => p.id !== proj.id)]);
    setActiveProjectId(proj.id);
    setView("workspace");
  };

  const handleDeleteProject = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      await api.deleteProject(id);
      setProjects((prev) => prev.filter((p) => p.id !== id));
      if (activeProjectId === id) {
        setActiveProjectId(null);
        setView("create");
      }
      notify("项目已删除");
    } catch (err: any) {
      notify(err.message || "删除失败", true);
    }
  };

  if (!meta) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-[#F6F8FC] p-6 text-center text-sm font-bold text-slate-500">
        {initError ? (
          <>
            <div className="text-red-600">连接本地引擎失败：{initError}</div>
            <button
              type="button"
              onClick={loadInitial}
              className="rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-700"
            >
              重新连接
            </button>
          </>
        ) : (
          <span>正在连接 Gemini PPT Studio 本地引擎…</span>
        )}
      </div>
    );
  }

  const isVolcengine = meta.settings.provider === "volcengine";
  const activeImageModel = isVolcengine ? meta.settings.ark_image_model : meta.settings.image_model;
  const activeTextModel = isVolcengine ? meta.settings.ark_text_model : meta.settings.text_model;
  const activeKeyName = isVolcengine ? "ARK_API_KEY" : "GEMINI_API_KEY";

  return (
    <div className="flex min-h-screen flex-col bg-[#F6F8FC] text-slate-900">
      {/* Top Navbar */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-slate-200/80 bg-white/90 px-5 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setView("create")}
            className="flex items-center gap-2.5 text-left"
          >
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-black tracking-tight text-slate-900">
                Gemini PPT Studio
              </div>
              <div className="text-[10px] font-medium text-slate-400">
                {activeImageModel} · {activeTextModel}
              </div>
            </div>
          </button>
        </div>

        <div className="flex items-center gap-2.5">
          {!meta.settings.has_api_key && (
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-bold text-amber-800 hover:bg-amber-100"
            >
              <KeyRound className="h-3.5 w-3.5" />
              请先配置 {activeKeyName}
            </button>
          )}

          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
          >
            <Settings className="h-3.5 w-3.5" />
            模型设置
          </button>
        </div>
      </header>

      {/* Main Layout: Sidebar + Content */}
      <div className="flex min-h-0 flex-1">
        <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200/80 bg-white p-3.5 md:flex">
          <button
            type="button"
            onClick={() => setView("create")}
            className={`mb-4 flex w-full items-center justify-center gap-2 rounded-xl py-2.5 text-xs font-bold transition ${
              view === "create"
                ? "bg-indigo-600 text-white shadow-sm"
                : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
            }`}
          >
            <Plus className="h-4 w-4" />
            开始新创作
          </button>

          <div className="mb-2 flex items-center gap-1.5 px-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <FolderKanban className="h-3.5 w-3.5" />
            本地项目 ({projects.length})
          </div>

          <div className="flex-1 space-y-1.5 overflow-y-auto scrollbar-thin">
            {projects.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-200 p-4 text-center text-xs text-slate-400">
                暂无项目，在右侧任选一种方式开始创作
              </div>
            ) : (
              projects.map((p) => {
                const selected = view === "workspace" && activeProjectId === p.id;
                const done = p.pages.filter((s) => !!s.generated_image_url).length;
                return (
                  <div
                    key={p.id}
                    onClick={() => {
                      setActiveProjectId(p.id);
                      setView("workspace");
                    }}
                    className={`group flex cursor-pointer items-center justify-between gap-2 rounded-xl border p-2.5 transition ${
                      selected
                        ? "border-indigo-300 bg-indigo-50/70"
                        : "border-transparent hover:border-slate-200 hover:bg-slate-50"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="truncate text-xs font-bold text-slate-800">{p.name}</div>
                      <div className="mt-0.5 text-[10px] text-slate-500">
                        {done}/{p.pages.length} 页已生图 · {p.options.preset_style}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => handleDeleteProject(e, p.id)}
                      className="rounded p-1 text-slate-400 opacity-0 transition hover:bg-red-50 hover:text-red-600 group-hover:opacity-100"
                      title="删除项目"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </aside>

        <main className="studio-grid-bg flex-1 overflow-y-auto">
          {view === "workspace" && activeProject ? (
            <DeckWorkspace
              key={activeProject.id}
              project={activeProject}
              meta={meta}
              onProjectUpdated={handleProjectUpdated}
              onProjectImported={handleProjectImported}
              onNotify={notify}
            />
          ) : (
            <CreationHub
              meta={meta}
              onProjectCreated={handleProjectCreated}
              onNotify={notify}
            />
          )}
        </main>
      </div>

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 rounded-xl border px-4 py-3 text-xs font-bold shadow-xl ${
            toast.isError
              ? "border-red-200 bg-red-50 text-red-700"
              : "border-emerald-200 bg-emerald-50 text-emerald-800"
          }`}
        >
          {toast.msg}
        </div>
      )}

      <SettingsModal
        open={settingsOpen}
        meta={meta}
        onClose={() => setSettingsOpen(false)}
        onSaved={(settings) => {
          setMeta((prev) => (prev ? { ...prev, settings } : prev));
          notify(
            settings.provider === "volcengine"
              ? "火山引擎方舟模型与 API 配置已保存"
              : "Gemini 模型与 API 配置已保存"
          );
        }}
      />
    </div>
  );
};
