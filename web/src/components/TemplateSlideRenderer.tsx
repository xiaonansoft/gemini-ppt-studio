import React, { useEffect, useRef, useState } from "react";
import type {
  ColorPalette,
  DiagramKind,
  SlideCard,
  TemplateArchLayer,
  TemplateLayoutId,
  TemplateScreenshotItem,
  TemplateSlideSpec,
} from "../types";
import {
  DIAGRAM_OPTIONS,
  ensureDiagramSpecFromTemplate,
  inferDiagramSpec,
  renderDiagramBodySvg,
} from "../utils/diagramSvg";

export const TEMPLATE_LAYOUT_OPTIONS: { id: TemplateLayoutId; label: string }[] = [
  { id: "cover_hero", label: "封面页" },
  { id: "toc_grid", label: "目录页" },
  { id: "section_divider", label: "章节过渡页" },
  { id: "kpi_cards_3", label: "KPI 指标卡" },
  { id: "comparison_table", label: "原生对比表" },
  { id: "process_timeline", label: "流程时间轴" },
  { id: "architecture_stack", label: "多层总体架构图" },
  { id: "smart_diagram", label: "咨询关系图表 (8类矢量)" },
  { id: "screenshot_showcase", label: "真实截图样机页" },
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

// ---------------------------------------------------------------------------
// Zero-Token Client-Side Inference & 80/20 Hero Classifier (mirrors Python)
// ---------------------------------------------------------------------------

const MD_SEP_RE = /^\s*\|?[\s:\-|]+\|?\s*$/;
const BULLET_PREFIX_RE = /^\s*(?:[-*•·]+|\d+[.)、])\s*/;
const METRIC_RE = /([+\-<>≤≥~]?\s*\d+(?:\.\d+)?\s*(?:%|倍|万|亿|元|s|ms|分钟|小时|天|个月|年|路|类|项|GB|TB|kW|吨|x|X))/;

function parseMdTable(content: string): { headers: string[]; rows: string[][] } | null {
  const lines = (content || "")
    .split("\n")
    .map((ln) => ln.trim())
    .filter((ln) => ln.startsWith("|") && ln.endsWith("|"));
  if (lines.length < 2) return null;
  const rawRows = lines.map((ln) =>
    ln
      .replace(/^\||\|$/g, "")
      .split("|")
      .map((c) => c.trim().replace(/\*\*/g, ""))
  );
  const dataRows = rawRows.filter(
    (r, i) => !(i === 1 && r.every((c) => /^[:\-\s]+$/.test(c || "-")))
  );
  if (dataRows.length < 2) return null;
  const headers = dataRows[0];
  if (!headers.length) return null;
  const rows = dataRows.slice(1).map((r) => {
    const padded = [...r];
    while (padded.length < headers.length) padded.push("");
    return padded.slice(0, headers.length);
  });
  return { headers, rows };
}

function cleanBullets(content: string): string[] {
  const out: string[] = [];
  for (const raw of (content || "").split("\n")) {
    const s = raw.trim();
    if (!s || (s.startsWith("|") && s.endsWith("|")) || MD_SEP_RE.test(s)) continue;
    const cleaned = s.replace(BULLET_PREFIX_RE, "").replace(/\*\*/g, "").trim();
    if (cleaned) out.push(cleaned);
  }
  return out;
}

function bulletsToArchLayers(bullets: string[]): TemplateArchLayer[] {
  const slice = bullets.slice(0, 6);
  return slice.map((b, idx) => {
    const m = b.match(/^([^：:|｜]+)[：:|｜]\s*(.+)$/);
    const rawName = m ? m[1].trim() : `第 ${idx + 1} 层`;
    const rawMods = m ? m[2].trim() : b.trim();
    const mods = rawMods
      .split(/\s*(?:\+|、|，|,|\/|；|;|·)\s*/)
      .map((x) => x.trim())
      .filter(Boolean);
    return {
      badge: `L${slice.length - idx}`,
      name: rawName.slice(0, 14),
      modules: (mods.length ? mods : [rawMods.slice(0, 24)]).slice(0, 6),
    };
  });
}

export function isVisualHeroPage(page: SlideCard, pageIndex = 0): boolean {
  if (page.type === "image") return true;
  const role = page.page_role || (pageIndex === 0 ? "封面页" : "正文页");
  if (role === "封面页") return true;
  if (page.render_mode === "raster_editable" || page.render_mode === "hybrid_layered") {
    return true;
  }
  const transPrompt = (page.layer_plan?.transparent_asset_prompt || "").trim();
  if (
    page.render_mode === "auto" &&
    page.layer_plan?.recommended_mode === "hybrid_layered" &&
    transPrompt.length > 0
  ) {
    return true;
  }
  return false;
}

export function inferClientTemplateSpec(
  slide: SlideCard,
  pageIndex = 0,
  overrideTitle?: string,
  overrideContent?: string
): TemplateSlideSpec {
  if (
    slide.template_spec &&
    overrideTitle === undefined &&
    overrideContent === undefined
  ) {
    return slide.template_spec;
  }
  if (slide.template_spec) {
    return {
      ...slide.template_spec,
      header: {
        ...slide.template_spec.header,
        title: (overrideTitle ?? slide.title) || slide.template_spec.header.title,
      },
    };
  }

  const role = (slide.page_role || (pageIndex === 0 ? "封面页" : "正文页")).trim();
  const title = ((overrideTitle ?? slide.title) || "").replace(/\*\*/g, "").trim() || `第 ${pageIndex + 1} 页`;
  const content = ((overrideContent ?? slide.content) || "").trim();
  const bullets = cleanBullets(content);
  const table = parseMdTable(content);

  const assetUrls = (slide.asset_urls || []).filter(Boolean);
  const extractedUrls = (slide.extracted_assets || [])
    .filter((a) => a.enabled !== false && a.cropped_url)
    .map((a) => ({ url: a.cropped_url!, label: a.label || a.type_label }));
  const firstAssetUrl = assetUrls[0] || extractedUrls[0]?.url || null;
  const transPrompt = slide.layer_plan?.transparent_asset_prompt || "";

  const baseSlots: TemplateSlideSpec["slots"] = {
    cards: [],
    bullets: [],
    table: { headers: [], rows: [] },
    steps: [],
    layers: [],
    side_pillars: [],
    screenshots: [],
    illustration: {
      enabled: false,
      prompt: transPrompt,
      placement: slide.layer_plan?.illustration_placement === "left" ? "left" : "right",
      asset_url: firstAssetUrl,
    },
    meta_line: "",
    section_num: "01",
    callout: "",
  };

  if (role === "封面页") {
    return {
      layout_id: "cover_hero",
      theme_id: "default",
      header: { kicker: "", title, subtitle: bullets[0] || "" },
      slots: {
        ...baseSlots,
        meta_line: bullets.length > 1 ? bullets.slice(1, 3).join(" ｜ ") : "",
        illustration: { ...baseSlots.illustration, enabled: Boolean(firstAssetUrl) },
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  if (role === "目录页") {
    return {
      layout_id: "toc_grid",
      theme_id: "default",
      header: { kicker: "CONTENTS", title: title || "目录", subtitle: "" },
      slots: {
        ...baseSlots,
        steps: bullets.slice(0, 6).map((b, i) => ({
          step: String(i + 1).padStart(2, "0"),
          title: b,
          detail: "",
        })),
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  if (role === "章节过渡页") {
    const m = title.match(/([0-9]{1,2}|[一二三四五六七八九十])/);
    let secNum = m ? m[1] : String(pageIndex + 1).padStart(2, "0");
    if (/^\d+$/.test(secNum)) secNum = secNum.padStart(2, "0");
    return {
      layout_id: "section_divider",
      theme_id: "default",
      header: { kicker: "CHAPTER", title, subtitle: bullets[0] || "" },
      slots: { ...baseSlots, section_num: secNum },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  if (role === "结束页") {
    return {
      layout_id: "closing_cta",
      theme_id: "default",
      header: { kicker: "NEXT STEPS", title, subtitle: bullets.length === 1 ? bullets[0] : "" },
      slots: { ...baseSlots, bullets: bullets.slice(0, 4) },
      footer_note: "感谢聆听 · 敬请指正",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  // Architecture Stack check
  const combinedHdr = `${title}\n${slide.custom_prompt || ""}`;
  const hasArchTitle = /总体架构|技术架构|系统架构|分层架构|平台架构|功能架构|[三四五六]层(?:协同|架构|体系)|云边端/.test(
    combinedHdr
  );
  const layerLineHits = bullets.filter((b) =>
    /^(?:L\d+\s*)?[\u4e00-\u9fa5A-Za-z0-9\-]{1,10}层\s*[：:|｜]/.test(b)
  ).length;

  if (!assetUrls.length && !extractedUrls.length) {
    if (
      table &&
      hasArchTitle &&
      table.headers[0] &&
      /层|架构|level|layer/i.test(table.headers[0]) &&
      table.rows.length >= 3 &&
      table.rows.length <= 6
    ) {
      const layers: TemplateArchLayer[] = table.rows.map((row, ri) => {
        const lname = (row[0] || "").trim() || `层级 ${ri + 1}`;
        const rest = row.slice(1).filter(Boolean).join(" + ");
        const mods = rest
          .split(/\s*(?:\+|、|，|,|；|;)\s*/)
          .map((x) => x.trim())
          .filter(Boolean);
        return {
          badge: `L${table.rows.length - ri}`,
          name: lname.slice(0, 14),
          modules: (mods.length ? mods : [rest.slice(0, 28) || lname]).slice(0, 6),
        };
      });
      return {
        layout_id: "architecture_stack",
        theme_id: "default",
        header: { kicker: "ARCHITECTURE", title, subtitle: "" },
        slots: { ...baseSlots, layers, callout: bullets[0] || "" },
        footer_note: "",
        speaker_notes: slide.speaker_notes || "",
      };
    }

    if (!table && (layerLineHits >= 3 || (hasArchTitle && bullets.length >= 3))) {
      const pillars: string[] = [];
      const coreBullets: string[] = [];
      let callout = "";
      for (const b of bullets) {
        if (/^(?:纵贯|贯穿|侧边保障|保障体系)\s*[：:]/.test(b)) {
          const rhs = b.split(/[：:]\s*/)[1] || "";
          pillars.push(
            ...rhs
              .split(/[、，,+＋/；;]/)
              .map((x) => x.trim().slice(0, 16))
              .filter(Boolean)
          );
        } else if (/^(?:总结|贯通|闭环|核心逻辑|说明)\s*[：:]/.test(b) && coreBullets.length >= 3) {
          callout = b;
        } else {
          coreBullets.push(b);
        }
      }
      if (coreBullets.length >= 3) {
        return {
          layout_id: "architecture_stack",
          theme_id: "default",
          header: { kicker: "ARCHITECTURE", title, subtitle: "" },
          slots: {
            ...baseSlots,
            layers: bulletsToArchLayers(coreBullets),
            side_pillars: pillars.slice(0, 2),
            callout,
          },
          footer_note: "",
          speaker_notes: slide.speaker_notes || "",
        };
      }
    }
  }

  if (table) {
    return {
      layout_id: "comparison_table",
      theme_id: "default",
      header: { kicker: "对比分析", title, subtitle: "" },
      slots: { ...baseSlots, table, callout: bullets[0] || "" },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  // Screenshot Showcase check
  const isUiIntent =
    /界面展示|平台展示|系统截图|界面截图|大屏展示|监控平台|软件界面|看板展示|工作台展示|样机|UI\s*展示|dashboard/i.test(
      combinedHdr
    );
  if (
    assetUrls.length >= 2 ||
    (isUiIntent && (assetUrls.length > 0 || extractedUrls.length > 0 || !transPrompt))
  ) {
    const screenshots: TemplateScreenshotItem[] = assetUrls.length
      ? assetUrls.slice(0, 4).map((u, i) => ({ caption: `画面 ${i + 1}`, asset_url: u }))
      : extractedUrls.slice(0, 4).map((e) => ({ caption: e.label.slice(0, 16), asset_url: e.url }));
    return {
      layout_id: "screenshot_showcase",
      theme_id: "default",
      header: { kicker: "SYSTEM SHOWCASE", title, subtitle: "" },
      slots: {
        ...baseSlots,
        screenshots,
        bullets: bullets.length ? bullets.slice(0, 4) : ["核心业务实时可视化与闭环追踪"],
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  if (firstAssetUrl || slide.layer_plan?.recommended_mode === "hybrid_layered") {
    return {
      layout_id: "split_media_text",
      theme_id: "default",
      header: { kicker: "方案解读", title, subtitle: "" },
      slots: {
        ...baseSlots,
        bullets: bullets.length ? bullets.slice(0, 5) : content ? [content] : [],
        illustration: { ...baseSlots.illustration, enabled: Boolean(firstAssetUrl) },
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  // Parametric Consulting Relationship Diagrams (8 vector families)
  const diagHit = inferDiagramSpec(title, slide.custom_prompt || "", bullets);
  if (diagHit) {
    const diagMeta = DIAGRAM_OPTIONS.find((d) => d.id === diagHit.kind);
    return {
      layout_id: "smart_diagram",
      theme_id: "default",
      header: { kicker: diagMeta ? `${diagMeta.badge}模型` : "核心机制", title, subtitle: "" },
      slots: {
        ...baseSlots,
        diagram: diagHit,
        bullets: bullets.slice(0, 6),
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  if (/流程|步骤|路径|路线|阶段|里程碑|时间轴|roadmap|timeline/i.test(title) && bullets.length >= 3) {
    return {
      layout_id: "process_timeline",
      theme_id: "default",
      header: { kicker: "实施路径", title, subtitle: "" },
      slots: {
        ...baseSlots,
        steps: bullets.slice(0, 5).map((b, i) => {
          const parts = b.split(/[：:]\s*/);
          return {
            step: String(i + 1).padStart(2, "0"),
            title: (parts[0] || "").trim().slice(0, 18),
            detail: parts.slice(1).join("：").trim(),
          };
        }),
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  const metricHits = bullets.filter((b) => METRIC_RE.test(b)).length;
  if (bullets.length >= 2 && bullets.length <= 4 && metricHits >= 1) {
    return {
      layout_id: "kpi_cards_3",
      theme_id: "default",
      header: { kicker: "核心要点", title, subtitle: "" },
      slots: {
        ...baseSlots,
        cards: bullets.slice(0, 4).map((b, idx) => {
          const parts = b.split(/[：:]\s*/);
          const m = b.match(METRIC_RE);
          if (m) {
            return {
              metric: m[1].trim(),
              label: parts.length > 1 && parts[0].trim().length <= 14 ? parts[0].trim() : `核心指标 ${idx + 1}`,
              detail: parts.length > 1 ? parts.slice(1).join("：").trim() : b,
            };
          }
          return {
            metric: `0${idx + 1}`,
            label: (parts[0] || b).trim().slice(0, 14),
            detail: parts.length > 1 ? parts.slice(1).join("：").trim() : b,
          };
        }),
      },
      footer_note: "",
      speaker_notes: slide.speaker_notes || "",
    };
  }

  return {
    layout_id: "split_media_text",
    theme_id: "default",
    header: { kicker: "核心观点", title, subtitle: "" },
    slots: {
      ...baseSlots,
      bullets: bullets.length ? bullets.slice(0, 6) : content ? [content] : [],
    },
    footer_note: "",
    speaker_notes: slide.speaker_notes || "",
  };
}

// ---------------------------------------------------------------------------
// Live Scaled Thumbnail Wrapper for DeckWorkspace Storyboard (0-Token Preview)
// ---------------------------------------------------------------------------

interface ThumbProps {
  spec: TemplateSlideSpec;
  palette?: ColorPalette;
  aspectRatio?: string;
  pageNum?: number;
  onClick?: () => void;
}

export const TemplateSlideThumb: React.FC<ThumbProps> = ({
  spec,
  palette,
  aspectRatio = "16:9",
  pageNum = 1,
  onClick,
}) => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(0.36);
  const baseW = 800;
  const baseH = aspectRatio === "4:3" ? 600 : 450;

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth;
      if (w > 20) setScale(w / baseW);
    };
    update();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(update);
      ro.observe(el);
      return () => ro.disconnect();
    }
  }, [baseW]);

  return (
    <div
      ref={wrapRef}
      onClick={onClick}
      className="relative h-full w-full cursor-pointer overflow-hidden select-none"
    >
      <div
        style={{
          width: `${baseW}px`,
          height: `${baseH}px`,
          transform: `scale(${scale})`,
          transformOrigin: "top left",
          pointerEvents: "none",
        }}
      >
        <TemplateSlideRenderer
          spec={spec}
          palette={palette}
          aspectRatio={aspectRatio}
          pageNum={pageNum}
        />
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Main Full-Size Renderer
// ---------------------------------------------------------------------------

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
      <div className="truncate text-lg font-extrabold leading-tight" style={{ color: t.ink }}>
        {spec.header.title}
      </div>
      {spec.header.subtitle && (
        <div className="mt-0.5 truncate text-xs" style={{ color: t.muted }}>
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

  const archLayers =
    spec.slots.layers && spec.slots.layers.length > 0
      ? spec.slots.layers.slice(0, 6)
      : bulletsToArchLayers(spec.slots.bullets.length ? spec.slots.bullets : ["核心业务层：应用模块 A + 应用模块 B"]);
  const archPillars = (spec.slots.side_pillars || []).filter((p) => p.trim()).slice(0, 2);

  const shotUrls = (spec.slots.screenshots || [])
    .map((s) => s.asset_url)
    .filter((u): u is string => Boolean(u))
    .slice(0, 4);
  if (shotUrls.length === 0 && illusUrl) shotUrls.push(illusUrl);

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

      {spec.layout_id === "architecture_stack" && (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
          <div className="flex min-h-0 flex-1 gap-2">
            <div className="flex min-w-0 flex-1 flex-col justify-between gap-1.5">
              {archLayers.map((ly, li) => {
                const mods = ly.modules.filter((m) => m.trim()).slice(0, 6);
                return (
                  <div key={li} className="flex min-h-0 flex-1 items-stretch gap-2">
                    <div
                      className="flex w-36 shrink-0 items-center justify-center rounded-lg px-2 text-center text-[11px] font-extrabold"
                      style={{
                        backgroundColor: li % 2 === 0 ? t.main : mix(t.main, t.accent, 0.45),
                        color: t.onMain,
                      }}
                    >
                      <span className="truncate">
                        {ly.badge ? `${ly.badge} · ` : ""}
                        {ly.name}
                      </span>
                    </div>
                    <div
                      className="grid min-w-0 flex-1 items-center gap-1.5 rounded-lg border px-2 py-1"
                      style={{
                        backgroundColor: t.card,
                        borderColor: t.border,
                        gridTemplateColumns: `repeat(${Math.max(1, mods.length)}, minmax(0, 1fr))`,
                      }}
                    >
                      {(mods.length ? mods : [ly.name]).map((mod, mi) => (
                        <div
                          key={mi}
                          className="truncate rounded-md border px-2 py-1 text-center text-[10px] font-bold"
                          style={{
                            backgroundColor: t.dark ? t.cardAlt : "#FFFFFF",
                            borderColor: t.border,
                            color: t.ink,
                          }}
                        >
                          {mod}
                        </div>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>

            {archPillars.map((pil, pi) => (
              <div
                key={pi}
                className="flex w-10 shrink-0 items-center justify-center rounded-lg border px-1 text-center text-[10px] font-extrabold leading-tight"
                style={{
                  backgroundColor: t.subtleMain,
                  borderColor: t.accent,
                  color: t.dark ? t.ink : t.main,
                  writingMode: "vertical-rl",
                }}
              >
                {pil}
              </div>
            ))}
          </div>

          {spec.slots.callout && (
            <div
              className="truncate rounded-lg px-3 py-1 text-[10px] font-bold"
              style={{ backgroundColor: t.subtleMain, color: t.ink }}
            >
              {spec.slots.callout}
            </div>
          )}
        </div>
      )}

      {spec.layout_id === "smart_diagram" && (
        <div className="flex min-h-0 flex-1 flex-col justify-between gap-2">
          <div
            className="min-h-0 flex-1 overflow-hidden"
            dangerouslySetInnerHTML={{
              __html: renderDiagramBodySvg(ensureDiagramSpecFromTemplate(spec), palette),
            }}
          />
          {spec.slots.callout && (
            <div
              className="truncate rounded-lg px-3 py-1 text-[10px] font-bold"
              style={{ backgroundColor: t.subtleMain, color: t.ink }}
            >
              {spec.slots.callout}
            </div>
          )}
        </div>
      )}

      {spec.layout_id === "screenshot_showcase" && (
        <div className="flex min-h-0 flex-1 gap-3.5">
          {/* Sleek Browser / Command-Screen Chrome Mockup */}
          <div className="flex w-[61%] flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900">
            <div className="flex items-center gap-1.5 bg-slate-800 px-3 py-1.5">
              <span className="h-2 w-2 rounded-full bg-red-500" />
              <span className="h-2 w-2 rounded-full bg-amber-400" />
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              <span className="ml-2 truncate text-[9px] font-bold uppercase tracking-wider text-slate-400">
                {spec.header.kicker || "LIVE SYSTEM INTERFACE"}
              </span>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center p-2">
              {shotUrls.length === 1 ? (
                <img
                  src={shotUrls[0]}
                  alt=""
                  className="max-h-full max-w-full rounded object-contain"
                />
              ) : shotUrls.length > 1 ? (
                <div
                  className={`grid h-full w-full gap-1.5 ${
                    shotUrls.length === 2 ? "grid-cols-2" : "grid-cols-2 grid-rows-2"
                  }`}
                >
                  {shotUrls.map((u, si) => (
                    <div
                      key={si}
                      className="flex items-center justify-center overflow-hidden rounded bg-slate-800 p-1"
                    >
                      <img src={u} alt="" className="max-h-full max-w-full object-contain" />
                    </div>
                  ))}
                </div>
              ) : (
                <div className="flex h-full w-full flex-col items-center justify-center rounded-lg border border-dashed border-slate-700 px-4 text-center text-[11px] font-semibold text-slate-400">
                  <span>真实系统界面 / 监控大屏样机槽位</span>
                  <span className="mt-1 text-[10px] font-normal text-slate-500">
                    点击卡片「配图」上传截图后 100% 原分辨率直嵌
                  </span>
                </div>
              )}
            </div>
          </div>

          {/* Right Highlight Callouts */}
          <div className="flex flex-1 flex-col justify-center gap-2">
            {(spec.slots.bullets.length
              ? spec.slots.bullets
              : ["核心业务数据实时可视化与闭环追踪"]
            )
              .slice(0, 4)
              .map((b, hi) => (
                <div
                  key={hi}
                  className="flex items-center gap-2.5 rounded-lg border px-3 py-2"
                  style={{ backgroundColor: t.card, borderColor: t.border }}
                >
                  <span
                    className="h-5 w-1 shrink-0 rounded-full"
                    style={{ backgroundColor: hi === 0 ? t.accent : t.main }}
                  />
                  <span className="line-clamp-2 text-[11px] leading-snug" style={{ color: t.ink }}>
                    {b}
                  </span>
                </div>
              ))}
          </div>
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
          onChange={(e) => {
            const nextLayout = e.target.value as TemplateLayoutId;
            if (nextLayout === "smart_diagram") {
              const hydrated = ensureDiagramSpecFromTemplate(spec);
              onChange({
                ...spec,
                layout_id: nextLayout,
                slots: { ...spec.slots, diagram: hydrated },
              });
            } else {
              onChange({ ...spec, layout_id: nextLayout });
            }
          }}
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

      {spec.layout_id === "smart_diagram" && (() => {
        const diag = ensureDiagramSpecFromTemplate(spec);
        const setDiag = (nextDiag: typeof diag) => patchSlots({ diagram: nextDiag });
        return (
          <div className="space-y-2.5">
            <div>
              <label className="mb-1.5 block font-bold text-slate-300">
                一键切换关系图模型（8 类 100% 原生 PPT 矢量图形）
              </label>
              <div className="grid grid-cols-2 gap-1.5">
                {DIAGRAM_OPTIONS.map((opt) => {
                  const active = diag.kind === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => setDiag(ensureDiagramSpecFromTemplate(spec, opt.id as DiagramKind))}
                      className={`rounded-lg border px-2.5 py-1.5 text-left transition ${
                        active
                          ? "border-indigo-400 bg-indigo-600/30 text-white"
                          : "border-slate-800 bg-slate-950/70 text-slate-300 hover:border-slate-600"
                      }`}
                    >
                      <div className="text-[11px] font-bold">{opt.name}</div>
                      <div className="truncate text-[10px] text-slate-400">{opt.desc}</div>
                    </button>
                  );
                })}
              </div>
            </div>

            {diag.kind === "quadrant_2x2" ? (
              <div className="grid grid-cols-2 gap-1.5">
                <input
                  value={diag.y_axis_top}
                  onChange={(e) => setDiag({ ...diag, y_axis_top: e.target.value })}
                  placeholder="Y轴顶：高业务价值"
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                />
                <input
                  value={diag.y_axis_bottom}
                  onChange={(e) => setDiag({ ...diag, y_axis_bottom: e.target.value })}
                  placeholder="Y轴底：常规稳态"
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                />
                <input
                  value={diag.x_axis_left}
                  onChange={(e) => setDiag({ ...diag, x_axis_left: e.target.value })}
                  placeholder="X轴左：基础投入"
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                />
                <input
                  value={diag.x_axis_right}
                  onChange={(e) => setDiag({ ...diag, x_axis_right: e.target.value })}
                  placeholder="X轴右：高战略协同"
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                />
              </div>
            ) : (
              (diag.kind === "cycle_loop" ||
                diag.kind === "hub_orbit" ||
                diag.kind === "venn_synergy" ||
                diag.kind === "tree_decomposition") && (
                <div className="grid grid-cols-2 gap-1.5">
                  <div>
                    <label className="mb-1 block text-[11px] font-bold text-slate-400">中心 / 总纲标题</label>
                    <input
                      value={diag.center_title}
                      onChange={(e) => setDiag({ ...diag, center_title: e.target.value })}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-bold text-slate-400">中心副标题</label>
                    <input
                      value={diag.center_subtitle}
                      onChange={(e) => setDiag({ ...diag, center_subtitle: e.target.value })}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                    />
                  </div>
                </div>
              )
            )}

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-bold text-slate-300">图表节点（{diag.nodes.length}）</span>
                {diag.kind !== "quadrant_2x2" && diag.nodes.length < (diag.kind === "venn_synergy" ? 3 : 6) && (
                  <button
                    type="button"
                    onClick={() =>
                      setDiag({
                        ...diag,
                        nodes: [
                          ...diag.nodes,
                          {
                            badge: String(diag.nodes.length + 1).padStart(2, "0"),
                            title: `新增节点 ${diag.nodes.length + 1}`,
                            detail: "",
                            metric: "",
                          },
                        ],
                      })
                    }
                    className="rounded bg-indigo-600/30 px-2 py-0.5 text-[11px] font-bold text-indigo-300 hover:bg-indigo-600/50"
                  >
                    + 新增节点
                  </button>
                )}
              </div>
              {diag.nodes.map((nd, idx) => (
                <div key={idx} className="space-y-1 rounded-lg border border-slate-800 bg-slate-950/70 p-2">
                  <div className="flex items-center gap-1.5">
                    <input
                      value={nd.badge}
                      placeholder="编号"
                      onChange={(e) => {
                        const next = [...diag.nodes];
                        next[idx] = { ...nd, badge: e.target.value };
                        setDiag({ ...diag, nodes: next });
                      }}
                      className="w-14 rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-xs text-white"
                    />
                    <input
                      value={nd.title}
                      placeholder="节点名称"
                      onChange={(e) => {
                        const next = [...diag.nodes];
                        next[idx] = { ...nd, title: e.target.value };
                        setDiag({ ...diag, nodes: next });
                      }}
                      className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                    />
                    <input
                      value={nd.metric}
                      placeholder="指标(可选)"
                      onChange={(e) => {
                        const next = [...diag.nodes];
                        next[idx] = { ...nd, metric: e.target.value };
                        setDiag({ ...diag, nodes: next });
                      }}
                      className="w-20 rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-xs text-white"
                    />
                    {diag.kind !== "quadrant_2x2" && diag.nodes.length > (diag.kind === "venn_synergy" ? 2 : 3) && (
                      <button
                        type="button"
                        onClick={() =>
                          setDiag({
                            ...diag,
                            nodes: diag.nodes.filter((_, i) => i !== idx),
                          })
                        }
                        className="rounded px-1.5 py-0.5 text-[11px] text-rose-400 hover:bg-rose-950"
                        title="删除节点"
                      >
                        ×
                      </button>
                    )}
                  </div>
                  <input
                    value={nd.detail}
                    placeholder="节点说明文案"
                    onChange={(e) => {
                      const next = [...diag.nodes];
                      next[idx] = { ...nd, detail: e.target.value };
                      setDiag({ ...diag, nodes: next });
                    }}
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                  />
                </div>
              ))}
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-bold text-slate-400">底部总结结论条（可选）</label>
              <input
                type="text"
                value={spec.slots.callout}
                onChange={(e) => patchSlots({ callout: e.target.value })}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
              />
            </div>
          </div>
        );
      })()}

      {spec.layout_id === "architecture_stack" && (
        <div className="space-y-2">
          <label className="block font-bold text-slate-300">
            架构分层（每行一层，格式：<code className="text-indigo-300">层名：模块1 + 模块2 + 模块3</code>）
          </label>
          <textarea
            rows={5}
            value={(spec.slots.layers || [])
              .map((ly) => `${ly.name}：${ly.modules.join(" + ")}`)
              .join("\n")}
            onChange={(e) => {
              const lines = e.target.value.split("\n").filter((ln) => ln.trim());
              patchSlots({ layers: bulletsToArchLayers(lines) });
            }}
            placeholder={"认知决策层：多模态研判 + 工单编排 + 知识库\n数字底座层：三维孪生 + 视频融合 + 实时数仓\n立体感知层：无人机 + 轮式机器人 + 定点摄像机"}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-xs text-white outline-none focus:border-indigo-500"
          />
          <div>
            <label className="mb-1 block text-[11px] font-bold text-slate-400">
              右侧纵贯保障柱（可选，逗号分隔，最多 2 条）
            </label>
            <input
              type="text"
              value={(spec.slots.side_pillars || []).join("，")}
              onChange={(e) =>
                patchSlots({
                  side_pillars: e.target.value
                    .split(/[,，]/)
                    .map((x) => x.trim())
                    .filter(Boolean)
                    .slice(0, 2),
                })
              }
              placeholder="例如：安全合规体系，标准运维保障"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-bold text-slate-400">底部贯通结论条（可选）</label>
            <input
              type="text"
              value={spec.slots.callout}
              onChange={(e) => patchSlots({ callout: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white outline-none"
            />
          </div>
        </div>
      )}

      {(spec.layout_id === "split_media_text" ||
        spec.layout_id === "closing_cta" ||
        spec.layout_id === "screenshot_showcase") && (
        <div>
          <label className="mb-1 block font-bold text-slate-300">
            {spec.layout_id === "screenshot_showcase" ? "右侧界面亮点标注（每行一条）" : "要点列表（每行一条）"}
          </label>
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
