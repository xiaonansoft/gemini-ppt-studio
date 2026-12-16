import React, { useEffect, useRef, useState } from "react";
import {
  Brush,
  Download,
  Eraser,
  FileCode2,
  Image as ImageIcon,
  Layers,
  Loader2,
  Maximize2,
  Palette,
  RefreshCw,
  ScanText,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api";
import type { ColorPalette, CuratedPalette, OCRTextItem, Project, SlideCard } from "../types";
import { ColorStudioModal } from "./ColorStudioModal";

interface Props {
  project: Project;
  slide: SlideCard;
  curatedPalettes: CuratedPalette[];
  onClose: () => void;
  onProjectUpdated: (proj: Project) => void;
  onNotify: (msg: string, isError?: boolean) => void;
  onExportSingleEditable: (pageId: string) => void;
  onExportSingleNativeLayered: (pageId: string) => void;
}

type ToolMode = "view" | "mask" | "ocr";

export const SlideStudioModal: React.FC<Props> = ({
  project,
  slide,
  curatedPalettes,
  onClose,
  onProjectUpdated,
  onNotify,
  onExportSingleEditable,
  onExportSingleNativeLayered,
}) => {
  const [mode, setMode] = useState<ToolMode>("view");
  const [brushSize, setBrushSize] = useState(36);
  const [instruction, setInstruction] = useState("");
  const [replacementB64s, setReplacementB64s] = useState<string[]>([]);
  const [ocrItems, setOcrItems] = useState<OCRTextItem[]>(slide.ocr_items || []);
  const [hoveredOcrId, setHoveredOcrId] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [colorModalOpen, setColorModalOpen] = useState(false);

  const imgRef = useRef<HTMLImageElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const drawingRef = useRef(false);
  const hasMaskStrokesRef = useRef(false);
  const repFileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setOcrItems(slide.ocr_items || []);
  }, [slide.id, slide.ocr_items]);

  const syncCanvasSize = () => {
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

  const handleRunOcr = async (force = false) => {
    setMode("ocr");
    setBusy("ocr");
    try {
      const res = await api.runOcr(project.id, slide.id, force);
      setOcrItems(res.items);
      onProjectUpdated(res.project);
      onNotify(`识别出 ${res.items.length} 个文字区域（含色彩与艺术字检测）`);
    } catch (e: any) {
      onNotify(e.message || "OCR 识别失败", true);
    } finally {
      setBusy(null);
    }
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
      onNotify(maskB64 ? "硬蒙版精准微调完成（非涂抹区 0 漂移）！" : "全图微调完成！");
    } catch (e: any) {
      onNotify(e.message || "微调失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleApplyTextChanges = async () => {
    const changed = ocrItems.filter((i) => i.original_text !== i.new_text);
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

  const handleExtractBg = async () => {
    setBusy("extract_bg");
    try {
      const updated = await api.extractBg(project.id, slide.id);
      onProjectUpdated(updated);
      onNotify("已提取纯净背景底图并设为当前页底图！");
    } catch (e: any) {
      onNotify(e.message || "背景提取失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleUpscale = async () => {
    setBusy("upscale");
    try {
      const updated = await api.upscalePage(project.id, slide.id, "4K");
      onProjectUpdated(updated);
      onNotify("Nano Banana 3 原生 4K 超分升级完成！");
    } catch (e: any) {
      onNotify(e.message || "4K 升级失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleSvgLayer = async () => {
    setBusy("svg");
    try {
      const updated = await api.generateSvgLayer(project.id, slide.id);
      onProjectUpdated(updated);
      onNotify("已生成 Nano Banana 3 分层 SVG（导出时 100% 编译为 PPT 原生矢量形状）！");
    } catch (e: any) {
      onNotify(e.message || "分层 SVG 生成失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleHybridLayer = async () => {
    setBusy("hybrid");
    try {
      const hint = slide.layer_plan?.transparent_asset_prompt || "";
      const updated = await api.generateHybridLayer(project.id, slide.id, hint);
      onProjectUpdated(updated);
      onNotify("已生成混合分层页（PPT 原生表格/卡片 + Nano Banana 3 透明 RGBA 独立插画）！");
    } catch (e: any) {
      onNotify(e.message || "混合分层生成失败", true);
    } finally {
      setBusy(null);
    }
  };

  const handleAddReplacement = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setReplacementB64s((prev) => [...prev.slice(0, 3), reader.result as string]);
      }
    };
    reader.readAsDataURL(f);
  };

  const changedCount = ocrItems.filter((i) => i.original_text !== i.new_text).length;

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-slate-950/85 backdrop-blur-md">
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900 px-5 py-3 text-white">
        <div className="flex items-center gap-3">
          <span className="rounded-lg bg-indigo-500/20 px-2.5 py-1 text-xs font-bold text-indigo-300">
            单页精修工作台
          </span>
          <h3 className="max-w-md truncate text-sm font-bold">{slide.title || "未命名幻灯片"}</h3>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setMode(mode === "mask" ? "view" : "mask")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              mode === "mask" ? "bg-rose-600 text-white" : "bg-slate-800 text-slate-200 hover:bg-slate-700"
            }`}
          >
            <Brush className="h-3.5 w-3.5" />
            硬蒙版涂抹精修
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => handleRunOcr(false)}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              mode === "ocr" ? "bg-indigo-600 text-white" : "bg-slate-800 text-slate-200 hover:bg-slate-700"
            }`}
          >
            {busy === "ocr" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ScanText className="h-3.5 w-3.5" />}
            OCR 识字改字
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => setColorModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-700"
          >
            <Palette className="h-3.5 w-3.5" />
            一键换色
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={handleExtractBg}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-700"
          >
            <Layers className="h-3.5 w-3.5" />
            提取纯净底图
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={handleUpscale}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-700"
          >
            <Maximize2 className="h-3.5 w-3.5" />
            4K 超分
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={handleSvgLayer}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-amber-300 hover:bg-slate-700"
            title="Nano Banana 3 分层 SVG -> 100% 编译为 PPT 原生矢量形状与徽章"
          >
            <FileCode2 className="h-3.5 w-3.5" />
            100% 矢量分层
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={handleHybridLayer}
            className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600/90 px-3 py-1.5 text-xs font-bold text-white hover:bg-violet-500"
            title="生成 PPT 原生表格与卡片骨架 + Nano Banana 3 透明 RGBA 独立插画图层"
          >
            <Layers className="h-3.5 w-3.5" />
            原生表格+透明插画
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => onExportSingleNativeLayered(slide.id)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-indigo-500"
          >
            <Download className="h-3.5 w-3.5" />
            导出本页真·分层 PPTX
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => onExportSingleEditable(slide.id)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-500"
          >
            <Download className="h-3.5 w-3.5" />
            擦字 PPTX
          </button>

          <button
            type="button"
            onClick={onClose}
            className="ml-2 rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
      </div>

      {/* Main Split Workspace */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left Canvas Stage */}
        <div className="relative flex flex-1 items-center justify-center overflow-auto p-6">
          <div className="relative inline-block max-h-full max-w-full overflow-hidden rounded-xl border border-slate-700 bg-black shadow-2xl">
            {slide.generated_image_url ? (
              <img
                ref={imgRef}
                src={slide.generated_image_url}
                alt={slide.title}
                onLoad={syncCanvasSize}
                className="block max-h-[76vh] w-auto select-none object-contain"
              />
            ) : (
              <div className="flex h-80 w-[560px] items-center justify-center text-slate-500">
                <ImageIcon className="h-8 w-8" />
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
                const modified = it.original_text !== it.new_text;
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
                <span className="text-sm font-bold">Gemini 正在处理中，请稍候…</span>
              </div>
            )}
          </div>
        </div>

        {/* Right Inspector Sidebar */}
        <div className="flex w-full shrink-0 flex-col border-t border-slate-800 bg-slate-900 text-slate-100 lg:w-96 lg:border-l lg:border-t-0">
          {mode === "ocr" ? (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
                <div>
                  <div className="text-sm font-bold">OCR 文字结构与艺术字标记</div>
                  <div className="text-[11px] text-slate-400">
                    黄框 = 3D/艺术字（导出时保留像素），蓝框 = 原生可编辑文本
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => handleRunOcr(true)}
                  className="rounded-lg bg-slate-800 p-1.5 text-slate-300 hover:bg-slate-700"
                  title="重新识别"
                >
                  <RefreshCw className="h-4 w-4" />
                </button>
              </div>
              <div className="flex-1 space-y-2.5 overflow-y-auto p-4 scrollbar-thin">
                {ocrItems.length === 0 ? (
                  <p className="py-8 text-center text-xs text-slate-500">
                    点击上方「OCR 识字改字」识别本页文字与样式。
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
                      <div className="mb-1.5 flex items-center justify-between text-[10px] text-slate-400">
                        <span className="flex items-center gap-1.5">
                          <span
                            className="inline-block h-2.5 w-2.5 rounded-full border border-white/20"
                            style={{ backgroundColor: it.font_color }}
                          />
                          {it.font_size}pt · {it.font_weight}
                          {it.runs && it.runs.length >= 2 && (
                            <span className="rounded bg-indigo-500/20 px-1 text-indigo-300">多色标题</span>
                          )}
                        </span>
                        <label className="inline-flex cursor-pointer items-center gap-1">
                          <input
                            type="checkbox"
                            checked={it.is_artistic}
                            onChange={(e) =>
                              setOcrItems((prev) =>
                                prev.map((x) =>
                                  x.id === it.id ? { ...x, is_artistic: e.target.checked } : x
                                )
                              )
                            }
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
              <div className="border-t border-slate-800 p-4">
                <button
                  type="button"
                  disabled={busy !== null || changedCount === 0}
                  onClick={handleApplyTextChanges}
                  className="w-full rounded-xl bg-indigo-600 py-2.5 text-xs font-bold text-white hover:bg-indigo-500 disabled:opacity-40"
                >
                  原地替换已修改的 {changedCount} 处文字
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-1 flex-col p-5">
              <div className="mb-3 flex items-center justify-between">
                <div className="text-sm font-bold">
                  {mode === "mask" ? "硬蒙版精准微调（Nano Banana 3）" : "对话式全图微调"}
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
                    <span>红色画笔粗细</span>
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
                    在左侧画面涂抹需要修改的区域。后端同时使用 Nano Banana 3 原生
                    <code className="mx-1 text-rose-300">base_image + mask</code>
                    与本地羽化零漂移合成，未涂抹区像素 100% 锁定。
                  </p>
                </div>
              )}

              <label className="mb-1.5 text-xs font-bold text-slate-300">修改指令</label>
              <textarea
                rows={4}
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                placeholder={
                  mode === "mask"
                    ? "例如：将涂抹区域的柱状图替换为更清晰的折线增长图，保留原配色"
                    : "例如：整体增加留白呼吸感，把右侧 3 个卡片改为横向流程节点"
                }
                className="w-full resize-none rounded-xl border border-slate-700 bg-slate-950 p-3 text-xs leading-relaxed text-white outline-none focus:border-indigo-500"
              />

              <div className="mt-4">
                <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
                  <span>替换配图素材（可选，最多 4 张）</span>
                  <input
                    ref={repFileRef}
                    type="file"
                    accept="image/*"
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

              {Array.isArray(slide.hybrid_spec?.illustrations) &&
                slide.hybrid_spec.illustrations.some((il: any) => il?.rgba_url) && (
                  <div className="mt-4 rounded-xl border border-violet-500/30 bg-violet-500/10 p-3">
                    <div className="mb-1.5 text-[11px] font-bold text-violet-300">
                      已生成的透明 RGBA 独立插画图层（可在 PPT 中自由拖拽缩放）
                    </div>
                    <div className="flex gap-2 overflow-x-auto">
                      {slide.hybrid_spec.illustrations.map(
                        (il: any, idx: number) =>
                          il?.rgba_url && (
                            <a
                              key={idx}
                              href={il.rgba_url}
                              download={`rgba_layer_${idx + 1}.png`}
                              title="点击下载透明 RGBA PNG 原图"
                              className="block h-20 w-28 shrink-0 overflow-hidden rounded-lg border border-violet-400/40 bg-[radial-gradient(#475569_1px,transparent_1px)] [background-size:8px_8px] p-1"
                            >
                              <img
                                src={il.rgba_url}
                                alt="RGBA Cutout"
                                className="h-full w-full object-contain"
                              />
                            </a>
                          )
                      )}
                    </div>
                  </div>
                )}

              <button
                type="button"
                disabled={busy !== null || !instruction.trim()}
                onClick={handleRefine}
                className="mt-auto inline-flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 py-3 text-xs font-bold text-white shadow-lg hover:bg-indigo-500 disabled:opacity-45"
              >
                <Sparkles className="h-4 w-4" />
                {mode === "mask" ? "执行硬蒙版局部精修" : "执行全图 AI 微调"}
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
