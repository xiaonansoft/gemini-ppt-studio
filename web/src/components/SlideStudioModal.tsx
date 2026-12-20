import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Boxes,
  Brush,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  Eraser,
  Eye,
  FileCode2,
  Image as ImageIcon,
  Layers,
  Loader2,
  Maximize2,
  Palette,
  RefreshCw,
  ScanText,
  Sparkles,
  Sun,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { api } from "../api";
import { apiV2 } from "../api_v2";
import type { ColorPalette, CuratedPalette, OCRTextItem, Project, SlideCard, TemplateSlideSpec } from "../types";
import { useWorkspaceShortcuts } from "../hooks/useWorkspaceShortcuts";
import { BeforeAfterSlider } from "./BeforeAfterSlider";
import { ColorStudioModal } from "./ColorStudioModal";
import { SlideVersionBar } from "./SlideVersionBar";
import { TemplateSlideEditor, TemplateSlideRenderer } from "./TemplateSlideRenderer";
import { XRayLayerOverlay } from "./XRayLayerOverlay";

interface Props {
  project: Project;
  slide: SlideCard;
  slideIndex?: number;
  totalSlides?: number;
  initialInstruction?: string;
  initialMode?: ToolMode;
  curatedPalettes: CuratedPalette[];
  onNavigateSlide?: (nextIndex: number) => void;
  onClose: () => void;
  onProjectUpdated: (proj: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
  onExportSingleEditable: (pageId: string) => void;
  onExportSingleNativeLayered: (pageId: string) => void;
}

type ToolMode = "view" | "mask" | "ocr" | "compare" | "xray" | "template";

const QUICK_REFINE_CHIPS = [
  "增加版面留白与呼吸感，层级更清晰",
  "突出核心指标数字，加大视觉对比度",
  "把正文要点重构为横向卡片/时间轴",
  "字体调大一号，提升大屏远距离可读性",
];

export const SlideStudioModal: React.FC<Props> = ({
  project,
  slide,
  slideIndex = 0,
  totalSlides = 1,
  initialInstruction = "",
  initialMode = "view",
  curatedPalettes,
  onNavigateSlide,
  onClose,
  onProjectUpdated,
  onNotify,
  onExportSingleEditable,
  onExportSingleNativeLayered,
}) => {
  const [mode, setMode] = useState<ToolMode>(initialMode);
  const [holdingCompare, setHoldingCompare] = useState(false);
  const [brushSize, setBrushSize] = useState(36);
  const [instruction, setInstruction] = useState(initialInstruction);
  const [replacementB64s, setReplacementB64s] = useState<string[]>([]);
  const [ocrItems, setOcrItems] = useState<OCRTextItem[]>(slide.ocr_items || []);
  const [selectedEraseIds, setSelectedEraseIds] = useState<string[]>([]);
  const [eraseUseAi, setEraseUseAi] = useState(false);
  const [hoveredOcrId, setHoveredOcrId] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [colorModalOpen, setColorModalOpen] = useState(false);
  const [enhanceMenuOpen, setEnhanceMenuOpen] = useState(false);
  const [templateDraft, setTemplateDraft] = useState<TemplateSlideSpec | null>(slide.template_spec || null);
  const [templateWarnings, setTemplateWarnings] = useState<string[]>([]);

  const imgRef = useRef<HTMLImageElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const drawingRef = useRef(false);
  const hasMaskStrokesRef = useRef(false);
  const repFileRef = useRef<HTMLInputElement>(null);

  const canCompare = Boolean(slide.source_image_url || (slide.history && slide.history.length >= 2));

  useEffect(() => {
    setOcrItems(slide.ocr_items || []);
  }, [slide.id, slide.ocr_items]);

  useEffect(() => {
    clearMask();
    setSelectedEraseIds([]);
    setReplacementB64s([]);
    setInstruction(initialInstruction || "");
    setHoveredOcrId(null);
    setHoldingCompare(false);
    setTemplateDraft(slide.template_spec || null);
    setTemplateWarnings([]);
    setMode((prev) => (prev === "compare" && !canCompare ? "view" : prev));
  }, [slide.id]);

  useEffect(() => {
    if (initialInstruction) setInstruction(initialInstruction);
  }, [initialInstruction]);

  useEffect(() => {
    if (initialMode === "template" || (!slide.generated_image_url && slide.type === "text" && mode === "template")) {
      handleOpenTemplate();
    }
  }, [slide.id, initialMode]);

  const handleRollbackVersion = async (versionId: string) => {
    setBusy("rollback");
    try {
      const updated = await apiV2.rollbackSlideVersion(project.id, slide.id, versionId);
      onProjectUpdated(updated);
      onNotify("已无损回滚到选定的历史版本！");
    } catch (err: any) {
      onNotify(err.message || "回滚失败", true);
    } finally {
      setBusy(null);
    }
  };

  // Wire up keyboard shortcuts: ArrowLeft/ArrowRight switch slides, Space holds before/after, Cmd/Ctrl+Z rolls back 1 version
  const shortcutHandlers = useMemo(
    () => ({
      onPrevPage: () => {
        if (!colorModalOpen && onNavigateSlide && slideIndex > 0) onNavigateSlide(slideIndex - 1);
      },
      onNextPage: () => {
        if (!colorModalOpen && onNavigateSlide && slideIndex < totalSlides - 1) onNavigateSlide(slideIndex + 1);
      },
      onHoldCompare: (holding: boolean) => {
        if (!colorModalOpen && canCompare) setHoldingCompare(holding);
      },
      onUndo: () => {
        if (colorModalOpen || busy || !slide.history || slide.history.length < 2) return;
        const curIdx = slide.history.findIndex((v) => v.id === slide.active_version_id);
        const effectiveIdx = curIdx >= 0 ? curIdx : slide.history.length - 1;
        if (effectiveIdx <= 0) return;
        const prevVer = slide.history[effectiveIdx - 1];
        if (prevVer) {
          handleRollbackVersion(prevVer.id);
        }
      },
    }),
    [colorModalOpen, onNavigateSlide, slideIndex, totalSlides, canCompare, busy, slide.history, slide.active_version_id]
  );

  useWorkspaceShortcuts(shortcutHandlers);

  useEffect(() => {
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !colorModalOpen) onClose();
    };
    window.addEventListener("keydown", onEsc);
    return () => window.removeEventListener("keydown", onEsc);
  }, [colorModalOpen, onClose]);

  const syncCanvasSize = () => {
    if (holdingCompare) return;
    const img = imgRef.current;
    const canvas = canvasRef.current;
    if (!img || !canvas || !img.naturalWidth) return;
    if (canvas.width !== img.naturalWidth || canvas.height !== img.naturalHeight) {
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
    }
  };

  const clearMask = () => {
    const c = canvasRef.current;
    if (!c) return;
    const ctx = c.getContext("2d");
    ctx?.clearRect(0, 0, c.width, c.height);
    hasMaskStrokesRef.current = false;
  };

  const getCanvasPoint = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const c = canvasRef.current!;
    const rect = c.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * c.width,
      y: ((e.clientY - rect.top) / rect.height) * c.height,
    };
  };

  const onPointerDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (mode !== "mask") return;
    syncCanvasSize();
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    drawingRef.current = true;
    hasMaskStrokesRef.current = true;
    const pt = getCanvasPoint(e);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = (brushSize / 1000) * canvasRef.current!.width;
    ctx.strokeStyle = "rgba(239, 68, 68, 0.72)";
    ctx.beginPath();
    ctx.moveTo(pt.x, pt.y);
    ctx.lineTo(pt.x + 0.1, pt.y + 0.1);
    ctx.stroke();
  };

  const onPointerMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current || mode !== "mask") return;
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    const pt = getCanvasPoint(e);
    ctx.lineTo(pt.x, pt.y);
    ctx.stroke();
  };

  const onPointerUp = () => {
    drawingRef.current = false;
  };

  const buildBinaryMaskBase64 = (): string | undefined => {
    if (!hasMaskStrokesRef.current || !canvasRef.current) return undefined;
    const src = canvasRef.current;
    const w = src.width;
    const h = src.height;
    const srcCtx = src.getContext("2d");
    if (!srcCtx) return undefined;
    const srcData = srcCtx.getImageData(0, 0, w, h).data;

    const out = document.createElement("canvas");
    out.width = w;
    out.height = h;
    const outCtx = out.getContext("2d")!;
    const outImg = outCtx.createImageData(w, h);
    for (let i = 0; i < srcData.length; i += 4) {
      const painted = srcData[i + 3] > 20 ? 255 : 0;
      outImg.data[i] = painted;
      outImg.data[i + 1] = painted;
      outImg.data[i + 2] = painted;
      outImg.data[i + 3] = 255;
    }
    outCtx.putImageData(outImg, 0, 0);
    return out.toDataURL("image/png");
  };

  const handleRunOcr = async (force = false, targetMode: ToolMode = "ocr") => {
    setMode(targetMode);
    if (!force && slide.ocr_items && slide.ocr_items.length > 0) {
      setOcrItems(slide.ocr_items);
      return;
    }
    setBusy("ocr");
    try {
      const res = await api.runOcr(project.id, slide.id, force);
      setOcrItems(res.items);
      onProjectUpdated(res.project);
      onNotify(`识别出 ${res.items.length} 个文字区域`);
    } catch (e: any) {
      onNotify(e.message || "文字识别失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleOpenTemplate = async () => {
    setMode("template");
    if (templateDraft) return;
    if (slide.template_spec) {
      setTemplateDraft(slide.template_spec);
      return;
    }
    setBusy("template_init");
    try {
      const res = await api.generateTemplateSpec(project.id, slide.id);
      setTemplateDraft(res.template_spec);
      setTemplateWarnings(res.warnings || []);
      onProjectUpdated(res.project);
      onNotify("已生成 0-Token 原生模板结构，可直接改字实时预览！");
    } catch (e: any) {
      onNotify(e.message || "初始化模板失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleSaveTemplate = async () => {
    if (!templateDraft) return;
    setBusy("template_save");
    try {
      const res = await api.updateTemplateSpec(project.id, slide.id, templateDraft);
      setTemplateDraft(res.template_spec);
      setTemplateWarnings(res.warnings || []);
      onProjectUpdated(res.project);
      onNotify("模板内容已保存！导出「模板直出 PPTX」即可生成 100% 原生可编辑页");
    } catch (e: any) {
      onNotify(e.message || "保存模板失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleSwitchMode = async (next: ToolMode) => {
    if (next === "template") {
      await handleOpenTemplate();
      return;
    }
    if (next === "ocr") {
      await handleRunOcr(false, "ocr");
      return;
    }
    if (next === "xray") {
      if (!slide.editable_boxes?.length && !slide.ocr_items?.length && slide.generated_image_url) {
        await handleRunOcr(false, "xray");
      } else {
        setMode("xray");
      }
      return;
    }
    setMode(next);
  };

  const handleRefine = async () => {
    if (!instruction.trim()) {
      onNotify("请输入微调修改指令", true);
      return;
    }
    setBusy("refine");
    try {
      const maskB64 = mode === "mask" ? buildBinaryMaskBase64() : undefined;
      const updated = await api.refinePage(project.id, slide.id, {
        instruction: instruction.trim(),
        mask_base64: maskB64,
        replacement_images_base64: replacementB64s,
      });
      onProjectUpdated(updated);
      clearMask();
      setInstruction("");
      setReplacementB64s([]);
      onNotify(maskB64 ? "局部硬蒙版精修完成（非涂抹区 0 漂移）！" : "全图微调完成！");
    } catch (e: any) {
      onNotify(e.message || "微调失败", true);
    } finally {
      setBusy(null);
    }
  };

  const isOcrModified = (it: OCRTextItem) =>
    (it.original_text || "").trim() !== (it.new_text ?? it.original_text).trim();

  const handleApplyTextChanges = async () => {
    const changed = ocrItems.filter(isOcrModified);
    if (!changed.length) {
      onNotify("请先在右侧修改至少一处文字", true);
      return;
    }
    setBusy("replace_text");
    try {
      const updated = await api.replacePageText(project.id, slide.id, ocrItems);
      onProjectUpdated(updated);
      onNotify("页面文字原地替换完成！");
    } catch (e: any) {
      onNotify(e.message || "文字替换失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleEraseSelected = async () => {
    if (selectedEraseIds.length === 0) {
      onNotify("请先勾选至少一处需要精准擦除的文字", true);
      return;
    }
    setBusy("erase_selected");
    try {
      const updated = await apiV2.eraseSelectedText(
        project.id,
        slide.id,
        selectedEraseIds,
        eraseUseAi
      );
      setSelectedEraseIds([]);
      onProjectUpdated(updated);
      onNotify(`已精准擦除 ${selectedEraseIds.length} 处文字并保存新版本快照！`);
    } catch (e: any) {
      onNotify(e.message || "精准擦除失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleRecolor = async (_smart: boolean, palette: ColorPalette) => {
    setBusy("recolor");
    try {
      const updated = await api.recolorPage(project.id, slide.id, palette);
      onProjectUpdated(updated);
      onNotify("主题换色重绘完成！");
    } catch (e: any) {
      onNotify(e.message || "换色失败", true);
    } finally {
      setBusy(null);
    }
  };

  const runEnhanceAction = async (key: string, fn: () => Promise<Project>, okMsg: string) => {
    setEnhanceMenuOpen(false);
    setBusy(key);
    try {
      const updated = await fn();
      onProjectUpdated(updated);
      onNotify(okMsg);
    } catch (e: any) {
      onNotify(e.message || "操作失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleAddReplacement = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    if (replacementB64s.length >= 4) {
      onNotify("最多附带 4 张替换配图，请先删除一张", true);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setReplacementB64s((prev) => (prev.length >= 4 ? prev : [...prev, reader.result as string]));
      }
    };
    reader.readAsDataURL(f);
  };

  const changedCount = ocrItems.filter(isOcrModified).length;
  const unresolvedComments = (slide.comments || []).filter((c) => !c.resolved);
  const beforeUrl =
    slide.source_image_url || slide.history?.[0]?.image_url || slide.generated_image_url || "";

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-slate-950/88 backdrop-blur-md">
      {/* Grouped & Streamlined Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900 px-5 py-3 text-white">
        {/* Left: Prev/Next Page Navigation + Title */}
        <div className="flex items-center gap-2.5 min-w-0">
          {onNavigateSlide && totalSlides > 1 && (
            <div className="flex items-center rounded-lg bg-slate-800 p-0.5">
              <button
                type="button"
                disabled={slideIndex <= 0}
                onClick={() => onNavigateSlide(slideIndex - 1)}
                title="上一页 (←)"
                className="rounded p-1 text-slate-300 hover:bg-slate-700 hover:text-white disabled:opacity-30"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <span className="px-2 font-mono text-xs font-bold text-slate-200">
                P{slideIndex + 1}/{totalSlides}
              </span>
              <button
                type="button"
                disabled={slideIndex >= totalSlides - 1}
                onClick={() => onNavigateSlide(slideIndex + 1)}
                title="下一页 (→)"
                className="rounded p-1 text-slate-300 hover:bg-slate-700 hover:text-white disabled:opacity-30"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}
          <h3 className="max-w-xs truncate text-sm font-bold text-slate-100">
            {slide.title || "未命名幻灯片"}
          </h3>
        </div>

        {/* Center: Segmented Mode Switcher */}
        <div className="flex flex-wrap items-center gap-1 rounded-xl bg-slate-800/90 p-1">
          {(
            [
              ["view", "全图微调", Sparkles],
              ["template", "模板直编", Layers],
              ["mask", "涂抹局部改图", Brush],
              ["ocr", "直接改字", ScanText],
              ...(canCompare ? [["compare", "前后对比", Columns2]] : []),
              ["xray", "图层透视", Eye],
            ] as [ToolMode, string, any][]
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              disabled={busy !== null}
              onClick={() => handleSwitchMode(key)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                mode === key
                  ? key === "mask"
                    ? "bg-rose-600 text-white"
                    : "bg-indigo-600 text-white shadow-xs"
                  : "text-slate-300 hover:bg-slate-700 hover:text-white"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>

        {/* Right: Grouped Enhance Dropdown + Single-Page Export + Close */}
        <div className="flex items-center gap-2">
          <div className="relative">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => setEnhanceMenuOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-700"
            >
              <Wand2 className="h-3.5 w-3.5 text-amber-400" />
              画质与分层转换
              <ChevronDown className="h-3.5 w-3.5" />
            </button>

            {enhanceMenuOpen && (
              <div
                className="absolute right-0 top-full z-40 mt-2 w-60 rounded-xl border border-slate-700 bg-slate-900 p-1.5 text-xs shadow-2xl"
                onMouseLeave={() => setEnhanceMenuOpen(false)}
              >
                <button
                  type="button"
                  onClick={() => {
                    setEnhanceMenuOpen(false);
                    setColorModalOpen(true);
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-slate-200 hover:bg-slate-800"
                >
                  <Palette className="h-3.5 w-3.5 text-indigo-400" />
                  本页一键换色
                </button>
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "white_bg",
                      () => apiV2.remasterWhiteBg(project.id, slide.id),
                      "已重制为纯白底打印/大屏投影版，并保存版本快照！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-slate-200 hover:bg-slate-800"
                >
                  <Sun className="h-3.5 w-3.5 text-amber-300" />
                  一键纯白底重制（打印/大屏版）
                </button>
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "upscale",
                      () => api.upscalePage(project.id, slide.id, "4K"),
                      "4K 超分升级完成！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-slate-200 hover:bg-slate-800"
                >
                  <Maximize2 className="h-3.5 w-3.5 text-sky-400" />
                  升级至 4K 超清画质
                </button>
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "extract_bg",
                      () => api.extractBg(project.id, slide.id),
                      "已提取纯净无字底图并绑定到本页！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-slate-200 hover:bg-slate-800"
                >
                  <Layers className="h-3.5 w-3.5 text-emerald-400" />
                  提取纯净无字底图
                </button>
                <div className="my-1 border-t border-slate-800" />
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "svg",
                      () => api.generateSvgLayer(project.id, slide.id),
                      "已转换为 100% 原生矢量形状层！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-amber-300 hover:bg-slate-800"
                >
                  <FileCode2 className="h-3.5 w-3.5" />
                  转为 100% 原生矢量页 (SVG)
                </button>
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "hybrid",
                      () =>
                        api.generateHybridLayer(
                          project.id,
                          slide.id,
                          slide.layer_plan?.transparent_asset_prompt || ""
                        ),
                      "已转换为原生表格+透明插画分层页！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-violet-300 hover:bg-slate-800"
                >
                  <Layers className="h-3.5 w-3.5" />
                  转为原生表格 + 透明插画
                </button>
                <button
                  type="button"
                  onClick={() =>
                    runEnhanceAction(
                      "reconstruct",
                      () => api.reconstructLayer(project.id, slide.id),
                      "本页已逆向拆解为 100% 原生可编辑元素！"
                    )
                  }
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left font-semibold text-sky-300 hover:bg-slate-800"
                >
                  <Boxes className="h-3.5 w-3.5" />
                  逆向拆解为原生卡片/形状
                </button>
              </div>
            )}
          </div>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => onExportSingleNativeLayered(slide.id)}
            title="导出本页可编辑 PPTX"
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-500"
          >
            <Download className="h-3.5 w-3.5" />
            导出本页 PPTX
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

      {/* Main Split Workspace */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left Canvas Stage */}
        <div className="relative flex flex-1 flex-col items-center justify-center overflow-auto p-6">
          {/* Shortcut hint bar */}
          <div className="mb-2.5 flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
            {totalSlides > 1 && <span>← / → 切换上下页</span>}
            {canCompare && <span>按住 Space 快速查看原版对比</span>}
            {slide.history && slide.history.length >= 2 && <span>⌘Z / Ctrl+Z 回滚上一版</span>}
          </div>

          {mode === "template" ? (
            <div className="w-full max-w-4xl">
              {templateDraft ? (
                <TemplateSlideRenderer
                  spec={templateDraft}
                  palette={project.options.color_palette}
                  aspectRatio={project.options.aspect_ratio}
                  pageNum={slideIndex + 1}
                />
              ) : (
                <div className="flex aspect-video w-full items-center justify-center rounded-xl border border-slate-700 bg-slate-900 text-xs text-slate-400">
                  正在从当前页面结构生成原生模板…
                </div>
              )}
            </div>
          ) : mode === "compare" && slide.generated_image_url ? (
            <div className="w-full max-w-4xl">
              <BeforeAfterSlider
                beforeUrl={beforeUrl}
                afterUrl={slide.generated_image_url}
                beforeLabel={slide.source_image_url ? "原稿" : "首版 v1"}
                afterLabel="当前生效版本"
              />
            </div>
          ) : mode === "xray" && slide.generated_image_url ? (
            <div className="w-full max-w-4xl">
              <XRayLayerOverlay
                boxes={slide.editable_boxes || []}
                slideImageUrl={slide.generated_image_url}
                cleanBgUrl={slide.bg_image_url || slide.erased_image_url}
                enabled={true}
                onToggle={() => setMode("view")}
              />
            </div>
          ) : (
            <div className="relative inline-block max-h-full max-w-full overflow-hidden rounded-xl border border-slate-700 bg-black shadow-2xl">
              {slide.generated_image_url ? (
                <img
                  ref={imgRef}
                  src={holdingCompare && beforeUrl ? beforeUrl : slide.generated_image_url}
                  alt={slide.title}
                  onLoad={syncCanvasSize}
                  className="block max-h-[68vh] w-auto select-none object-contain"
                />
              ) : (
                <div className="flex h-80 w-[560px] items-center justify-center text-slate-500">
                  <ImageIcon className="h-8 w-8" />
                </div>
              )}

              {holdingCompare && (
                <div className="pointer-events-none absolute left-3 top-3 rounded-lg bg-amber-500 px-2.5 py-1 text-xs font-bold text-slate-950 shadow">
                  正在对比：{slide.source_image_url ? "原稿" : "首版 v1"}（松开空格恢复）
                </div>
              )}

              {/* Mask painting canvas */}
              <canvas
                ref={canvasRef}
                onMouseDown={onPointerDown}
                onMouseMove={onPointerMove}
                onMouseUp={onPointerUp}
                onMouseLeave={onPointerUp}
                className={`absolute inset-0 h-full w-full ${
                  mode === "mask" ? "cursor-crosshair" : "pointer-events-none"
                }`}
              />

              {/* OCR bounding boxes */}
              {mode === "ocr" &&
                ocrItems.map((it) => {
                  if (!it.bounding_box || it.bounding_box.length !== 4) return null;
                  const [y1, x1, y2, x2] = it.bounding_box;
                  const active = hoveredOcrId === it.id;
                  const modified = isOcrModified(it);
                  return (
                    <div
                      key={it.id}
                      onMouseEnter={() => setHoveredOcrId(it.id)}
                      onMouseLeave={() => setHoveredOcrId(null)}
                      style={{
                        top: `${y1 / 10}%`,
                        left: `${x1 / 10}%`,
                        width: `${(x2 - x1) / 10}%`,
                        height: `${(y2 - y1) / 10}%`,
                      }}
                      title={`${it.original_text}${it.is_artistic ? " [艺术字保留像素]" : ""}`}
                      className={`absolute rounded-xs border-2 transition ${
                        it.is_artistic
                          ? "border-amber-400 bg-amber-400/15"
                          : active
                            ? "border-indigo-400 bg-indigo-500/25"
                            : modified
                              ? "border-emerald-400 bg-emerald-500/20"
                              : "border-sky-300/70 bg-sky-400/10"
                      }`}
                    />
                  );
                })}

              {busy && (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-slate-950/70 text-white backdrop-blur-xs">
                  <Loader2 className="h-9 w-9 animate-spin text-indigo-400" />
                  <span className="text-sm font-bold">AI 正在精细处理中，请稍候…</span>
                </div>
              )}
            </div>
          )}

          {/* Non-destructive Slide Version History & 1-Click Rollback */}
          {slide.history && slide.history.length > 0 && (
            <div className="w-full max-w-4xl">
              <SlideVersionBar
                versions={slide.history}
                activeVersionId={slide.active_version_id}
                resolveImageUrl={() => ""}
                busy={busy !== null}
                onRollback={handleRollbackVersion}
              />
            </div>
          )}
        </div>

        {/* Right Inspector Sidebar */}
        <div className="flex w-full shrink-0 flex-col border-t border-slate-800 bg-slate-900 text-slate-100 lg:w-96 lg:border-l lg:border-t-0">
          {mode === "template" ? (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="border-b border-slate-800 px-5 py-3.5">
                <div className="text-sm font-bold">原生模板直编（0 Token · 实时预览）</div>
                <div className="text-[11px] text-slate-400">
                  修改文字或切换 8 套商业版式立即刷新，无残影、无错字
                </div>
              </div>
              <div className="scrollbar-thin flex-1 overflow-y-auto p-4">
                {templateWarnings.length > 0 && (
                  <div className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11px] text-amber-200">
                    {templateWarnings.map((w, i) => (
                      <div key={i}>⚠ {w}</div>
                    ))}
                  </div>
                )}
                {templateDraft && (
                  <TemplateSlideEditor spec={templateDraft} onChange={setTemplateDraft} />
                )}
              </div>
              <div className="space-y-2 border-t border-slate-800 p-4">
                <button
                  type="button"
                  disabled={busy !== null || !templateDraft}
                  onClick={handleSaveTemplate}
                  className="w-full rounded-xl bg-indigo-600 py-2.5 text-xs font-bold text-white hover:bg-indigo-500 disabled:opacity-45"
                >
                  {busy === "template_save" ? "保存中…" : "保存模板修改"}
                </button>
              </div>
            </div>
          ) : mode === "ocr" ? (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
                <div>
                  <div className="text-sm font-bold">改字 / 勾选精准擦除 / 艺术字</div>
                  <div className="text-[11px] text-slate-400">
                    改字原地替换；勾选「待擦除」可仅擦除指定文字框
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => handleRunOcr(true, "ocr")}
                  className="rounded-lg bg-slate-800 p-1.5 text-slate-300 hover:bg-slate-700"
                  title="重新识别"
                >
                  <RefreshCw className="h-4 w-4" />
                </button>
              </div>
              <div className="scrollbar-thin flex-1 space-y-2.5 overflow-y-auto p-4">
                {ocrItems.length === 0 ? (
                  <p className="py-8 text-center text-xs text-slate-500">
                    正在识别本页文字，或点击右上角刷新按钮重新识别。
                  </p>
                ) : (
                  ocrItems.map((it) => (
                    <div
                      key={it.id}
                      onMouseEnter={() => setHoveredOcrId(it.id)}
                      onMouseLeave={() => setHoveredOcrId(null)}
                      className={`rounded-xl border p-2.5 transition ${
                        hoveredOcrId === it.id
                          ? "border-indigo-500 bg-slate-800"
                          : "border-slate-800 bg-slate-950/60"
                      }`}
                    >
                      <div className="mb-1.5 flex items-center justify-between gap-2 text-[10px] text-slate-400">
                        <label className="inline-flex cursor-pointer items-center gap-1.5 text-rose-300">
                          <input
                            type="checkbox"
                            checked={selectedEraseIds.includes(it.id)}
                            onChange={(e) => {
                              setSelectedEraseIds((prev) =>
                                e.target.checked
                                  ? [...prev, it.id]
                                  : prev.filter((x) => x !== it.id)
                              );
                            }}
                            className="accent-rose-500"
                          />
                          <span>待擦除</span>
                          <span
                            className="inline-block h-2.5 w-2.5 rounded-full border border-white/20"
                            style={{ backgroundColor: it.font_color }}
                          />
                          <span className="text-slate-400">
                            {it.font_size}pt
                          </span>
                        </label>
                        <label className="inline-flex cursor-pointer items-center gap-1">
                          <input
                            type="checkbox"
                            checked={it.is_artistic}
                            onChange={async (e) => {
                              const nextVal = e.target.checked;
                              setOcrItems((prev) =>
                                prev.map((x) =>
                                  x.id === it.id ? { ...x, is_artistic: nextVal } : x
                                )
                              );
                              try {
                                const updated = await api.patchOcrFlags(project.id, slide.id, [
                                  { id: it.id, is_artistic: nextVal },
                                ]);
                                onProjectUpdated(updated);
                              } catch (err: any) {
                                setOcrItems((prev) =>
                                  prev.map((x) =>
                                    x.id === it.id ? { ...x, is_artistic: !nextVal } : x
                                  )
                                );
                                onNotify(err.message || "保存艺术字标记失败", true);
                              }
                            }}
                            className="accent-amber-500"
                          />
                          艺术字留像素
                        </label>
                      </div>
                      <input
                        type="text"
                        value={it.new_text}
                        onChange={(e) =>
                          setOcrItems((prev) =>
                            prev.map((x) => (x.id === it.id ? { ...x, new_text: e.target.value } : x))
                          )
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white outline-none focus:border-indigo-500"
                      />
                    </div>
                  ))
                )}
              </div>
              <div className="space-y-2 border-t border-slate-800 p-4">
                {ocrItems.length > 0 && (
                  <div className="flex items-center justify-between text-[11px] text-slate-400">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setSelectedEraseIds(ocrItems.map((x) => x.id))}
                        className="hover:text-white"
                      >
                        全选擦除
                      </button>
                      <span>·</span>
                      <button
                        type="button"
                        onClick={() => setSelectedEraseIds([])}
                        className="hover:text-white"
                      >
                        清空勾选
                      </button>
                    </div>
                    <label className="inline-flex cursor-pointer items-center gap-1">
                      <input
                        type="checkbox"
                        checked={eraseUseAi}
                        onChange={(e) => setEraseUseAi(e.target.checked)}
                        className="accent-rose-500"
                      />
                      AI 精擦
                    </label>
                  </div>
                )}
                {selectedEraseIds.length > 0 && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={handleEraseSelected}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-rose-600 py-2 text-xs font-bold text-white hover:bg-rose-500 disabled:opacity-40"
                  >
                    <Eraser className="h-3.5 w-3.5" />
                    精准擦除已勾选的 {selectedEraseIds.length} 处文字
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy !== null || changedCount === 0}
                  onClick={handleApplyTextChanges}
                  className="w-full rounded-xl bg-indigo-600 py-2.5 text-xs font-bold text-white hover:bg-indigo-500 disabled:opacity-40"
                >
                  原地替换已修改的 {changedCount} 处文字
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => onExportSingleEditable(slide.id)}
                  className="w-full rounded-xl border border-slate-700 bg-slate-800 py-2 text-[11px] font-semibold text-slate-300 hover:bg-slate-700"
                >
                  仅导出本页擦字文本框 PPTX
                </button>
              </div>
            </div>
          ) : (
            <div className="scrollbar-thin flex flex-1 flex-col overflow-y-auto p-5">
              <div className="mb-3 flex items-center justify-between">
                <div className="text-sm font-bold">
                  {mode === "mask" ? "涂抹局部重绘（未涂抹区 0 漂移）" : "AI 对话式微调"}
                </div>
                {mode === "mask" && (
                  <button
                    type="button"
                    onClick={clearMask}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1 text-[11px] font-semibold text-slate-300 hover:bg-slate-700"
                  >
                    <Eraser className="h-3 w-3" />
                    清空涂抹
                  </button>
                )}
              </div>

              {mode === "mask" && (
                <div className="mb-4 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                  <div className="mb-1.5 flex items-center justify-between text-xs text-slate-300">
                    <span>画笔粗细</span>
                    <span className="font-mono">{brushSize}px</span>
                  </div>
                  <input
                    type="range"
                    min={12}
                    max={90}
                    value={brushSize}
                    onChange={(e) => setBrushSize(Number(e.target.value))}
                    className="w-full accent-rose-500"
                  />
                  <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
                    在左侧涂抹需要替换的区域（图表/配图/局部卡片），系统将严格锁定未涂抹区域像素不变。
                  </p>
                </div>
              )}

              {/* Unresolved Review Comments -> 1-Click Fill */}
              {unresolvedComments.length > 0 && (
                <div className="mb-3 rounded-xl border border-amber-500/30 bg-amber-500/10 p-2.5">
                  <div className="mb-1.5 text-[11px] font-bold text-amber-300">
                    本页待处理评审批注（点击一键填入指令）
                  </div>
                  <div className="space-y-1">
                    {unresolvedComments.map((c) => (
                      <button
                        key={c.id}
                        type="button"
                        onClick={() => setInstruction(c.text)}
                        className="block w-full truncate rounded-lg bg-slate-950/60 px-2.5 py-1.5 text-left text-[11px] text-amber-100 hover:bg-slate-900"
                      >
                        [{c.author}] {c.text}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <label className="mb-1.5 text-xs font-bold text-slate-300">修改指令</label>
              <textarea
                rows={4}
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                placeholder={
                  mode === "mask"
                    ? "例如：将涂抹区域的柱状图替换为折线增长图，保持原配色"
                    : "例如：整体增加留白呼吸感，把右侧 3 个要点改为横向流程节点"
                }
                className="w-full resize-none rounded-xl border border-slate-700 bg-slate-950 p-3 text-xs leading-relaxed text-white outline-none focus:border-indigo-500"
              />

              {/* Quick Refine Chips */}
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {QUICK_REFINE_CHIPS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() => setInstruction(chip)}
                    className="rounded-lg border border-slate-700 bg-slate-800/70 px-2 py-1 text-[10px] text-slate-300 hover:border-indigo-500 hover:text-white"
                  >
                    {chip}
                  </button>
                ))}
              </div>

              <div className="mt-4">
                <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
                  <span>附带替换配图（可选，最多 4 张）</span>
                  <input
                    ref={repFileRef}
                    type="file"
                    accept="image/png,image/jpeg,image/webp,image/gif"
                    className="hidden"
                    onChange={handleAddReplacement}
                  />
                  <button
                    type="button"
                    onClick={() => repFileRef.current?.click()}
                    className="inline-flex items-center gap-1 text-indigo-400 hover:text-indigo-300"
                  >
                    <Upload className="h-3 w-3" />
                    上传替换图
                  </button>
                </div>
                {replacementB64s.length > 0 && (
                  <div className="flex gap-2">
                    {replacementB64s.map((src, i) => (
                      <div key={i} className="relative h-14 w-14 overflow-hidden rounded-lg border border-slate-700">
                        <img src={src} alt="" className="h-full w-full object-cover" />
                        <button
                          type="button"
                          onClick={() => setReplacementB64s((p) => p.filter((_, idx) => idx !== i))}
                          className="absolute right-0.5 top-0.5 rounded bg-black/70 p-0.5 text-white"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {slide.svg_url && (
                <a
                  href={slide.svg_url}
                  download={`${slide.title || "slide"}.svg`}
                  className="mt-4 inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-500/30 bg-amber-500/10 py-2 text-xs font-bold text-amber-300 hover:bg-amber-500/20"
                >
                  <FileCode2 className="h-3.5 w-3.5" />
                  下载已生成的分层 SVG 文件
                </a>
              )}

              <button
                type="button"
                disabled={busy !== null || !instruction.trim()}
                onClick={handleRefine}
                className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 py-3 text-xs font-bold text-white shadow-lg hover:bg-indigo-500 disabled:opacity-45"
              >
                <Sparkles className="h-4 w-4" />
                {mode === "mask" ? "执行局部硬蒙版重绘" : "执行全图 AI 微调"}
              </button>
            </div>
          )}
        </div>
      </div>

      <ColorStudioModal
        open={colorModalOpen}
        curated={curatedPalettes}
        useSmartColor={false}
        palette={project.options.color_palette}
        onClose={() => setColorModalOpen(false)}
        onApply={handleRecolor}
      />
    </div>
  );
};
