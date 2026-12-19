import React, { useEffect, useState } from "react";
import { ChevronDown, KeyRound, Save, Server, Sparkles, X, Zap } from "lucide-react";
import { api } from "../api";
import type { MaskedSettings, MetaPayload } from "../types";

interface Props {
  open: boolean;
  meta: MetaPayload;
  onClose: () => void;
  onSaved: (settings: MaskedSettings) => void;
}

type QualityTier = "fast" | "balanced" | "best";

interface ModelOptionsGroup {
  text: string[];
  vision: string[];
  image: string[];
}

function pickFromList(list: string[], index: number, fallback: string): string {
  if (!list.length) return fallback;
  const clamped = Math.max(0, Math.min(index, list.length - 1));
  return list[clamped];
}

function getTierPreset(opts: ModelOptionsGroup, tier: QualityTier) {
  if (tier === "fast") {
    return {
      text: pickFromList(opts.text, opts.text.length > 1 ? 1 : 0, opts.text[0] || ""),
      vision: pickFromList(opts.vision, opts.vision.length > 1 ? 1 : 0, opts.vision[0] || ""),
      image: pickFromList(opts.image, opts.image.length > 1 ? 1 : 0, opts.image[0] || ""),
      concurrency: 2,
      stagger: 1.5,
    };
  }
  if (tier === "best") {
    return {
      text: pickFromList(opts.text, 0, opts.text[0] || ""),
      vision: pickFromList(opts.vision, 0, opts.vision[0] || ""),
      image: pickFromList(opts.image, 0, opts.image[0] || ""),
      concurrency: 4,
      stagger: 2.0,
    };
  }
  // balanced
  return {
    text: pickFromList(opts.text, 0, opts.text[0] || ""),
    vision: pickFromList(opts.vision, opts.vision.length > 1 ? 1 : 0, opts.vision[0] || ""),
    image: pickFromList(opts.image, 0, opts.image[0] || ""),
    concurrency: 4,
    stagger: 1.0,
  };
}

function detectTier(
  opts: ModelOptionsGroup,
  text: string,
  vision: string,
  image: string
): QualityTier | "custom" {
  for (const tier of ["balanced", "fast", "best"] as QualityTier[]) {
    const p = getTierPreset(opts, tier);
    if (p.text === text && p.vision === vision && p.image === image) {
      return tier;
    }
  }
  return "custom";
}

const TIER_CARDS: Array<{
  id: QualityTier;
  title: string;
  badge: string;
  desc: string;
}> = [
  {
    id: "fast",
    title: "极速省钱",
    badge: "低成本",
    desc: "优先轻量模型，适合快速试稿与日常内部汇报。",
  },
  {
    id: "balanced",
    title: "均衡推荐",
    badge: "默认",
    desc: "兼顾大纲质量、视觉定位速度与配图清晰度。",
  },
  {
    id: "best",
    title: "顶级画质",
    badge: "高精度",
    desc: "全链路旗舰模型，适合重要答辩与对外方案。",
  },
];

export const SettingsModal: React.FC<Props> = ({ open, meta, onClose, onSaved }) => {
  const [provider, setProvider] = useState<"gemini" | "volcengine">(meta.settings.provider || "gemini");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(meta.settings.gemini_base_url || "");
  const [textModel, setTextModel] = useState(meta.settings.text_model);
  const [visionModel, setVisionModel] = useState(meta.settings.vision_model);
  const [imageModel, setImageModel] = useState(meta.settings.image_model);

  const [arkApiKey, setArkApiKey] = useState("");
  const [arkBaseUrl, setArkBaseUrl] = useState(
    meta.settings.ark_base_url || "https://ark.cn-beijing.volces.com/api/v3"
  );
  const [arkTextModel, setArkTextModel] = useState(
    meta.settings.ark_text_model || "deepseek-v4-1-flash-261017"
  );
  const [arkVisionModel, setArkVisionModel] = useState(
    meta.settings.ark_vision_model || "doubao-seed-2-1-pro-260915"
  );
  const [arkImageModel, setArkImageModel] = useState(
    meta.settings.ark_image_model || "doubao-seedream-5-5-261028"
  );
  const [allowCrossProviderOcr, setAllowCrossProviderOcr] = useState(
    Boolean(meta.settings.allow_cross_provider_ocr)
  );

  const [stagger, setStagger] = useState(meta.settings.stagger_seconds);
  const [concurrency, setConcurrency] = useState(meta.settings.max_concurrency);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open) return;
    setProvider(meta.settings.provider || "gemini");
    setApiKey("");
    setArkApiKey("");
    setBaseUrl(meta.settings.gemini_base_url || "");
    setTextModel(meta.settings.text_model);
    setVisionModel(meta.settings.vision_model);
    setImageModel(meta.settings.image_model);
    setArkBaseUrl(meta.settings.ark_base_url || "https://ark.cn-beijing.volces.com/api/v3");
    setArkTextModel(meta.settings.ark_text_model || "deepseek-v4-1-flash-261017");
    setArkVisionModel(meta.settings.ark_vision_model || "doubao-seed-2-1-pro-260915");
    setArkImageModel(meta.settings.ark_image_model || "doubao-seedream-5-5-261028");
    setAllowCrossProviderOcr(Boolean(meta.settings.allow_cross_provider_ocr));
    setStagger(meta.settings.stagger_seconds);
    setConcurrency(meta.settings.max_concurrency);
    setAdvancedOpen(false);
    setErr("");
  }, [open, meta.settings]);

  if (!open) return null;

  const arkOpts: ModelOptionsGroup = meta.ark_model_options || {
    text: ["deepseek-v4-1-flash-261017", "deepseek-v4-1-flash-economy-261017", "doubao-seed-evolving"],
    vision: ["doubao-seed-2-1-pro-260915", "doubao-seed-2-1-lite-260915", "doubao-seed-evolving"],
    image: ["doubao-seedream-5-5-261028", "doubao-seedream-5-0-flash-260915", "doubao-seedream-4-0-250828"],
  };

  const activeOpts: ModelOptionsGroup = provider === "volcengine" ? arkOpts : meta.model_options;
  const activeTier =
    provider === "volcengine"
      ? detectTier(arkOpts, arkTextModel, arkVisionModel, arkImageModel)
      : detectTier(meta.model_options, textModel, visionModel, imageModel);

  const applyTier = (tier: QualityTier) => {
    const preset = getTierPreset(activeOpts, tier);
    if (provider === "volcengine") {
      setArkTextModel(preset.text);
      setArkVisionModel(preset.vision);
      setArkImageModel(preset.image);
    } else {
      setTextModel(preset.text);
      setVisionModel(preset.vision);
      setImageModel(preset.image);
    }
    setConcurrency(preset.concurrency);
    setStagger(preset.stagger);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErr("");
    try {
      const updated = await api.updateSettings({
        provider,
        gemini_api_key: apiKey.trim() || undefined,
        gemini_base_url: baseUrl.trim(),
        text_model: textModel,
        vision_model: visionModel,
        image_model: imageModel,
        ark_api_key: arkApiKey.trim() || undefined,
        ark_base_url: arkBaseUrl.trim(),
        ark_text_model: arkTextModel,
        ark_vision_model: arkVisionModel,
        ark_image_model: arkImageModel,
        allow_cross_provider_ocr: allowCrossProviderOcr,
        stagger_seconds: stagger,
        max_concurrency: concurrency,
      });
      setApiKey("");
      setArkApiKey("");
      onSaved(updated);
      onClose();
    } catch (e: any) {
      setErr(e.message || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50/80 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900">模型与 API 配置</h2>
              <p className="text-xs text-slate-500">选择服务商、填入 Key 并挑选档位即可开用</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭设置弹窗"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200/60 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSave} className="scrollbar-thin flex-1 space-y-5 overflow-y-auto p-6">
          {/* Provider Toggle */}
          <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1">
            <button
              type="button"
              onClick={() => setProvider("gemini")}
              className={`rounded-lg py-2 text-xs font-bold transition ${
                provider === "gemini"
                  ? "bg-white text-indigo-700 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Google Gemini
            </button>
            <button
              type="button"
              onClick={() => setProvider("volcengine")}
              className={`rounded-lg py-2 text-xs font-bold transition ${
                provider === "volcengine"
                  ? "bg-white text-indigo-700 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              火山引擎方舟
            </button>
          </div>

          {/* Primary API Key Input */}
          {provider === "volcengine" ? (
            <div>
              <label className="mb-1.5 flex items-center justify-between text-xs font-bold text-slate-700">
                <span className="flex items-center gap-1.5">
                  <KeyRound className="h-3.5 w-3.5 text-indigo-600" />
                  ARK_API_KEY（火山方舟）
                </span>
                {meta.settings.has_ark_api_key ? (
                  <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                    已配置 ({meta.settings.ark_api_key_masked})
                  </span>
                ) : (
                  <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">
                    未配置
                  </span>
                )}
              </label>
              <input
                type="password"
                value={arkApiKey}
                onChange={(e) => setArkApiKey(e.target.value)}
                placeholder={
                  meta.settings.has_ark_api_key
                    ? "留空保持现有 ARK Key 不变，或输入新 Key 覆盖"
                    : "输入火山方舟 ARK_API_KEY"
                }
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/15"
              />
            </div>
          ) : (
            <div>
              <label className="mb-1.5 flex items-center justify-between text-xs font-bold text-slate-700">
                <span className="flex items-center gap-1.5">
                  <KeyRound className="h-3.5 w-3.5 text-indigo-600" />
                  GEMINI_API_KEY
                </span>
                {meta.settings.has_gemini_api_key ? (
                  <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                    已配置 ({meta.settings.api_key_masked})
                  </span>
                ) : (
                  <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">
                    未配置
                  </span>
                )}
              </label>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={
                  meta.settings.has_gemini_api_key
                    ? "留空保持现有 Key 不变，或输入新 Key 覆盖"
                    : "输入 AIza... 开头的 Gemini API Key"
                }
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/15"
              />
            </div>
          )}

          {/* 3-Tier Quality Presets (T1.2) */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-bold text-slate-700">
                <Zap className="h-3.5 w-3.5 text-indigo-600" />
                质量与速度档位
              </span>
              {activeTier === "custom" && (
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
                  当前：自定义
                </span>
              )}
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              {TIER_CARDS.map((card) => {
                const selected = activeTier === card.id;
                return (
                  <button
                    key={card.id}
                    type="button"
                    onClick={() => applyTier(card.id)}
                    className={`rounded-xl border p-3 text-left transition ${
                      selected
                        ? "border-indigo-500 bg-indigo-50/70 ring-1 ring-indigo-500/30"
                        : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span
                        className={`text-xs font-extrabold ${
                          selected ? "text-indigo-900" : "text-slate-800"
                        }`}
                      >
                        {card.title}
                      </span>
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                          selected
                            ? "bg-indigo-600 text-white"
                            : "bg-slate-100 text-slate-500"
                        }`}
                      >
                        {card.badge}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
                      {card.desc}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Collapsible Advanced Parameters */}
          <div className="overflow-hidden rounded-xl border border-slate-200">
            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              className="flex w-full items-center justify-between bg-slate-50/70 px-4 py-2.5 text-xs font-bold text-slate-700 hover:bg-slate-100/70"
            >
              <span>高级参数（模型微调、Base URL 与并发）</span>
              <ChevronDown
                className={`h-4 w-4 text-slate-500 transition-transform ${
                  advancedOpen ? "rotate-180" : ""
                }`}
              />
            </button>

            {advancedOpen && (
              <div className="space-y-4 border-t border-slate-200 bg-white p-4">
                {provider === "volcengine" ? (
                  <>
                    <div>
                      <label className="mb-1.5 flex items-center gap-1.5 text-xs font-bold text-slate-700">
                        <Server className="h-3.5 w-3.5 text-slate-500" />
                        火山方舟 Base URL
                      </label>
                      <input
                        type="text"
                        value={arkBaseUrl}
                        onChange={(e) => setArkBaseUrl(e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/15"
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">大纲 / 拆分 / 蓝图</label>
                        <select
                          value={arkTextModel}
                          onChange={(e) => setArkTextModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {arkOpts.text.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">视觉 OCR / 定位</label>
                        <select
                          value={arkVisionModel}
                          onChange={(e) => setArkVisionModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {arkOpts.vision.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">生图 / 透明插画</label>
                        <select
                          value={arkImageModel}
                          onChange={(e) => setArkImageModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {arkOpts.image.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                    <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={allowCrossProviderOcr}
                        onChange={(e) => setAllowCrossProviderOcr(e.target.checked)}
                        className="accent-indigo-600"
                      />
                      <span>允许在火山方舟 OCR 失败时回退到 Gemini（默认关闭，避免数据跨厂商外发）</span>
                    </label>
                  </>
                ) : (
                  <>
                    <div>
                      <label className="mb-1.5 flex items-center gap-1.5 text-xs font-bold text-slate-700">
                        <Server className="h-3.5 w-3.5 text-slate-500" />
                        自定义 API Base URL（可选，直连官方留空）
                      </label>
                      <input
                        type="text"
                        value={baseUrl}
                        onChange={(e) => setBaseUrl(e.target.value)}
                        placeholder="https://generativelanguage.googleapis.com"
                        className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/15"
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">大纲 / 拆分 / OCR</label>
                        <select
                          value={textModel}
                          onChange={(e) => setTextModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {meta.model_options.text.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">快速视觉定位</label>
                        <select
                          value={visionModel}
                          onChange={(e) => setVisionModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {meta.model_options.vision.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] font-bold text-slate-700">生图 / 硬蒙版修图</label>
                        <select
                          value={imageModel}
                          onChange={(e) => setImageModel(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-800 outline-none focus:border-indigo-500"
                        >
                          {meta.model_options.image.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                  </>
                )}

                <div className="grid grid-cols-2 gap-3 pt-1">
                  <div>
                    <label className="mb-1 block text-[11px] font-bold text-slate-700">
                      批量并发数 ({concurrency})
                    </label>
                    <input
                      type="range"
                      min={1}
                      max={6}
                      value={concurrency}
                      onChange={(e) => setConcurrency(Number(e.target.value))}
                      className="w-full accent-indigo-600"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-bold text-slate-700">
                      错峰发车间隔 ({stagger}s)
                    </label>
                    <input
                      type="range"
                      min={0}
                      max={10}
                      step={0.5}
                      value={stagger}
                      onChange={(e) => setStagger(Number(e.target.value))}
                      className="w-full accent-indigo-600"
                    />
                  </div>
                </div>
              </div>
            )}
          </div>

          {err && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2 text-xs font-medium text-red-700">
              {err}
            </div>
          )}

          <div className="flex items-center justify-end gap-2.5 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-5 py-2 text-sm font-bold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              {saving ? "保存中…" : "保存配置"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
