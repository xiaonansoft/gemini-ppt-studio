import React from "react";
import type { ColorPalette, TemplateLayoutId, TemplateSlideSpec } from "../types";

export const TEMPLATE_LAYOUT_OPTIONS: { id: TemplateLayoutId; label: string }[] = [
  { id: "cover_hero", label: "封面页" },
  { id: "toc_grid", label: "目录页" },
  { id: "section_divider", label: "章节过渡页" },
  { id: "kpi_cards_3", label: "KPI 指标卡" },
  { id: "comparison_table", label: "原生对比表" },
  { id: "process_timeline", label: "流程时间轴" },
  { id: "split_media_text", label: "图文分栏页" },
  { id: "closing_cta", label: "结束致谢页" },
];

function normHex(raw?: string | null, fallback = "#1E3A8A"): string {
  const s = (raw || "").trim().replace(/^#/, "");
  if (s.length === 3 && /^[0-9a-fA-F]{3}$/.test(s)) {
    return `#${s.split("").map((c) => c + c).join("").toUpperCase()}`;
  }
  if (s.length >= 6 && /^[0-9a-fA-F]{6}/.test(s)) {
    return `#${s.slice(0, 6).toUpperCase()}`;
  }
  return fallback;
}

function hexToRgb(hex: string): [number, number, number] {
  const c = normHex(hex).slice(1);
  return [parseInt(c.slice(0, 2), 16), parseInt(c.slice(2, 4), 16), parseInt(c.slice(4, 6), 16)];
}

function lum(hex: string): number {
  const [r, g, b] = hexToRgb(hex);
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

function mix(a: string, b: string, t: number): string {
  const [r1, g1, b1] = hexToRgb(a);
  const [r2, g2, b2] = hexToRgb(b);
  const f = (x: number, y: number) => Math.round(x + (y - x) * Math.max(0, Math.min(1, t)));
  const toH = (v: number) => v.toString(16).padStart(2, "0").toUpperCase();
  return `#${toH(f(r1, r2))}${toH(f(g1, g2))}${toH(f(b1, b2))}`;
}

export function resolveTemplateTokens(palette?: ColorPalette) {
  const main = normHex(palette?.main, "#1E3A8A");
  const bg = normHex(palette?.secondary, "#FFFFFF");
  const accent = normHex(palette?.accent, "#0EA5E9");
  const dark = lum(bg) < 0.38;
  const coverBg = dark ? mix(bg, main, 0.18) : mix(main, "#0F172A", 0.25);
  return {
    dark,
    main,
    accent,
    bg,
    card: dark ? mix(bg, "#FFFFFF", 0.07) : "#F8FAFC",
    cardAlt: dark ? mix(bg, "#FFFFFF", 0.11) : mix(main, "#FFFFFF", 0.92),
    border: dark ? mix(bg, "#FFFFFF", 0.16) : "#E2E8F0",
    ink: dark ? "#F8FAFC" : "#0F172A",
    muted: dark ? "#CBD5E1" : "#475569",
    subtleMain: dark ? mix(bg, main, 0.24) : mix(main, "#FFFFFF", 0.89),
    onMain: lum(main) < 0.62 ? "#FFFFFF" : "#0F172A",
    coverBg,
    onCover: lum(coverBg) < 0.62 ? "#FFFFFF" : "#0F172A",
  };
}

interface RendererProps {
  spec: TemplateSlideSpec;
  palette?: ColorPalette;
  aspectRatio?: string;
  pageNum?: number;
}

export const TemplateSlideRenderer: React.FC<RendererProps> = ({
  spec,
  palette,
  aspectRatio = "16:9",
  pageNum = 1,
}) => {
  const t = resolveTemplateTokens(palette);
  const ratioClass = aspectRatio === "4:3" ? "aspect-[4/3]" : "aspect-video";
  const illusUrl = spec.slots.illustration?.enabled ? spec.slots.illustration?.asset_url : null;

  const Header = () => (
    <div className="mb-3 border-b pb-2" style={{ borderColor: t.border }}>
      <div className="mb-1 flex items-center gap-2">
        <span className="h-1 w-6 rounded-full" style={{ backgroundColor: t.accent }} />
        {spec.header.kicker && (
          <span className="text-[10px] font-bold uppercase tracking-wider" style={{ color: t.accent }}>
            {spec.header.kicker}
          </span>
        )}
      </div>
      <div className="text-lg font-extrabold leading-tight" style={{ color: t.ink }}>
        {spec.header.title}
      </div>
      {spec.header.subtitle && (
        <div className="mt-0.5 text-xs" style={{ color: t.muted }}>
          {spec.header.subtitle}
        </div>
      )}
    </div>
  );

  const Footer = () => (
    <div className="mt-auto flex items-center justify-between pt-2 text-[10px]" style={{ color: t.muted }}>
      <span className="truncate">{spec.footer_note}</span>
      <span className="font-mono font-bold">{String(pageNum).padStart(2, "0")}</span>
    </div>
  );

  if (spec.layout_id === "cover_hero") {
    return (
      <div
        className={`relative flex ${ratioClass} w-full overflow-hidden rounded-xl border border-slate-700/30 p-8 shadow-xl`}
        style={{ backgroundColor: t.coverBg, color: t.onCover }}
      >
        <div className="absolute inset-y-0 left-0 w-2" style={{ backgroundColor: t.accent }} />
        <div className={`flex h-full flex-col justify-center ${illusUrl ? "w-3/5 pr-6" : "w-11/12"}`}>
          <div className="mb-4 h-1.5 w-14 rounded-full" style={{ backgroundColor: t.accent }} />
          <h1 className="text-2xl font-black leading-tight sm:text-3xl">{spec.header.title}</h1>
          {spec.header.subtitle && (
            <p className="mt-3 text-sm opacity-80">{spec.header.subtitle}</p>
          )}
          {spec.slots.meta_line && (
            <p className="mt-8 text-xs opacity-65">{spec.slots.meta_line}</p>
          )}
        </div>
        {illusUrl && (
          <div className="flex w-2/5 items-center justify-center">
            <img src={illusUrl} alt="" className="max-h-full max-w-full rounded-lg object-contain" />
          </div>
        )}
      </div>
    );
  }

  if (spec.layout_id === "section_divider") {
    return (
      <div
        className={`relative flex ${ratioClass} w-full flex-col justify-center overflow-hidden rounded-xl p-10 shadow-xl`}
        style={{ backgroundColor: t.coverBg, color: t.onCover }}
      >
        <div className="absolute inset-y-0 right-0 w-2" style={{ backgroundColor: t.accent }} />
        <div className="text-5xl font-black" style={{ color: t.accent }}>
          {spec.slots.section_num || "01"}
        </div>
        <h2 className="mt-3 text-2xl font-extrabold">{spec.header.title}</h2>
        {spec.header.subtitle && <p className="mt-2 text-sm opacity-80">{spec.header.subtitle}</p>}
      </div>
    );
  }

  if (spec.layout_id === "closing_cta") {
    const items = spec.slots.bullets.slice(0, 3);
    return (
      <div
        className={`relative flex ${ratioClass} w-full flex-col justify-between overflow-hidden rounded-xl p-8 shadow-xl`}
        style={{ backgroundColor: t.coverBg, color: t.onCover }}
      >
        <div className="absolute inset-x-0 bottom-0 h-2" style={{ backgroundColor: t.accent }} />
        <h2 className="text-center text-2xl font-black">{spec.header.title}</h2>
        {items.length > 0 && (
          <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))` }}>
            {items.map((txt, i) => (
              <div
                key={i}
                className="rounded-xl border p-4"
                style={{
                  backgroundColor: mix(t.coverBg, "#FFFFFF", 0.09),
                  borderColor: mix(t.coverBg, "#FFFFFF", 0.2),
                }}
              >
                <div className="text-sm font-black" style={{ color: t.accent }}>
                  0{i + 1}
                </div>
                <p className="mt-1.5 text-xs leading-relaxed opacity-90">{txt}</p>
              </div>
            ))}
          </div>
        )}
        <p className="text-center text-xs opacity-70">{spec.footer_note || spec.header.subtitle}</p>
      </div>
    );
  }

  return (
    <div
      className={`flex ${ratioClass} w-full flex-col overflow-hidden rounded-xl border p-6 shadow-xl`}
      style={{ backgroundColor: t.bg, borderColor: t.border }}
    >
      <Header />

      {spec.layout_id === "toc_grid" && (
        <div className="grid flex-1 grid-cols-2 content-center gap-3">
          {(spec.slots.steps.length > 0
            ? spec.slots.steps
            : spec.slots.bullets.map((b, i) => ({ step: String(i + 1).padStart(2, "0"), title: b, detail: "" }))
          )
            .slice(0, 6)
            .map((it, i) => (
              <div
                key={i}
                className="flex items-center gap-3 rounded-xl border px-3.5 py-2.5"
                style={{ backgroundColor: t.card, borderColor: t.border }}
              >
                <span
                  className="flex h-8 w-9 shrink-0 items-center justify-center rounded-lg text-xs font-black"
                  style={{ backgroundColor: t.main, color: t.onMain }}
                >
                  {it.step || String(i + 1).padStart(2, "0")}
                </span>
                <span className="truncate text-xs font-bold" style={{ color: t.ink }}>
                  {it.title}
                </span>
              </div>
            ))}
        </div>
      )}

      {spec.layout_id === "kpi_cards_3" && (
        <div className="flex flex-1 flex-col gap-3">
          <div
            className="grid flex-1 gap-3"
            style={{
              gridTemplateColumns: `repeat(${Math.max(1, Math.min(4, spec.slots.cards.length || 1))}, minmax(0, 1fr))`,
            }}
          >
            {spec.slots.cards.slice(0, 4).map((c, i) => (
              <div
                key={i}
                className="flex flex-col overflow-hidden rounded-xl border"
                style={{ backgroundColor: t.card, borderColor: t.border }}
              >
                <div className="h-1.5" style={{ backgroundColor: i % 2 === 0 ? t.main : t.accent }} />
                <div className="flex flex-1 flex-col justify-center p-3.5">
                  <div className="text-2xl font-black" style={{ color: t.main }}>
                    {c.metric || `0${i + 1}`}
                  </div>
                  <div className="mt-1 text-xs font-bold" style={{ color: t.ink }}>
                    {c.label}
                  </div>
                  {c.detail && (
                    <p className="mt-1.5 text-[11px] leading-snug" style={{ color: t.muted }}>
                      {c.detail}
                    </p>
                  )}
                </div>
              </div>
            ))}
          </div>
          {spec.slots.callout && (
            <div
              className="rounded-lg px-3 py-2 text-[11px] font-bold"
              style={{ backgroundColor: t.subtleMain, color: t.ink }}
            >
              {spec.slots.callout}
            </div>
          )}
        </div>
      )}

      {spec.layout_id === "comparison_table" && (
        <div className="flex flex-1 flex-col gap-2.5 overflow-hidden">
          <div className="overflow-auto rounded-lg border" style={{ borderColor: t.border }}>
            <table className="w-full border-collapse text-left text-[11px]">
              <thead>
                <tr style={{ backgroundColor: t.main, color: t.onMain }}>
                  {(spec.slots.table.headers || []).map((h, ci) => (
                    <th key={ci} className="px-2.5 py-1.5 font-bold">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(spec.slots.table.rows || []).slice(0, 7).map((row, ri) => (
                  <tr
                    key={ri}
                    style={{
                      backgroundColor: ri % 2 === 0 ? t.card : t.cardAlt,
                      color: t.muted,
                    }}
                  >
                    {(spec.slots.table.headers || []).map((_, ci) => (
                      <td
                        key={ci}
                        className={`px-2.5 py-1.5 ${ci === 0 ? "font-bold" : ""}`}
                        style={{ color: ci === 0 ? t.ink : t.muted }}
                      >
                        {row[ci] ?? ""}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {spec.slots.callout && (
            <div
              className="rounded-lg px-3 py-1.5 text-[11px] font-bold"
              style={{ backgroundColor: t.subtleMain, color: t.ink }}
            >
              {spec.slots.callout}
            </div>
          )}
        </div>
      )}

      {spec.layout_id === "process_timeline" && (
        <div className="flex flex-1 items-center gap-2.5">
          {spec.slots.steps.slice(0, 5).map((st, i) => (
            <div key={i} className="flex flex-1 flex-col items-center gap-2">
              <div
                className="flex h-9 w-9 items-center justify-center rounded-full text-xs font-black"
                style={{
                  backgroundColor: i % 2 === 0 ? t.main : t.accent,
                  color: t.onMain,
                }}
              >
                {st.step || String(i + 1).padStart(2, "0")}
              </div>
              <div
                className="w-full rounded-xl border p-2.5 text-center"
                style={{ backgroundColor: t.card, borderColor: t.border }}
              >
                <div className="text-xs font-bold" style={{ color: t.ink }}>
                  {st.title}
                </div>
                {st.detail && (
                  <p className="mt-1 text-[10px] leading-snug" style={{ color: t.muted }}>
                    {st.detail}
                  </p>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {spec.layout_id === "split_media_text" && (
        <div className={`flex flex-1 gap-4 ${spec.slots.illustration?.placement === "left" ? "flex-row-reverse" : "flex-row"}`}>
          <div className={`flex flex-col justify-center gap-2 ${illusUrl ? "w-[56%]" : "w-full"}`}>
            {(spec.slots.bullets.length > 0 ? spec.slots.bullets : ["请编辑本页要点内容"]).slice(0, 6).map((b, i) => (
              <div
                key={i}
                className="flex items-center gap-2.5 rounded-lg border px-3 py-2"
                style={{ backgroundColor: t.card, borderColor: t.border }}
              >
                <span
                  className="h-5 w-1 shrink-0 rounded-full"
                  style={{ backgroundColor: i % 2 === 0 ? t.main : t.accent }}
                />
                <span className="text-xs" style={{ color: t.ink }}>
                  {b}
                </span>
              </div>
            ))}
          </div>
          {illusUrl && (
            <div
              className="flex w-[44%] items-center justify-center rounded-xl border p-2"
              style={{ backgroundColor: t.card, borderColor: t.border }}
            >
              <img src={illusUrl} alt="" className="max-h-full max-w-full object-contain" />
            </div>
          )}
        </div>
      )}

      <Footer />
    </div>
  );
};

interface EditorProps {
  spec: TemplateSlideSpec;
  onChange: (next: TemplateSlideSpec) => void;
}

export const TemplateSlideEditor: React.FC<EditorProps> = ({ spec, onChange }) => {
  const patchHeader = (patch: Partial<TemplateSlideSpec["header"]>) =>
    onChange({ ...spec, header: { ...spec.header, ...patch } });
  const patchSlots = (patch: Partial<TemplateSlideSpec["slots"]>) =>
    onChange({ ...spec, slots: { ...spec.slots, ...patch } });

  return (
    <div className="space-y-3 text-xs">
      <div>
        <label className="mb-1 block font-bold text-slate-300">版式模板（实时预览 · 0 Token）</label>
        <select
          value={spec.layout_id}
          onChange={(e) => onChange({ ...spec, layout_id: e.target.value as TemplateLayoutId })}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-indigo-500"
        >
          {TEMPLATE_LAYOUT_OPTIONS.map((opt) => (
            <option key={opt.id} value={opt.id}>
              {opt.label} ({opt.id})
            </option>
          ))}
        </select>
      </div>

      <div>
        <label className="mb-1 block font-bold text-slate-300">标题</label>
        <input
          type="text"
          value={spec.header.title}
          onChange={(e) => patchHeader({ title: e.target.value })}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white outline-none focus:border-indigo-500"
        />
      </div>

      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="mb-1 block text-[11px] font-bold text-slate-400">角标 / Kicker</label>
          <input
            type="text"
            value={spec.header.kicker}
            onChange={(e) => patchHeader({ kicker: e.target.value })}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
          />
        </div>
        <div>
          <label className="mb-1 block text-[11px] font-bold text-slate-400">副标题</label>
          <input
            type="text"
            value={spec.header.subtitle}
            onChange={(e) => patchHeader({ subtitle: e.target.value })}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
          />
        </div>
      </div>

      {spec.layout_id === "kpi_cards_3" && (
        <div className="space-y-2">
          <div className="font-bold text-slate-300">指标卡片（{spec.slots.cards.length}）</div>
          {spec.slots.cards.map((c, idx) => (
            <div key={idx} className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/70 p-2">
              <div className="grid grid-cols-2 gap-1.5">
                <input
                  value={c.metric}
                  placeholder="指标数值"
                  onChange={(e) => {
                    const next = [...spec.slots.cards];
                    next[idx] = { ...c, metric: e.target.value };
                    patchSlots({ cards: next });
                  }}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
                <input
                  value={c.label}
                  placeholder="标签"
                  onChange={(e) => {
                    const next = [...spec.slots.cards];
                    next[idx] = { ...c, label: e.target.value };
                    patchSlots({ cards: next });
                  }}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
              </div>
              <input
                value={c.detail}
                placeholder="补充说明"
                onChange={(e) => {
                  const next = [...spec.slots.cards];
                  next[idx] = { ...c, detail: e.target.value };
                  patchSlots({ cards: next });
                }}
                className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
              />
            </div>
          ))}
        </div>
      )}

      {(spec.layout_id === "split_media_text" || spec.layout_id === "closing_cta") && (
        <div>
          <label className="mb-1 block font-bold text-slate-300">要点列表（每行一条）</label>
          <textarea
            rows={5}
            value={spec.slots.bullets.join("\n")}
            onChange={(e) => patchSlots({ bullets: e.target.value.split("\n") })}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-xs text-white outline-none focus:border-indigo-500"
          />
        </div>
      )}

      {(spec.layout_id === "process_timeline" || spec.layout_id === "toc_grid") && (
        <div className="space-y-2">
          <div className="font-bold text-slate-300">节点 / 章节（{spec.slots.steps.length}）</div>
          {spec.slots.steps.map((st, idx) => (
            <div key={idx} className="space-y-1 rounded-lg border border-slate-800 bg-slate-950/70 p-2">
              <div className="grid grid-cols-4 gap-1.5">
                <input
                  value={st.step}
                  onChange={(e) => {
                    const next = [...spec.slots.steps];
                    next[idx] = { ...st, step: e.target.value };
                    patchSlots({ steps: next });
                  }}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
                <input
                  value={st.title}
                  onChange={(e) => {
                    const next = [...spec.slots.steps];
                    next[idx] = { ...st, title: e.target.value };
                    patchSlots({ steps: next });
                  }}
                  className="col-span-3 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
              </div>
              {spec.layout_id === "process_timeline" && (
                <input
                  value={st.detail}
                  placeholder="步骤说明"
                  onChange={(e) => {
                    const next = [...spec.slots.steps];
                    next[idx] = { ...st, detail: e.target.value };
                    patchSlots({ steps: next });
                  }}
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
              )}
            </div>
          ))}
        </div>
      )}

      {spec.layout_id === "comparison_table" && (
        <div className="space-y-2">
          <label className="block font-bold text-slate-300">表头（逗号分隔）</label>
          <input
            value={spec.slots.table.headers.join(", ")}
            onChange={(e) =>
              patchSlots({
                table: {
                  ...spec.slots.table,
                  headers: e.target.value.split(/[,，]/).map((s) => s.trim()),
                },
              })
            }
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
          />
          <label className="block font-bold text-slate-300">数据行（每行一条，逗号分隔）</label>
          <textarea
            rows={4}
            value={spec.slots.table.rows.map((r) => r.join(", ")).join("\n")}
            onChange={(e) =>
              patchSlots({
                table: {
                  ...spec.slots.table,
                  rows: e.target.value
                    .split("\n")
                    .map((ln) => ln.split(/[,，]/).map((s) => s.trim())),
                },
              })
            }
            className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-xs text-white"
          />
        </div>
      )}

      <div>
        <label className="mb-1 block text-[11px] font-bold text-slate-400">脚注 / 来源说明</label>
        <input
          type="text"
          value={spec.footer_note}
          onChange={(e) => onChange({ ...spec, footer_note: e.target.value })}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
        />
      </div>
    </div>
  );
};
