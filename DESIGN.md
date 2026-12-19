---
name: Gemini PPT Studio Design System
version: 1.0.0
stack: React 19 + TypeScript + Tailwind CSS v4 + Lucide Icons
palette:
  canvas: "#F6F8FC"
  surface: "#FFFFFF"
  surface_subtle: "#F8FAFC"
  border: "#E2E8F0"
  ink: "#0F172A"
  ink_muted: "#475569"
  ink_subtle: "#64748B"
  primary: "#4F46E5"
  primary_hover: "#4338CA"
  success: "#059669"
  warning: "#D97706"
  danger: "#DC2626"
radius:
  card: "16px"
  control: "12px"
  badge: "9999px"
typography:
  heading_weight: "800 / 900"
  body_min_size: "12px"
  badge_min_size: "10px"
a11y:
  min_body_contrast: "4.5:1"
  focus_ring: "ring-2 ring-indigo-500/20 border-indigo-500"
---

# Gemini PPT Studio — UI 设计契约 (`DESIGN.md`)

> 本文件作为前端所有迭代的单一视觉约束，避免跨会话改出不一致的圆角、色板与按钮层级。

## 1. 设计气质（Domain & Tone）
- **定位**：克制、专业、清晰的商业演示文稿工作台（参考 Linear / Gamma / Notion 的留白与信息层级）。
- **核心原则**：**渐进披露（Progressive Disclosure）**——默认首屏只给用户做决策所需的最少选项，底层工程参数全部收纳进「高级」折叠区。

## 2. 层级与交互规则
1. **单屏主次分明**：每个弹窗或页面区域最多突出 **1 个主 CTA 按钮**（Primary Indigo 或 Export Emerald），次要动作使用描边/浅底。
2. **用场景命名，不用技术术语**：
   - ✅ 「可编辑 PPTX（推荐）」「极速省钱 / 均衡推荐 / 顶级画质」
   - ❌ 把 `OCR`、`hard mask`、`native_restyle`、`stagger_seconds` 平铺在默认视图
3. **空状态与反馈完整**：
   - 每个异步操作必须有 loading 禁用态、成功/失败 Toast；
   - 空白项目或初次打开必须提供**一键体验入口**（示范模板），避免用户面对空白输入框不知所措。
4. **可访问性与一致性**：
   - 正文对比度优先使用 `slate-700/800/900`（浅底）或 `slate-100/200`（深底）；
   - 输入框/按钮统一圆角 `rounded-xl`，主卡片统一 `rounded-2xl`，所有交互控件保留清晰的 focus 边框与禁用透明度（`disabled:opacity-45`）。

## 3. 明确禁止的反模式（Anti-Patterns）
- 禁止在工具型界面堆砌花哨彩虹渐变背景或发光霓虹装饰。
- 禁止在导出/设置默认视图平铺超过 4 个并列技术选项。
- 禁止无 `try/catch` 反馈的静默失败操作。
- 禁止使用 `text-slate-300` 作为浅色背景上的可读说明文字。
