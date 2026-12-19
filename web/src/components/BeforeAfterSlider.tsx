import React, { useRef, useState } from "react";
import { Columns2 } from "lucide-react";

interface Props {
  beforeUrl: string;
  afterUrl: string;
  beforeLabel?: string;
  afterLabel?: string;
  className?: string;
}

export const BeforeAfterSlider: React.FC<Props> = ({
  beforeUrl,
  afterUrl,
  beforeLabel = "原稿 / 修改前",
  afterLabel = "精修 / 保图后",
  className = "",
}) => {
  const [pct, setPct] = useState(50);
  const [naturalRatio, setNaturalRatio] = useState("16 / 9");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  const updateFromClientX = (clientX: number) => {
    const el = containerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const next = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    setPct(next);
  };

  return (
    <div
      ref={containerRef}
      onPointerDown={(e) => {
        draggingRef.current = true;
        e.currentTarget.setPointerCapture(e.pointerId);
        updateFromClientX(e.clientX);
      }}
      onPointerMove={(e) => {
        if (draggingRef.current) updateFromClientX(e.clientX);
      }}
      onPointerUp={() => {
        draggingRef.current = false;
      }}
      style={{ aspectRatio: naturalRatio }}
      className={`relative max-h-[68vh] w-full cursor-ew-resize select-none overflow-hidden rounded-xl border border-slate-200 bg-slate-900 ${className}`}
    >
      {/* After image (full base) */}
      <img
        src={afterUrl}
        alt={afterLabel}
        onLoad={(e) => {
          const img = e.currentTarget;
          if (img.naturalWidth > 0 && img.naturalHeight > 0) {
            setNaturalRatio(`${img.naturalWidth} / ${img.naturalHeight}`);
          }
        }}
        className="h-full w-full object-contain"
        draggable={false}
      />

      {/* Before image (clipped left side) */}
      <div
        className="pointer-events-none absolute inset-0 overflow-hidden"
        style={{ clipPath: `inset(0 ${100 - pct}% 0 0)` }}
      >
        <img src={beforeUrl} alt={beforeLabel} className="h-full w-full object-contain" draggable={false} />
      </div>

      {/* Labels */}
      <span className="pointer-events-none absolute top-3 left-3 rounded-full bg-slate-900/75 px-2.5 py-1 text-[11px] font-bold text-white backdrop-blur-xs">
        {beforeLabel}
      </span>
      <span className="pointer-events-none absolute top-3 right-3 rounded-full bg-indigo-600/90 px-2.5 py-1 text-[11px] font-bold text-white backdrop-blur-xs">
        {afterLabel}
      </span>

      {/* Divider handle */}
      <div
        className="pointer-events-none absolute inset-y-0 w-0.5 bg-white shadow-[0_0_8px_rgba(0,0,0,0.6)]"
        style={{ left: `${pct}%` }}
      >
        <div className="absolute top-1/2 -left-4 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-indigo-600 text-white shadow-md">
          <Columns2 className="h-4 w-4" />
        </div>
      </div>
    </div>
  );
};
