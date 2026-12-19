import React, { useEffect, useRef, useState } from "react";
import { Palette, Upload, X } from "lucide-react";
import { api } from "../api";
import type { ColorPalette, CuratedPalette } from "../types";

interface Props {
  open: boolean;
  curated: CuratedPalette[];
  useSmartColor: boolean;
  palette: ColorPalette;
  onClose: () => void;
  onApply: (useSmartColor: boolean, palette: ColorPalette) => void;
}

function isDarkHex(hex: string): boolean {
  const s = hex.replace("#", "");
  if (s.length !== 6) return false;
  const r = parseInt(s.slice(0, 2), 16);
  const g = parseInt(s.slice(2, 4), 16);
  const b = parseInt(s.slice(4, 6), 16);
  return r * 0.299 + g * 0.587 + b * 0.114 < 138;
}

export const ColorStudioModal: React.FC<Props> = ({
  open,
  curated,
  useSmartColor: initSmart,
  palette: initPal,
  onClose,
  onApply,
}) => {
  const [smart, setSmart] = useState(initSmart);
  const [pal, setPal] = useState<ColorPalette>(initPal);
  const [extracting, setExtracting] = useState(false);
  const [extractErr, setExtractErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setSmart(initSmart);
      setPal(initPal);
      setExtractErr("");
    }
  }, [open, initSmart, initPal]);

  if (!open) return null;

  const darkBg = !smart && isDarkHex(pal.secondary);
  const previewMain = smart ? "#1E3A8A" : pal.main;
  const previewBg = smart ? "#FFFFFF" : pal.secondary;
  const previewAccent = smart ? "#F97316" : pal.accent;

  const handleExtract = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setExtracting(true);
    setExtractErr("");
    try {
      const res = await api.extractPalette(f);
      setPal(res.palette);
      setSmart(false);
    } catch (err: any) {
      setExtractErr(err.message || "参考图取色失败，请确认上传的是 PNG/JPG/WEBP 图片");
    } finally {
      setExtracting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="flex h-[82vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl md:flex-row"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Left preset list */}
        <div className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-slate-50/70 md:w-64 md:border-b-0 md:border-r">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
            <div className="flex items-center gap-2 font-bold text-slate-900">
              <Palette className="h-4 w-4 text-indigo-600" />
              配色工作室
            </div>
            <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-slate-200 md:hidden">
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="flex-1 space-y-1.5 overflow-y-auto p-3 scrollbar-thin">
            {curated.map((c) => {
              const selected =
                (c.id === "smart" && smart) ||
                (!smart &&
                  c.id !== "smart" &&
                  c.colors.main.toLowerCase() === pal.main.toLowerCase() &&
                  c.colors.secondary.toLowerCase() === pal.secondary.toLowerCase());
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => {
                    if (c.id === "smart") setSmart(true);
                    else {
                      setSmart(false);
                      setPal(c.colors);
                    }
                  }}
                  className={`flex w-full items-center gap-3 rounded-xl border p-2.5 text-left transition ${
                    selected
                      ? "border-indigo-500 bg-indigo-50/80 shadow-xs"
                      : "border-transparent hover:border-slate-200 hover:bg-white"
                  }`}
                >
                  <div className="flex h-7 w-7 shrink-0 overflow-hidden rounded-md border border-slate-200">
                    <span className="w-1/3" style={{ background: c.colors.main }} />
                    <span className="w-1/3" style={{ background: c.colors.secondary }} />
                    <span className="w-1/3" style={{ background: c.colors.accent }} />
                  </div>
                  <div className="min-w-0">
                    <div className="truncate text-xs font-bold text-slate-900">{c.name}</div>
                    <div className="truncate text-[10px] text-slate-500">{c.desc}</div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right controls & live preview */}
        <div className="flex flex-1 flex-col">
          <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
            <span className="text-sm font-bold text-slate-800">三色视觉基因（反彩虹卡强约束）</span>
            <div className="flex items-center gap-2">
              <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp,image/gif" className="hidden" onChange={handleExtract} />
              <button
                type="button"
                disabled={extracting}
                onClick={() => fileRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-100"
              >
                <Upload className="h-3.5 w-3.5" />
                {extracting ? "取色中…" : "从参考图取色"}
              </button>
              <button onClick={onClose} className="hidden rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 md:inline-flex">
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="space-y-4 p-6">
            {extractErr && (
              <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2 text-xs font-medium text-red-700">
                {extractErr}
              </div>
            )}
            {smart ? (
              <div className="rounded-xl border border-dashed border-indigo-200 bg-indigo-50/40 p-4 text-center text-xs font-medium text-indigo-700">
                ✨ AI 智能调配已开启：Gemini 将围绕演示主题自动锁定统一主色、画布背景与强调色。
              </div>
            ) : (
              <div className="grid grid-cols-3 gap-4">
                {(
                  [
                    ["main", "主题主色 (Main)"],
                    ["secondary", "画布背景 (Canvas)"],
                    ["accent", "点缀强调 (Accent)"],
                  ] as const
                ).map(([key, label]) => (
                  <div key={key}>
                    <label className="mb-1.5 block text-[11px] font-bold text-slate-600">{label}</label>
                    <div className="relative flex items-center gap-2 rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2">
                      <span
                        className="h-6 w-6 shrink-0 rounded-full border border-slate-300 shadow-inner"
                        style={{ backgroundColor: pal[key] }}
                      />
                      <input
                        type="text"
                        value={pal[key]}
                        onChange={(e) => setPal({ ...pal, [key]: e.target.value })}
                        className="w-full bg-transparent font-mono text-xs font-semibold text-slate-800 outline-none"
                      />
                      <input
                        type="color"
                        value={/^#[0-9a-fA-F]{6}$/.test(pal[key]) ? pal[key] : "#1E3A8A"}
                        onChange={(e) => setPal({ ...pal, [key]: e.target.value.toUpperCase() })}
                        className="absolute inset-0 cursor-pointer opacity-0"
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* 16:9 Live Slide Color Preview */}
            <div className="rounded-xl border border-slate-200 bg-slate-100 p-4">
              <div className="mb-2 flex items-center justify-between text-[11px] font-bold text-slate-500">
                <span>16:9 实时配色预览</span>
                <span>{smart ? "AI 自适应" : `${pal.secondary} / ${pal.main} / ${pal.accent}`}</span>
              </div>
              <div
                className="relative aspect-video w-full overflow-hidden rounded-lg border border-slate-300/60 p-6 shadow-md transition-colors duration-300"
                style={{ backgroundColor: previewBg }}
              >
                <div className="mb-2 h-1 w-12 rounded-full" style={{ backgroundColor: previewAccent }} />
                <div
                  className="text-xl font-black tracking-tight"
                  style={{ color: darkBg ? "#F8FAFC" : "#0F172A" }}
                >
                  战略级演示视觉基因 <span style={{ color: previewMain }}>统一配色锁</span>
                </div>
                <div
                  className="mt-1.5 text-xs"
                  style={{ color: darkBg ? "#94A3B8" : "#64748B" }}
                >
                  生成时自动生成 300×100 色板参考条 + HEX 强协议，杜绝多卡彩虹混搭
                </div>
                <div className="mt-5 grid grid-cols-3 gap-3">
                  <div
                    className="rounded-lg p-3 text-white shadow-sm"
                    style={{ backgroundColor: previewMain }}
                  >
                    <div className="text-[10px] opacity-80">核心指标</div>
                    <div className="mt-1 text-lg font-black">+42.8%</div>
                  </div>
                  <div
                    className="rounded-lg border p-3"
                    style={{
                      borderColor: previewMain,
                      color: darkBg ? "#E2E8F0" : "#1E293B",
                    }}
                  >
                    <div className="text-[10px] opacity-70">强调焦点</div>
                    <div className="mt-1 text-lg font-black" style={{ color: previewAccent }}>
                      2.4x
                    </div>
                  </div>
                  <div
                    className="rounded-lg border p-3"
                    style={{
                      borderColor: darkBg ? "#334155" : "#CBD5E1",
                      color: darkBg ? "#E2E8F0" : "#1E293B",
                    }}
                  >
                    <div className="text-[10px] opacity-70">一致视觉</div>
                    <div className="mt-1 text-sm font-bold">16:9 · 2K</div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-auto flex items-center justify-end gap-2.5 border-t border-slate-200 bg-slate-50/70 px-6 py-3.5">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => {
                onApply(smart, pal);
                onClose();
              }}
              className="rounded-xl bg-indigo-600 px-5 py-2 text-xs font-bold text-white shadow-sm hover:bg-indigo-700"
            >
              确认应用配色
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
