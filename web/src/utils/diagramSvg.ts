import type { ColorPalette, DiagramKind, DiagramNode, DiagramSpec, TemplateSlideSpec } from "../types";

export const DIAGRAM_OPTIONS: {
  id: DiagramKind;
  name: string;
  badge: string;
  desc: string;
}[] = [
  { id: "cycle_loop", name: "环形闭环飞轮", badge: "闭环", desc: "PDCA / 感知-研判-处置闭环" },
  { id: "hub_orbit", name: "中心辐射中枢", badge: "中枢", desc: "一脑多端 / 核心底座赋能" },
  { id: "quadrant_2x2", name: "2×2 战略四象限", badge: "象限", desc: "SWOT / 优先级矩阵定位" },
  { id: "pyramid_tiers", name: "分层金字塔", badge: "金字塔", desc: "顶层设计到底座层级递进" },
  { id: "funnel_stages", name: "阶梯转化漏斗", badge: "漏斗", desc: "层层筛选 / 降噪收敛 / 转化率" },
  { id: "chevron_flow", name: "燕尾箭头工序流", badge: "工序流", desc: "端到端链路 / N 步法交付" },
  { id: "venn_synergy", name: "维恩交集协同", badge: "交集", desc: "三位一体 / 双轮驱动融合" },
  { id: "tree_decomposition", name: "逻辑树目标拆解", badge: "逻辑树", desc: "总纲拆解三大抓手 / 四大支柱" },
];

function xmlEsc(raw: string): string {
  return (raw || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function normHex(raw?: string | null, fallback = "#1E3A8A"): string {
  const s = (raw || "").trim().replace(/^#/, "");
  if (s.length === 3 && /^[0-9a-fA-F]{3}$/.test(s)) {
    return `#${s
      .split("")
      .map((c) => c + c)
      .join("")
      .toUpperCase()}`;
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

function diagramTokens(palette?: ColorPalette) {
  const main = normHex(palette?.main, "#1E3A8A");
  const bg = normHex(palette?.secondary, "#FFFFFF");
  const accent = normHex(palette?.accent, "#0EA5E9");
  const dark = lum(bg) < 0.38;
  return {
    dark,
    main,
    accent,
    bg,
    card: dark ? mix(bg, "#FFFFFF", 0.08) : "#F8FAFC",
    cardAlt: dark ? mix(bg, "#FFFFFF", 0.13) : "#FFFFFF",
    border: dark ? mix(bg, "#FFFFFF", 0.19) : "#CBD5E1",
    ink: dark ? "#F8FAFC" : "#0F172A",
    muted: dark ? "#CBD5E1" : "#475569",
    tintMain: dark ? mix(bg, main, 0.28) : mix(main, "#FFFFFF", 0.88),
    tintAccent: dark ? mix(bg, accent, 0.26) : mix(accent, "#FFFFFF", 0.88),
    onMain: lum(main) < 0.62 ? "#FFFFFF" : "#0F172A",
    onAccent: lum(accent) < 0.62 ? "#FFFFFF" : "#0F172A",
  };
}

function wrapCjkLines(text: string, maxUnits: number, maxLines = 2): string[] {
  const s = (text || "").trim().replace(/\s+/g, " ");
  if (!s) return [];
  const cap = Math.max(4, maxUnits);
  const lines: string[] = [];
  let cur = "";
  let curU = 0;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    const w = ch.charCodeAt(0) > 127 ? 1.0 : 0.56;
    if (cur && curU + w > cap) {
      if (lines.length === maxLines - 1) {
        const remain = s.slice(i).trim();
        lines.push(remain ? `${cur.slice(0, Math.max(1, cur.length - 1))}…` : cur);
        return lines;
      }
      lines.push(cur.trimEnd());
      cur = ch.trimStart();
      curU = cur ? w : 0;
    } else {
      cur += ch;
      curU += w;
    }
  }
  if (cur) lines.push(cur);
  return lines.slice(0, maxLines);
}

function svgMultilineText(
  x: number,
  y: number,
  lines: string[],
  opts: {
    fontSize?: number;
    fill?: string;
    fontWeight?: string;
    anchor?: "start" | "middle" | "end";
    lineHeight?: number;
  } = {}
): string {
  const clean = lines.filter((l) => l.trim());
  if (!clean.length) return "";
  const fs = opts.fontSize ?? 22;
  const fill = opts.fill ?? "#0F172A";
  const fw = opts.fontWeight ?? "400";
  const anchor = opts.anchor ?? "start";
  const lh = opts.lineHeight ?? 1.38;
  if (clean.length === 1) {
    return `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" font-size="${fs.toFixed(1)}" font-weight="${fw}" fill="${fill}" text-anchor="${anchor}">${xmlEsc(clean[0])}</text>`;
  }
  const dy = fs * lh;
  const tspans = clean
    .map((ln, i) =>
      i === 0
        ? `<tspan x="${x.toFixed(1)}" y="${y.toFixed(1)}">${xmlEsc(ln)}</tspan>`
        : `<tspan x="${x.toFixed(1)}" dy="${dy.toFixed(1)}">${xmlEsc(ln)}</tspan>`
    )
    .join("");
  return `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" font-size="${fs.toFixed(1)}" font-weight="${fw}" fill="${fill}" text-anchor="${anchor}">${tspans}</text>`;
}

function arrowHead(tipX: number, tipY: number, angleRad: number, size: number, fill: string): string {
  const bx = tipX - Math.cos(angleRad) * size;
  const by = tipY - Math.sin(angleRad) * size;
  const px = -Math.sin(angleRad) * (size * 0.56);
  const py = Math.cos(angleRad) * (size * 0.56);
  return `<polygon points="${tipX.toFixed(1)},${tipY.toFixed(1)} ${(bx + px).toFixed(1)},${(by + py).toFixed(1)} ${(bx - px).toFixed(1)},${(by - py).toFixed(1)}" fill="${fill}" />`;
}

// ---------------------------------------------------------------------------
// Deterministic Zero-Token Router (mirrors `ppt_engine/diagram_svg.py`)
// ---------------------------------------------------------------------------

const METRIC_RE = /([+\-<>≤≥~]?\s*\d+(?:\.\d+)?\s*(?:%|倍|万|亿|元|秒|ms|分钟|小时|天|个月|年|路|台|套|类|项))/;

const DIAGRAM_PATTERNS: [DiagramKind, RegExp][] = [
  ["quadrant_2x2", /四象限|象限图|2x2|2×2|SWOT|波士顿矩阵|优先级矩阵|价值[×xX与]复杂度/i],
  ["funnel_stages", /漏斗|转化率|层层筛选|逐级过滤|逐层收敛|告警收敛|降噪漏斗|线索转化/i],
  ["pyramid_tiers", /金字塔|顶层设计|塔尖|马斯洛|层级金字塔|从底座到顶层/i],
  ["venn_synergy", /维恩|交集|三位一体|双轮驱动|铁三角|三者融合|多方协同共振|深度交融/i],
  ["cycle_loop", /闭环|飞轮|循环|PDCA|周而复始|自进化|自迭代|持续进化|螺旋上升/i],
  ["hub_orbit", /中枢|一中心|一核多|中心辐射|一脑多端|底座赋能|统一调度|星型拓扑|多端协同|生态全景/i],
  ["chevron_flow", /燕尾|chevron|工序流|端到端流程|全链路流程|[三四五六]步法|[三四五]步走|流水线/i],
  ["tree_decomposition", /逻辑树|鱼骨|根因拆解|目标拆解|指标分解|体系拆解|[三四五]大抓手|[三四五]大支柱|举措分解/i],
];

export function detectDiagramKind(title: string, customPrompt: string, bullets: string[]): DiagramKind | null {
  if (bullets.length < 2) return null;
  const headerBlob = `${title}\n${customPrompt}`;
  const fullBlob = `${headerBlob}\n${bullets.slice(0, 6).join("\n")}`;
  for (const [kind, pat] of DIAGRAM_PATTERNS) {
    if (pat.test(headerBlob)) return kind;
  }
  const arrowHits = bullets.filter((b) => b.includes("→") || b.includes("->")).length;
  if (/闭环|飞轮|循环/.test(fullBlob)) return "cycle_loop";
  for (const [kind, pat] of DIAGRAM_PATTERNS) {
    if (pat.test(fullBlob)) return kind;
  }
  if (arrowHits >= 2 && bullets.length >= 3) return "chevron_flow";
  return null;
}

function parseBulletToNode(raw: string, idx: number): DiagramNode {
  const cleaned = (raw || "")
    .trim()
    .replace(/^\s*(?:[-*•·]+|\d+[.)、]|【[^】]{1,8}】)\s*/, "")
    .replace(/\*\*/g, "")
    .trim();
  const mMetric = cleaned.match(METRIC_RE);
  const metric = mMetric ? mMetric[1].trim() : "";
  const parts = cleaned.split(/\s*[：:|｜—]+\s*/);
  let title = "";
  let detail = "";
  if (parts.length >= 2 && parts[0].length >= 1 && parts[0].length <= 18) {
    title = parts[0].trim();
    detail = parts.slice(1).join("：").trim();
  } else {
    const sub = cleaned.split(/[，,；;]\s*/);
    if (sub.length >= 2 && sub[0].length <= 16) {
      title = sub[0].trim();
      detail = sub.slice(1).join("，").trim();
    } else {
      title = cleaned.slice(0, 15);
      detail = cleaned.length > 15 ? cleaned.slice(15).trim() : "";
    }
  }
  return {
    badge: String(idx + 1).padStart(2, "0"),
    title: title || `核心节点 ${idx + 1}`,
    detail,
    metric,
  };
}

export function populateDiagramSpec(
  kind: DiagramKind,
  title: string,
  bullets: string[],
  customPrompt = ""
): DiagramSpec {
  const maxMap: Record<DiagramKind, number> = {
    quadrant_2x2: 4,
    venn_synergy: 3,
    pyramid_tiers: 5,
    funnel_stages: 5,
    tree_decomposition: 5,
    cycle_loop: 6,
    hub_orbit: 6,
    chevron_flow: 6,
  };
  const minNodes = kind === "quadrant_2x2" ? 4 : kind === "venn_synergy" ? 2 : 3;

  let coreLines: string[] = [];
  let explicitCenter = "";
  for (const b of bullets) {
    if (/^(?:中心|中枢|核心目标|交集核心|飞轮核心)\s*[：:]/.test(b)) {
      explicitCenter = b.split(/[：:]\s*/)[1]?.trim().slice(0, 14) || "";
    } else {
      coreLines.push(b);
    }
  }
  if (coreLines.length <= 2) {
    for (const b of coreLines) {
      const steps = b
        .split(/\s*(?:→|->|⇒|➔)\s*/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (steps.length >= 3) {
        coreLines = steps;
        break;
      }
    }
  }

  const nodes = coreLines.slice(0, maxMap[kind]).map((b, i) => parseBulletToNode(b, i));
  while (nodes.length < minNodes) {
    const idx = nodes.length;
    nodes.push({
      badge: String(idx + 1).padStart(2, "0"),
      title: `关键要素 ${idx + 1}`,
      detail: "在右侧编辑区补充节点说明",
      metric: "",
    });
  }

  const cleanTitle = (title || "").replace(/\*\*/g, "").trim();
  const head = cleanTitle.split(/[：:——｜|，,]/)[0]?.trim() || "";
  const defaults: Partial<Record<DiagramKind, [string, string]>> = {
    cycle_loop: ["智能闭环", "持续自进化"],
    hub_orbit: ["核心中枢", "统一调度赋能"],
    venn_synergy: ["协同价值", "深度融合"],
    tree_decomposition: ["核心总目标", "体系化拆解"],
  };
  const [defT, defSub] = defaults[kind] || ["核心体系", ""];
  const centerTitle = explicitCenter || (head.length >= 2 && head.length <= 10 ? head : defT);
  const centerSubtitle = head.length > 10 ? head.slice(0, 12) : defSub;

  const spec: DiagramSpec = {
    kind,
    center_title: centerTitle,
    center_subtitle: centerSubtitle,
    x_axis_left: "基础投入",
    x_axis_right: "高战略协同",
    y_axis_bottom: "常规稳态",
    y_axis_top: "高业务价值",
    nodes,
  };
  if (kind === "quadrant_2x2" && /SWOT/i.test(`${title} ${customPrompt}`)) {
    const swot = ["S · 优势", "W · 劣势", "O · 机会", "T · 威胁"];
    spec.nodes.slice(0, 4).forEach((nd, i) => {
      nd.badge = swot[i];
    });
    spec.x_axis_left = "内部要素";
    spec.x_axis_right = "外部环境";
    spec.y_axis_bottom = "风险挑战";
    spec.y_axis_top = "正向驱动";
  }
  return spec;
}

export function inferDiagramSpec(
  title: string,
  customPrompt: string,
  bullets: string[]
): DiagramSpec | null {
  const kind = detectDiagramKind(title, customPrompt, bullets);
  if (!kind) return null;
  return populateDiagramSpec(kind, title, bullets, customPrompt);
}

export function ensureDiagramSpecFromTemplate(
  spec: TemplateSlideSpec,
  overrideKind?: DiagramKind
): DiagramSpec {
  const cur = spec.slots.diagram;
  const kind = overrideKind || cur?.kind || "cycle_loop";
  if (cur && cur.nodes && cur.nodes.length > 0) {
    if (!overrideKind || overrideKind === cur.kind) return cur;
    const minN = kind === "quadrant_2x2" ? 4 : kind === "venn_synergy" ? 2 : 3;
    const maxN = kind === "quadrant_2x2" ? 4 : kind === "venn_synergy" ? 3 : 6;
    const cloned = cur.nodes.slice(0, maxN).map((n) => ({ ...n }));
    while (cloned.length < minN) {
      const idx = cloned.length;
      cloned.push({
        badge: String(idx + 1).padStart(2, "0"),
        title: `关键要素 ${idx + 1}`,
        detail: "补充该节点说明",
        metric: "",
      });
    }
    return { ...cur, kind, nodes: cloned };
  }

  let lines = [...(spec.slots.bullets || [])].filter(Boolean);
  if (!lines.length && spec.slots.cards?.length) {
    lines = spec.slots.cards.map((c) => `${c.label || c.metric}：${c.detail}`.replace(/^[：:]+|[：:]+$/g, ""));
  }
  if (!lines.length && spec.slots.steps?.length) {
    lines = spec.slots.steps.map((s) => `${s.title}：${s.detail}`.replace(/^[：:]+|[：:]+$/g, ""));
  }
  if (!lines.length && spec.slots.layers?.length) {
    lines = spec.slots.layers.map((ly) => `${ly.name}：${ly.modules.join(" + ")}`);
  }
  return populateDiagramSpec(kind, spec.header.title, lines);
}

// ---------------------------------------------------------------------------
// Pure SVG Vector Renderer (1728 x 700 viewBox)
// ---------------------------------------------------------------------------

export function renderDiagramBodySvg(spec: DiagramSpec, palette?: ColorPalette): string {
  const t = diagramTokens(palette);
  const vx = 0;
  const vy = 0;
  const vw = 1728;
  const vh = 700;
  const els: string[] = [];

  if (spec.kind === "cycle_loop") {
    const nodes = spec.nodes.slice(0, 6);
    const n = Math.max(3, nodes.length);
    const cx = vx + vw * 0.5;
    const cy = vy + vh * 0.5;
    const ringR = Math.min(vw * 0.175, vh * 0.34);
    const coreR = ringR * 0.52;
    const nodeR = 34;

    els.push(`<circle cx="${cx}" cy="${cy}" r="${(ringR + 22).toFixed(1)}" fill="${t.tintMain}" fill-opacity="0.38" />`);
    els.push(`<circle cx="${cx}" cy="${cy}" r="${ringR.toFixed(1)}" fill="none" stroke="${t.main}" stroke-width="4" stroke-dasharray="12 8" stroke-opacity="0.55" />`);
    els.push(`<circle cx="${cx}" cy="${cy}" r="${coreR.toFixed(1)}" fill="${t.main}" stroke="${t.accent}" stroke-width="4" />`);

    const ctLines = wrapCjkLines(spec.center_title || "核心闭环", 6.5, 2);
    els.push(
      svgMultilineText(cx, cy - (ctLines.length > 1 ? 10 : -7) - (spec.center_subtitle ? 10 : 0), ctLines, {
        fontSize: 24,
        fill: t.onMain,
        fontWeight: "700",
        anchor: "middle",
      })
    );
    if (spec.center_subtitle) {
      els.push(
        svgMultilineText(cx, cy + coreR * 0.46, wrapCjkLines(spec.center_subtitle, 8, 1), {
          fontSize: 15,
          fill: t.onMain,
          fontWeight: "600",
          anchor: "middle",
        })
      );
    }

    const cardW = Math.min(460, vw * 0.275);
    const cardH = Math.min(132, (vh - 36) / Math.max(2.2, Math.ceil(n / 2) + 0.25));
    for (let i = 0; i < n; i++) {
      const nd = nodes[i] || { badge: String(i + 1).padStart(2, "0"), title: `阶段 ${i + 1}`, detail: "", metric: "" };
      const ang = -Math.PI / 2 + (2 * Math.PI * i) / n;
      const midAng = ang + Math.PI / n;
      els.push(arrowHead(cx + ringR * Math.cos(midAng), cy + ringR * Math.sin(midAng), midAng + Math.PI / 2, 18, t.accent));

      const nx = cx + ringR * Math.cos(ang);
      const ny = cy + ringR * Math.sin(ang);
      const col = i % 2 === 0 ? t.main : t.accent;
      const onCol = i % 2 === 0 ? t.onMain : t.onAccent;
      const isRight = Math.cos(ang) >= -0.05;
      const cardX = isRight ? vx + vw - cardW - 16 : vx + 16;
      const cardY = Math.max(vy + 8, Math.min(vy + vh - cardH - 8, ny - cardH * 0.5));
      const anchorX = isRight ? cardX : cardX + cardW;
      const edgeX = nx + (isRight ? nodeR + 4 : -(nodeR + 4));

      els.push(`<line x1="${edgeX.toFixed(1)}" y1="${ny.toFixed(1)}" x2="${anchorX.toFixed(1)}" y2="${(cardY + cardH * 0.5).toFixed(1)}" stroke="${col}" stroke-width="2.5" stroke-dasharray="6 5" />`);
      els.push(`<circle cx="${nx.toFixed(1)}" cy="${ny.toFixed(1)}" r="${nodeR}" fill="${col}" stroke="${t.cardAlt}" stroke-width="4" />`);
      els.push(`<text x="${nx.toFixed(1)}" y="${(ny + 7).toFixed(1)}" font-size="20" font-weight="700" fill="${onCol}" text-anchor="middle">${xmlEsc((nd.badge || String(i + 1).padStart(2, "0")).slice(0, 4))}</text>`);

      els.push(`<rect x="${cardX.toFixed(1)}" y="${cardY.toFixed(1)}" width="${cardW.toFixed(1)}" height="${cardH.toFixed(1)}" rx="16" fill="${t.card}" stroke="${t.border}" stroke-width="2" />`);
      els.push(`<rect x="${cardX.toFixed(1)}" y="${(cardY + 18).toFixed(1)}" width="8" height="${(cardH - 36).toFixed(1)}" rx="4" fill="${col}" />`);
      const tStr = nd.metric && !nd.title.includes(nd.metric) ? `${nd.title} (${nd.metric})` : nd.title;
      els.push(svgMultilineText(cardX + 26, cardY + 40, wrapCjkLines(tStr, (cardW - 44) / 23, 1), { fontSize: 22, fill: t.ink, fontWeight: "700" }));
      if (nd.detail) {
        els.push(svgMultilineText(cardX + 26, cardY + 74, wrapCjkLines(nd.detail, (cardW - 44) / 18, 2), { fontSize: 17, fill: t.muted }));
      }
    }
  } else if (spec.kind === "hub_orbit") {
    const nodes = spec.nodes.slice(0, 6);
    const n = Math.max(3, nodes.length);
    const cx = vx + vw * 0.5;
    const cy = vy + vh * 0.5;
    const leftNodes = nodes.slice(0, Math.ceil(n / 2));
    const rightNodes = nodes.slice(Math.ceil(n / 2));
    const hubW = Math.min(330, vw * 0.21);
    const hubH = Math.min(220, vh * 0.34);
    const hx = cx - hubW / 2;
    const hy = cy - hubH / 2;
    const cardW = Math.min(510, vw * 0.305);

    els.push(`<circle cx="${cx}" cy="${cy}" r="${(Math.min(vw, vh) * 0.33).toFixed(1)}" fill="${t.tintMain}" fill-opacity="0.30" />`);
    els.push(`<circle cx="${cx}" cy="${cy}" r="${(Math.min(vw, vh) * 0.25).toFixed(1)}" fill="none" stroke="${t.accent}" stroke-width="2.5" stroke-dasharray="8 8" stroke-opacity="0.55" />`);

    const drawCol = (colNodes: DiagramNode[], isRight: boolean, offsetIdx: number) => {
      const cnt = Math.max(1, colNodes.length);
      const gap = 24;
      const cardH = Math.min(156, (vh - gap * (cnt + 1)) / cnt);
      const totalH = cnt * cardH + (cnt - 1) * gap;
      const startY = vy + (vh - totalH) / 2;
      const cardX = isRight ? vx + vw - cardW - 18 : vx + 18;
      colNodes.forEach((nd, idxC) => {
        const gIdx = offsetIdx + idxC;
        const cyCard = startY + idxC * (cardH + gap);
        const midY = cyCard + cardH / 2;
        const col = gIdx % 2 === 0 ? t.main : t.accent;
        const onCol = gIdx % 2 === 0 ? t.onMain : t.onAccent;
        const hubAnchorX = isRight ? hx + hubW : hx;
        const cardAnchorX = isRight ? cardX : cardX + cardW;
        els.push(`<line x1="${hubAnchorX.toFixed(1)}" y1="${cy.toFixed(1)}" x2="${cardAnchorX.toFixed(1)}" y2="${midY.toFixed(1)}" stroke="${col}" stroke-width="3" />`);
        els.push(`<circle cx="${cardAnchorX.toFixed(1)}" cy="${midY.toFixed(1)}" r="8" fill="${col}" />`);
        els.push(`<rect x="${cardX.toFixed(1)}" y="${cyCard.toFixed(1)}" width="${cardW.toFixed(1)}" height="${cardH.toFixed(1)}" rx="16" fill="${t.card}" stroke="${t.border}" stroke-width="2" />`);
        els.push(`<rect x="${(cardX + 20).toFixed(1)}" y="${(cyCard + 20).toFixed(1)}" width="60" height="32" rx="10" fill="${col}" />`);
        els.push(`<text x="${(cardX + 50).toFixed(1)}" y="${(cyCard + 42).toFixed(1)}" font-size="16" font-weight="700" fill="${onCol}" text-anchor="middle">${xmlEsc((nd.badge || `0${gIdx + 1}`).slice(0, 4))}</text>`);
        els.push(svgMultilineText(cardX + 94, cyCard + 44, wrapCjkLines(nd.title, (cardW - 114) / 23, 1), { fontSize: 22, fill: t.ink, fontWeight: "700" }));
        if (nd.detail) {
          els.push(svgMultilineText(cardX + 22, cyCard + 82, wrapCjkLines(nd.detail, (cardW - 44) / 17.5, 2), { fontSize: 17, fill: t.muted }));
        }
      });
    };
    drawCol(leftNodes, false, 0);
    drawCol(rightNodes, true, leftNodes.length);

    els.push(`<rect x="${hx.toFixed(1)}" y="${hy.toFixed(1)}" width="${hubW.toFixed(1)}" height="${hubH.toFixed(1)}" rx="28" fill="${t.main}" stroke="${t.accent}" stroke-width="5" />`);
    els.push(`<rect x="${(cx - 64).toFixed(1)}" y="${(hy + 22).toFixed(1)}" width="128" height="28" rx="14" fill="${t.accent}" />`);
    els.push(`<text x="${cx}" y="${(hy + 41).toFixed(1)}" font-size="14" font-weight="700" fill="${t.onAccent}" text-anchor="middle">CORE HUB</text>`);
    els.push(svgMultilineText(cx, cy + 4, wrapCjkLines(spec.center_title || "核心调度中枢", 9, 2), { fontSize: 28, fill: t.onMain, fontWeight: "700", anchor: "middle" }));
    if (spec.center_subtitle) {
      els.push(svgMultilineText(cx, hy + hubH - 28, wrapCjkLines(spec.center_subtitle, 13, 1), { fontSize: 16, fill: t.onMain, anchor: "middle" }));
    }
  } else if (spec.kind === "quadrant_2x2") {
    const padX = 120;
    const padY = 48;
    const gx = vx + padX;
    const gy = vy + padY;
    const gw = vw - padX * 2;
    const gh = vh - padY * 2;
    const cx = gx + gw / 2;
    const cy = gy + gh / 2;
    const gap = 28;
    const qw = (gw - gap * 2) / 2;
    const qh = (gh - gap * 2) / 2;
    const quadPos: [number, number][] = [
      [cx + gap, gy],
      [gx, gy],
      [gx, cy + gap],
      [cx + gap, cy + gap],
    ];
    for (let qi = 0; qi < 4; qi++) {
      const [qx, qy] = quadPos[qi];
      const nd = spec.nodes[qi] || { badge: `Q${qi + 1}`, title: `象限 ${qi + 1}`, detail: "", metric: "" };
      const isPrime = qi === 0;
      const bgFill = isPrime ? t.tintAccent : qi === 1 ? t.tintMain : t.card;
      const bCol = isPrime ? t.accent : qi === 1 || qi === 3 ? t.main : t.border;
      const pillCol = isPrime ? t.accent : t.main;
      const onPill = isPrime ? t.onAccent : t.onMain;
      els.push(`<rect x="${qx.toFixed(1)}" y="${qy.toFixed(1)}" width="${qw.toFixed(1)}" height="${qh.toFixed(1)}" rx="20" fill="${bgFill}" stroke="${bCol}" stroke-width="${isPrime ? 3 : 2}" />`);
      els.push(`<rect x="${(qx + 24).toFixed(1)}" y="${(qy + 22).toFixed(1)}" width="108" height="34" rx="10" fill="${pillCol}" />`);
      els.push(`<text x="${(qx + 78).toFixed(1)}" y="${(qy + 45).toFixed(1)}" font-size="16" font-weight="700" fill="${onPill}" text-anchor="middle">${xmlEsc((nd.badge || `Q${qi + 1}`).slice(0, 7))}</text>`);
      els.push(svgMultilineText(qx + 148, qy + 47, wrapCjkLines(nd.title, (qw - 172) / 24, 1), { fontSize: 24, fill: t.ink, fontWeight: "700" }));
      if (nd.detail) {
        els.push(svgMultilineText(qx + 26, qy + 96, wrapCjkLines(nd.detail, (qw - 52) / 19, 3), { fontSize: 18.5, fill: t.muted }));
      }
    }
    els.push(`<line x1="${gx - 28}" y1="${cy}" x2="${gx + gw + 28}" y2="${cy}" stroke="${t.main}" stroke-width="4" />`);
    els.push(arrowHead(gx + gw + 36, cy, 0, 18, t.main));
    els.push(`<line x1="${cx}" y1="${gy + gh + 22}" x2="${cx}" y2="${gy - 22}" stroke="${t.main}" stroke-width="4" />`);
    els.push(arrowHead(cx, gy - 30, -Math.PI / 2, 18, t.main));
    els.push(`<text x="${cx}" y="${vy + 22}" font-size="18" font-weight="700" fill="${t.main}" text-anchor="middle">▲ ${xmlEsc(spec.y_axis_top)}</text>`);
    els.push(`<text x="${cx}" y="${vy + vh - 6}" font-size="17" font-weight="600" fill="${t.muted}" text-anchor="middle">${xmlEsc(spec.y_axis_bottom)}</text>`);
    els.push(`<text x="${vx + 8}" y="${cy + 6}" font-size="17" font-weight="600" fill="${t.muted}">${xmlEsc(spec.x_axis_left)}</text>`);
    els.push(`<text x="${vx + vw - 8}" y="${cy + 6}" font-size="18" font-weight="700" fill="${t.main}" text-anchor="end">${xmlEsc(spec.x_axis_right)} ▶</text>`);
  } else if (spec.kind === "pyramid_tiers" || spec.kind === "funnel_stages") {
    const isFunnel = spec.kind === "funnel_stages";
    const nodes = spec.nodes.slice(0, 5);
    const n = Math.max(3, nodes.length);
    const shapeCx = vx + vw * 0.3;
    const maxW = vw * 0.44;
    const minW = vw * 0.14;
    const topY = vy + 24;
    const availH = vh - 48;
    const gap = 12;
    const tierH = (availH - gap * (n - 1)) / n;
    const cardX = vx + vw * 0.57;
    const cardW = vw * 0.41;

    for (let i = 0; i < n; i++) {
      const nd = nodes[i] || { badge: `0${i + 1}`, title: `层级 ${i + 1}`, detail: "", metric: "" };
      const y0 = topY + i * (tierH + gap);
      const y1 = y0 + tierH;
      const wTop = isFunnel ? maxW - (maxW - minW) * (i / n) : i === 0 ? minW * 0.45 : minW + (maxW - minW) * (i / n);
      const wBot = isFunnel ? maxW - (maxW - minW) * ((i + 1) / n) : minW + (maxW - minW) * ((i + 1) / n);
      const pts = `${(shapeCx - wTop / 2).toFixed(1)},${y0.toFixed(1)} ${(shapeCx + wTop / 2).toFixed(1)},${y0.toFixed(1)} ${(shapeCx + wBot / 2).toFixed(1)},${y1.toFixed(1)} ${(shapeCx - wBot / 2).toFixed(1)},${y1.toFixed(1)}`;
      const blend = i / Math.max(1, n - 1);
      const tierCol = mix(t.accent, t.main, isFunnel ? 1 - blend * 0.75 : blend);
      const onTier = lum(tierCol) < 0.62 ? "#FFFFFF" : "#0F172A";

      els.push(`<polygon points="${pts}" fill="${tierCol}" />`);
      const midY = (y0 + y1) / 2;
      const shortLbl = isFunnel && nd.metric ? nd.metric : nd.title.length <= 8 ? nd.title : `L${i + 1} ${nd.title.slice(0, 5)}`;
      els.push(`<text x="${shapeCx.toFixed(1)}" y="${(midY + 8).toFixed(1)}" font-size="22" font-weight="700" fill="${onTier}" text-anchor="middle">${xmlEsc(shortLbl)}</text>`);

      const rightEdgeX = shapeCx + (wTop + wBot) / 4 + 8;
      els.push(`<line x1="${rightEdgeX.toFixed(1)}" y1="${midY.toFixed(1)}" x2="${(cardX - 8).toFixed(1)}" y2="${midY.toFixed(1)}" stroke="${tierCol}" stroke-width="2.5" stroke-dasharray="6 4" />`);
      els.push(`<circle cx="${(cardX - 8).toFixed(1)}" cy="${midY.toFixed(1)}" r="6" fill="${tierCol}" />`);

      const ch = Math.max(72, tierH);
      els.push(`<rect x="${cardX.toFixed(1)}" y="${y0.toFixed(1)}" width="${cardW.toFixed(1)}" height="${ch.toFixed(1)}" rx="14" fill="${t.card}" stroke="${t.border}" stroke-width="2" />`);
      els.push(`<rect x="${cardX.toFixed(1)}" y="${(y0 + 14).toFixed(1)}" width="8" height="${(ch - 28).toFixed(1)}" rx="4" fill="${tierCol}" />`);
      let hdr = `${nd.badge || `0${i + 1}`} · ${nd.title}`;
      if (nd.metric && !hdr.includes(nd.metric)) hdr = `${hdr}（${nd.metric}）`;
      if (nd.detail && ch >= 96) {
        els.push(svgMultilineText(cardX + 26, y0 + 36, wrapCjkLines(hdr, (cardW - 44) / 22, 1), { fontSize: 21, fill: t.ink, fontWeight: "700" }));
        els.push(svgMultilineText(cardX + 26, y0 + 68, wrapCjkLines(nd.detail, (cardW - 44) / 17.5, 2), { fontSize: 17, fill: t.muted }));
      } else {
        const combined = nd.detail ? `${hdr}：${nd.detail}` : hdr;
        els.push(svgMultilineText(cardX + 26, midY + 7, wrapCjkLines(combined, (cardW - 44) / 19.5, 1), { fontSize: 19, fill: t.ink, fontWeight: "700" }));
      }
    }
  } else if (spec.kind === "chevron_flow") {
    const nodes = spec.nodes.slice(0, 6);
    const n = Math.max(3, nodes.length);
    const gap = 16;
    const tip = 26;
    const stepW = (vw - gap * (n - 1)) / n;
    const chevY = vy + 22;
    const chevH = 128;
    const cardY = chevY + chevH + 26;
    const cardH = Math.max(220, vh - chevH - 76);

    for (let i = 0; i < n; i++) {
      const nd = nodes[i] || { badge: `0${i + 1}`, title: `工序 ${i + 1}`, detail: "", metric: "" };
      const x0 = vx + i * (stepW + gap);
      const x1 = x0 + stepW;
      const ym = chevY + chevH / 2;
      const pts: [number, number][] =
        i === 0
          ? [
              [x0, chevY],
              [x1 - tip, chevY],
              [x1, ym],
              [x1 - tip, chevY + chevH],
              [x0, chevY + chevH],
            ]
          : [
              [x0 - tip * 0.45, chevY],
              [x1 - tip, chevY],
              [x1, ym],
              [x1 - tip, chevY + chevH],
              [x0 - tip * 0.45, chevY + chevH],
              [x0 + tip * 0.55, ym],
            ];
      const col = mix(t.main, t.accent, (i / Math.max(1, n - 1)) * 0.65);
      const onCol = lum(col) < 0.62 ? "#FFFFFF" : "#0F172A";
      els.push(`<polygon points="${pts.map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`).join(" ")}" fill="${col}" />`);
      const txCenter = (x0 + x1 - tip * 0.3) / 2;
      els.push(`<text x="${txCenter.toFixed(1)}" y="${chevY + 42}" font-size="15" font-weight="700" fill="${onCol}" text-anchor="middle">STEP ${xmlEsc((nd.badge || String(i + 1).padStart(2, "0")).slice(0, 4))}</text>`);
      els.push(svgMultilineText(txCenter, chevY + 84, wrapCjkLines(nd.title, (stepW - tip - 24) / 23, 1), { fontSize: 22, fill: onCol, fontWeight: "700", anchor: "middle" }));

      els.push(`<rect x="${x0.toFixed(1)}" y="${cardY.toFixed(1)}" width="${(stepW - tip * 0.4).toFixed(1)}" height="${cardH.toFixed(1)}" rx="16" fill="${t.card}" stroke="${t.border}" stroke-width="2" />`);
      els.push(`<rect x="${(x0 + 20).toFixed(1)}" y="${(cardY + 20).toFixed(1)}" width="52" height="6" rx="3" fill="${col}" />`);
      if (nd.metric) {
        els.push(`<text x="${(x0 + 22).toFixed(1)}" y="${cardY + 66}" font-size="26" font-weight="700" fill="${col}">${xmlEsc(nd.metric.slice(0, 12))}</text>`);
      }
      const detailY = cardY + (nd.metric ? 108 : 62);
      els.push(
        svgMultilineText(x0 + 22, detailY, wrapCjkLines(nd.detail || `${nd.title}核心动作与交付标准`, (stepW - tip * 0.4 - 44) / 18.5, 5), {
          fontSize: 18,
          fill: t.muted,
          lineHeight: 1.45,
        })
      );
    }
  } else if (spec.kind === "venn_synergy") {
    const nodes = spec.nodes.slice(0, 3);
    const n = nodes.length === 2 ? 2 : 3;
    const cx = vx + vw * 0.5;
    const cy = vy + vh * 0.52;
    const r = Math.min(vw * 0.145, vh * 0.3);
    const colors = [t.main, t.accent, mix(t.main, "#10B981", 0.52)];
    const centers: [number, number][] =
      n === 2
        ? [
            [cx - r * 0.62, cy],
            [cx + r * 0.62, cy],
          ]
        : [
            [cx, cy - r * 0.53],
            [cx - r * 0.58, cy + r * 0.39],
            [cx + r * 0.58, cy + r * 0.39],
          ];
    const cardCoords: [number, number][] =
      n === 2
        ? [
            [vx + 28, cy - 95],
            [vx + vw - 468, cy - 95],
          ]
        : [
            [vx + 28, vy + 24],
            [vx + 28, vy + vh - 196],
            [vx + vw - 478, vy + vh - 196],
          ];

    centers.forEach(([ccx, ccy], i) => {
      const col = colors[i % colors.length];
      els.push(`<circle cx="${ccx.toFixed(1)}" cy="${ccy.toFixed(1)}" r="${r.toFixed(1)}" fill="${col}" fill-opacity="0.20" stroke="${col}" stroke-width="4" />`);
    });
    els.push(`<circle cx="${cx}" cy="${cy}" r="66" fill="${t.main}" stroke="#FFFFFF" stroke-width="4" />`);
    els.push(svgMultilineText(cx, cy + 6, wrapCjkLines(spec.center_title || "协同共振", 5.5, 2), { fontSize: 20, fill: t.onMain, fontWeight: "700", anchor: "middle" }));

    const cardW = 450;
    const cardH = 168;
    for (let i = 0; i < n; i++) {
      const nd = nodes[i] || { badge: `0${i + 1}`, title: `协同要素 ${i + 1}`, detail: "", metric: "" };
      const col = colors[i % colors.length];
      const [ccx, ccy] = centers[i];
      const [kx, ky] = cardCoords[i];
      const anchorX = kx > cx ? kx : kx + cardW;
      els.push(`<line x1="${ccx.toFixed(1)}" y1="${ccy.toFixed(1)}" x2="${anchorX.toFixed(1)}" y2="${(ky + cardH / 2).toFixed(1)}" stroke="${col}" stroke-width="2.5" stroke-dasharray="6 5" />`);
      els.push(`<rect x="${kx}" y="${ky}" width="${cardW}" height="${cardH}" rx="16" fill="${t.card}" stroke="${col}" stroke-width="2.5" />`);
      els.push(svgMultilineText(kx + 24, ky + 44, wrapCjkLines(`${nd.badge || `0${i + 1}`} · ${nd.title}`, (cardW - 48) / 23, 1), { fontSize: 22, fill: t.ink, fontWeight: "700" }));
      if (nd.detail) {
        els.push(svgMultilineText(kx + 24, ky + 84, wrapCjkLines(nd.detail, (cardW - 48) / 18, 2), { fontSize: 17.5, fill: t.muted }));
      }
    }
  } else {
    // tree_decomposition
    const nodes = spec.nodes.slice(0, 5);
    const n = Math.max(3, nodes.length);
    const rootW = Math.min(360, vw * 0.22);
    const rootH = Math.min(210, vh * 0.34);
    const rootX = vx + 24;
    const rootY = vy + (vh - rootH) / 2;
    const rootMidY = rootY + rootH / 2;
    const busX = rootX + rootW + 68;
    const branchX = busX + 68;
    const branchW = vx + vw - branchX - 24;
    const gap = 18;
    const cardH = Math.min(136, (vh - 24 - gap * (n - 1)) / n);
    const totalH = n * cardH + (n - 1) * gap;
    const startY = vy + (vh - totalH) / 2;
    const firstMidY = startY + cardH / 2;
    const lastMidY = startY + (n - 1) * (cardH + gap) + cardH / 2;

    els.push(`<line x1="${(rootX + rootW).toFixed(1)}" y1="${rootMidY.toFixed(1)}" x2="${busX.toFixed(1)}" y2="${rootMidY.toFixed(1)}" stroke="${t.main}" stroke-width="4" />`);
    els.push(`<line x1="${busX.toFixed(1)}" y1="${firstMidY.toFixed(1)}" x2="${busX.toFixed(1)}" y2="${lastMidY.toFixed(1)}" stroke="${t.main}" stroke-width="4" />`);

    els.push(`<rect x="${rootX}" y="${rootY.toFixed(1)}" width="${rootW.toFixed(1)}" height="${rootH.toFixed(1)}" rx="22" fill="${t.main}" stroke="${t.accent}" stroke-width="4" />`);
    els.push(`<rect x="${rootX + 24}" y="${(rootY + 22).toFixed(1)}" width="110" height="28" rx="14" fill="${t.accent}" />`);
    els.push(`<text x="${rootX + 79}" y="${(rootY + 41).toFixed(1)}" font-size="14" font-weight="700" fill="${t.onAccent}" text-anchor="middle">核心总纲</text>`);
    els.push(svgMultilineText(rootX + 24, rootY + 96, wrapCjkLines(spec.center_title || "总体目标拆解", (rootW - 48) / 27, 2), { fontSize: 26, fill: t.onMain, fontWeight: "700" }));

    for (let i = 0; i < n; i++) {
      const nd = nodes[i] || { badge: `0${i + 1}`, title: `关键抓手 ${i + 1}`, detail: "", metric: "" };
      const by = startY + i * (cardH + gap);
      const bMid = by + cardH / 2;
      const col = i % 2 === 0 ? t.main : t.accent;
      const onCol = i % 2 === 0 ? t.onMain : t.onAccent;
      els.push(`<line x1="${busX.toFixed(1)}" y1="${bMid.toFixed(1)}" x2="${branchX.toFixed(1)}" y2="${bMid.toFixed(1)}" stroke="${col}" stroke-width="3.5" />`);
      els.push(arrowHead(branchX, bMid, 0, 15, col));
      els.push(`<rect x="${branchX.toFixed(1)}" y="${by.toFixed(1)}" width="${branchW.toFixed(1)}" height="${cardH.toFixed(1)}" rx="16" fill="${t.card}" stroke="${t.border}" stroke-width="2" />`);
      els.push(`<rect x="${(branchX + 20).toFixed(1)}" y="${(bMid - 20).toFixed(1)}" width="64" height="40" rx="12" fill="${col}" />`);
      els.push(`<text x="${(branchX + 52).toFixed(1)}" y="${(bMid + 7).toFixed(1)}" font-size="18" font-weight="700" fill="${onCol}" text-anchor="middle">${xmlEsc((nd.badge || `0${i + 1}`).slice(0, 4))}</text>`);

      const titleTxt = nd.metric && !nd.title.includes(nd.metric) ? `${nd.title}（${nd.metric}）` : nd.title;
      if (nd.detail && cardH >= 104) {
        els.push(svgMultilineText(branchX + 104, by + 44, wrapCjkLines(titleTxt, (branchW - 130) / 23, 1), { fontSize: 22, fill: t.ink, fontWeight: "700" }));
        els.push(svgMultilineText(branchX + 104, by + 82, wrapCjkLines(nd.detail, (branchW - 130) / 18, 2), { fontSize: 17.5, fill: t.muted }));
      } else {
        const merged = nd.detail ? `${titleTxt}：${nd.detail}` : titleTxt;
        els.push(svgMultilineText(branchX + 104, bMid + 8, wrapCjkLines(merged, (branchW - 130) / 20, 1), { fontSize: 20, fill: t.ink, fontWeight: "700" }));
      }
    }
  }

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${vw} ${vh}" width="100%" height="100%" preserveAspectRatio="xMidYMid meet" style="display:block;font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif">${els.join("")}</svg>`;
}
