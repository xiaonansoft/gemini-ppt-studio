import React, { useEffect, useState } from "react";
import { Check, Download, Palette, Plus, Sparkles, Trash2, Upload, X } from "lucide-react";
import { apiV2 } from "../api_v2";
import type { BrandKit } from "../types_v2";

interface Props {
  open: boolean;
  projectId?: string | null;
  activeBrandKitId?: string | null;
  onClose: () => void;
  onApplied?: (updatedProject: any) => void;
  onSelectForTrial?: (kitId: string) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

const LOGO_POSITION_LABELS: Record<BrandKit["logo_position"], string> = {
  "top-right": "右上角",
  "top-left": "左上角",
  "bottom-right": "右下角",
  "bottom-left": "左下角",
  none: "不叠加 Logo",
};

const FONT_OPTIONS = ["微软雅黑", "PingFang SC", "思源黑体", "黑体", "宋体", "Arial", "Helvetica"];

export const BrandKitModal: React.FC<Props> = ({
  open,
  projectId,
  activeBrandKitId,
  onClose,
  onApplied,
  onSelectForTrial,
  onNotify,
}) => {
  const [kits, setKits] = useState<BrandKit[]>([]);
  const [name, setName] = useState("");
  const [mainColor, setMainColor] = useState("#1E3A8A");
  const [secondaryColor, setSecondaryColor] = useState("#0F172A");
  const [backgroundColor, setBackgroundColor] = useState("#FFFFFF");
  const [accentColor, setAccentColor] = useState("#0EA5E9");
  const [fontFamily, setFontFamily] = useState("微软雅黑");
  const [logoPosition, setLogoPosition] = useState<BrandKit["logo_position"]>("top-right");
  const [stylePrompt, setStylePrompt] = useState("极简政企汇报风，大留白，高对比度信息卡片");
  const [forbidden, setForbidden] = useState("水印, 模糊小字, 霓虹渐变");
  const [saving, setSaving] = useState(false);

  const load = () => {
    apiV2
      .listBrandKits()
      .then((res) => setKits(res.items))
      .catch((err) => onNotify(err.message, true));
  };

  useEffect(() => {
    if (open) load();
  }, [open]);

  if (!open) return null;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      await apiV2.upsertBrandKit({
        name: name.trim(),
        main_color: mainColor,
        secondary_color: secondaryColor,
        background_color: backgroundColor,
        accent_color: accentColor,
        font_family: fontFamily,
        logo_position: logoPosition,
        style_prompt: stylePrompt.trim(),
        forbidden_elements: forbidden
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setName("");
      onNotify("品牌规范已保存到本地资产库！");
      load();
    } catch (err: any) {
      onNotify(err.message, true);
    } finally {
      setSaving(false);
    }
  };

  const handleApply = async (kitId: string) => {
    if (!projectId) return;
    try {
      const updated = await apiV2.applyBrandKit(projectId, kitId);
      onApplied?.(updated);
      onNotify("已将品牌规范套用到当前项目！");
    } catch (err: any) {
      onNotify(err.message, true);
    }
  };

  const handleLogoUpload = async (kitId: string, file: File) => {
    try {
      await apiV2.uploadBrandKitLogo(kitId, file);
      onNotify("品牌 Logo 已上传");
      load();
    } catch (err: any) {
      onNotify(err.message, true);
    }
  };

  const handleMasterPptxUpload = async (kitId: string, file: File) => {
    try {
      const res = await apiV2.uploadBrandKitMasterPptx(kitId, file);
      onNotify(
        `已绑定企业母版「${res.master_pptx_name || file.name}」！导出可编辑版 PPTX 时将直接继承母版背景、页眉页脚与版式尺寸`
      );
      load();
    } catch (err: any) {
      onNotify(err.message || "上传企业 PPTX 母版失败", true);
    }
  };

  const handleRemoveMasterPptx = async (kitId: string) => {
    try {
      await apiV2.removeBrandKitMasterPptx(kitId);
      onNotify("已解绑企业 PPTX 母版");
      load();
    } catch (err: any) {
      onNotify(err.message || "解绑失败", true);
    }
  };

  const handleExtractFromProject = async () => {
    if (!projectId) return;
    setSaving(true);
    try {
      await apiV2.createBrandKitFromProject(projectId);
      onNotify("已将当前项目的配色、风格提示词、正文参考图与版式规则打包为四位一体风格基因！");
      load();
    } catch (err: any) {
      onNotify(err.message || "提取风格基因失败", true);
    } finally {
      setSaving(false);
    }
  };

  const handleImportPackage = async (file: File) => {
    setSaving(true);
    try {
      const kit = await apiV2.importBrandKitPackage(file);
      onNotify(`已成功导入风格基因包：${kit.name}`);
      load();
    } catch (err: any) {
      onNotify(err.message || "导入风格基因包失败", true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-xs">
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2 font-bold text-slate-800">
            <Palette className="h-4 w-4 text-indigo-600" />
            <span>全局品牌规范 & 四位一体风格基因库</span>
          </div>
          <div className="flex items-center gap-2">
            {projectId && (
              <button
                type="button"
                disabled={saving}
                onClick={handleExtractFromProject}
                className="inline-flex items-center gap-1 rounded-lg bg-indigo-50 px-2.5 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" />
                从当前项目提取风格基因
              </button>
            )}
            <label className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
              <Upload className="h-3.5 w-3.5 text-slate-500" />
              导入基因包
              <input
                type="file"
                accept=".json,.stylegene.json"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) handleImportPackage(f);
                }}
              />
            </label>
            <button type="button" onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100">
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="scrollbar-thin grid flex-1 grid-cols-1 gap-4 overflow-y-auto p-5 md:grid-cols-2">
          {/* Existing Kits */}
          <div className="space-y-2.5">
            <div className="text-xs font-bold text-slate-600">已保存规范（{kits.length}）</div>
            {kits.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-200 p-4 text-xs text-slate-400">
                暂无品牌规范，在右侧创建后可在任意项目中一键套用。
              </div>
            )}
            {kits.map((kit) => {
              const isApplied = kit.id === activeBrandKitId;
              return (
                <div
                  key={kit.id}
                  className={`rounded-xl border p-3 ${
                    isApplied ? "border-indigo-500 bg-indigo-50/40" : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {kit.logo_url && (
                        <img src={kit.logo_url} alt="logo" className="h-6 w-6 rounded object-contain" />
                      )}
                      <span className="text-xs font-bold text-slate-800">{kit.name}</span>
                    </div>
                    <div className="flex items-center gap-1">
                      <span className="h-4 w-4 rounded-full border" title="主色" style={{ background: kit.main_color }} />
                      <span className="h-4 w-4 rounded-full border" title="画布底色" style={{ background: kit.background_color || "#FFFFFF" }} />
                      <span className="h-4 w-4 rounded-full border" title="强调色" style={{ background: kit.accent_color }} />
                    </div>
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-[11px] text-slate-500">{kit.style_prompt}</p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-500">
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-semibold">
                      字体：{kit.font_family || "微软雅黑"}
                    </span>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-semibold">
                      Logo：{LOGO_POSITION_LABELS[kit.logo_position] || kit.logo_position}
                    </span>
                    {kit.has_master_pptx && (
                      <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-1.5 py-0.5 font-bold text-emerald-700 ring-1 ring-emerald-200">
                        母版：{kit.master_pptx_name || "已挂载 .pptx"}
                        <button
                          type="button"
                          onClick={() => handleRemoveMasterPptx(kit.id)}
                          title="解绑企业 PPTX 母版"
                          className="ml-0.5 text-emerald-600 hover:text-red-600"
                        >
                          ×
                        </button>
                      </span>
                    )}
                  </div>
                  {(kit.reference_image_url || (kit.page_prompts && Object.keys(kit.page_prompts).length > 0)) && (
                    <div className="mt-2 flex items-center gap-2 rounded-lg bg-slate-50 p-1.5">
                      {kit.reference_image_url && (
                        <img
                          src={kit.reference_image_url}
                          alt="参考图"
                          className="h-9 w-16 shrink-0 rounded border border-slate-200 object-cover"
                        />
                      )}
                      <div className="min-w-0 text-[10px] text-slate-500">
                        <div className="font-semibold text-slate-700">四位一体风格基因</div>
                        <div>
                          {kit.reference_image_url ? "含正文视觉参考图" : "纯色板提示词"}
                          {kit.page_prompts && Object.keys(kit.page_prompts).length > 0
                            ? ` · ${Object.keys(kit.page_prompts).length} 类页型模板`
                            : ""}
                        </div>
                      </div>
                    </div>
                  )}
                  <div className="mt-2.5 flex items-center justify-between">
                    <div className="flex items-center gap-2.5">
                      <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] font-semibold text-slate-600 hover:text-indigo-600">
                        <Upload className="h-3 w-3" /> Logo
                        <input
                          type="file"
                          accept="image/png,image/jpeg,image/webp,image/gif"
                          className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (f) handleLogoUpload(kit.id, f);
                          }}
                        />
                      </label>
                      <label
                        title="上传公司官方空白 .pptx 母版，导出可编辑版 PPTX 时直接继承母版背景、页眉页脚与版式尺寸"
                        className="inline-flex cursor-pointer items-center gap-1 text-[11px] font-semibold text-emerald-700 hover:text-emerald-800"
                      >
                        <Upload className="h-3 w-3" /> 企业母版(.pptx)
                        <input
                          type="file"
                          accept=".pptx"
                          className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (f) handleMasterPptxUpload(kit.id, f);
                          }}
                        />
                      </label>
                      <a
                        href={apiV2.getBrandKitExportUrl(kit.id)}
                        download={`${kit.id}.stylegene.json`}
                        className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-600 hover:text-indigo-600"
                        title="导出为可分享的 .stylegene.json 风格基因包"
                      >
                        <Download className="h-3 w-3" /> 导出基因包
                      </a>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {onSelectForTrial && (
                        <button
                          type="button"
                          onClick={() => {
                            onSelectForTrial(kit.id);
                            onNotify("已选用该品牌规范作为试跑候选（尚未保存），可先在右侧试跑效果图");
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-bold text-indigo-700 hover:bg-indigo-100"
                        >
                          用作试跑候选
                        </button>
                      )}
                      {projectId && (
                        <button
                          type="button"
                          onClick={() => handleApply(kit.id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-indigo-700"
                        >
                          {isApplied && <Check className="h-3 w-3" />}
                          {isApplied ? "已套用" : "直接套用到项目"}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            await apiV2.deleteBrandKit(kit.id);
                            onNotify(`已删除品牌规范：${kit.name}`);
                            load();
                          } catch (err: any) {
                            onNotify(err.message || "删除品牌规范失败", true);
                          }
                        }}
                        className="rounded-lg p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* New Brand Kit Form */}
          <form onSubmit={handleCreate} className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5">
            <div className="text-xs font-bold text-slate-700">新建品牌规范</div>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="规范名称（如：浪潮云洲·深蓝工业风）"
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              required
            />
            <div className="grid grid-cols-4 gap-2 text-[11px]">
              <label className="flex flex-col gap-1">
                <span>主色</span>
                <input type="color" value={mainColor} onChange={(e) => setMainColor(e.target.value)} className="h-7 w-full" />
              </label>
              <label className="flex flex-col gap-1">
                <span>画布底色</span>
                <input type="color" value={backgroundColor} onChange={(e) => setBackgroundColor(e.target.value)} className="h-7 w-full" />
              </label>
              <label className="flex flex-col gap-1">
                <span>辅助文字</span>
                <input type="color" value={secondaryColor} onChange={(e) => setSecondaryColor(e.target.value)} className="h-7 w-full" />
              </label>
              <label className="flex flex-col gap-1">
                <span>强调色</span>
                <input type="color" value={accentColor} onChange={(e) => setAccentColor(e.target.value)} className="h-7 w-full" />
              </label>
            </div>
            <div className="grid grid-cols-2 gap-2 text-[11px]">
              <label className="flex flex-col gap-1">
                <span className="font-semibold text-slate-600">导出默认字体</span>
                <select
                  value={fontFamily}
                  onChange={(e) => setFontFamily(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  {FONT_OPTIONS.map((f) => (
                    <option key={f} value={f}>
                      {f}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-semibold text-slate-600">Logo 贴图位置</span>
                <select
                  value={logoPosition}
                  onChange={(e) => setLogoPosition(e.target.value as BrandKit["logo_position"])}
                  className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  {(Object.keys(LOGO_POSITION_LABELS) as BrandKit["logo_position"][]).map((pos) => (
                    <option key={pos} value={pos}>
                      {LOGO_POSITION_LABELS[pos]}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <textarea
              value={stylePrompt}
              onChange={(e) => setStylePrompt(e.target.value)}
              rows={3}
              placeholder="全局视觉风格 Prompt"
              className="w-full rounded-lg border border-slate-300 bg-white p-2 text-xs"
            />
            <input
              value={forbidden}
              onChange={(e) => setForbidden(e.target.value)}
              placeholder="禁用元素（逗号分隔）"
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <button
              type="submit"
              disabled={saving}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-slate-900 py-2 text-xs font-bold text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" /> 保存品牌规范
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
