import React, { useEffect, useState } from "react";
import { AlertTriangle, Eye, Layers } from "lucide-react";
import type { EditableLayerBox } from "../types_v2";

const KIND_STYLES: Record<EditableLayerBox["kind"], string> = {
  title: "border-indigo-500 bg-indigo-500/15 text-indigo-900",
  subtitle: "border-sky-500 bg-sky-500/15 text-sky-900",
  body: "border-emerald-500 bg-emerald-500/15 text-emerald-900",
  table: "border-violet-500 bg-violet-500/15 text-violet-900",
  chart: "border-amber-500 bg-amber-500/15 text-amber-900",
  image: "border-pink-500 bg-pink-500/15 text-pink-900",
  badge: "border-slate-500 bg-slate-500/15 text-slate-900",
};

interface Props {
  boxes: EditableLayerBox[];
  slideImageUrl: string;
  cleanBgUrl?: string | null;
  enabled: boolean;
  onToggle: () => void;
}

export const XRayLayerOverlay: React.FC<Props> = ({
  boxes,
  slideImageUrl,
  cleanBgUrl,
  enabled,
  onToggle,
}) => {
  const [showCleanBg, setShowCleanBg] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [naturalRatio, setNaturalRatio] = useState<string>("16 / 9");

  useEffect(() => {
    setShowCleanBg(false);
    setSelectedId(null);
  }, [slideImageUrl]);

  const activeUrl = enabled && showCleanBg && cleanBgUrl ? cleanBgUrl : slideImageUrl;
  const overflowCount = boxes.filter((b) => b.overflow_risk).length;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onToggle}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 font-bold transition ${
              enabled
                ? "bg-indigo-600 text-white"
                : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
            }`}
          >
            <Eye className="h-3.5 w-3.5" />
            {enabled ? "关闭 X 光可编辑层透视" : "开启 X 光可编辑层透视"}
          </button>

          {enabled && cleanBgUrl && (
            <button
              type="button"
              onClick={() => setShowCleanBg((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 font-semibold transition ${
                showCleanBg
                  ? "border-emerald-500 bg-emerald-50 text-emerald-700"
                  : "border-slate-300 bg-white text-slate-600"
              }`}
            >
              <Layers className="h-3.5 w-3.5" />
              {showCleanBg ? "当前显示：抹字无字底图" : "切换查看抹字底图"}
            </button>
          )}
        </div>

        <div className="flex items-center gap-3 text-[11px] text-slate-500">
          <span>识别图层：{boxes.length} 个</span>
          {overflowCount > 0 && (
            <span className="inline-flex items-center gap-1 font-bold text-amber-600">
              <AlertTriangle className="h-3.5 w-3.5" /> {overflowCount} 处潜在溢出风险
            </span>
          )}
        </div>
      </div>

      <div className="flex w-full justify-center overflow-hidden rounded-xl border border-slate-200 bg-slate-900">
        <div className="relative max-h-[68vh] w-full" style={{ aspectRatio: naturalRatio }}>
          <img
            src={activeUrl}
            alt="slide"
            onLoad={(e) => {
              const img = e.currentTarget;
              if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                setNaturalRatio(`${img.naturalWidth} / ${img.naturalHeight}`);
              }
            }}
            className="block h-full w-full object-fill"
          />

          {enabled &&
            boxes.map((box) => {
              const isSel = box.id === selectedId;
              return (
                <div
                  key={box.id}
                  onClick={() => setSelectedId(isSel ? null : box.id)}
                  title={`${box.kind} (${Math.round(box.confidence * 100)}%) ${box.text}`}
                  style={{
                    left: `${box.x / 10}%`,
                    top: `${box.y / 10}%`,
                    width: `${box.w / 10}%`,
                    height: `${box.h / 10}%`,
                  }}
                  className={`absolute cursor-pointer border-2 transition ${
                    box.overflow_risk
                      ? "border-red-500 bg-red-500/20"
                      : KIND_STYLES[box.kind] || KIND_STYLES.body
                  } ${isSel ? "z-20 ring-2 ring-white" : "z-10"}`}
                >
                  <span className="absolute -top-4 left-0 rounded bg-slate-900/85 px-1 text-[9px] font-bold text-white">
                    {box.kind}
                    {box.font_size_pt ? ` ${box.font_size_pt}pt` : ""}
                    {box.overflow_risk ? " ⚠溢出" : ""}
                  </span>
                </div>
              );
            })}
        </div>
      </div>
    </div>
  );
};
