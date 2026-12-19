# Spec v1：开源对标改造清单 &「模板 + AI 插画混合引擎」规划

> 状态：Draft（待评审拍板） ｜ 上位约束：[constitution.md](./constitution.md)

---

## 一、目标与非目标

### 目标（In-Scope）
1. 对标 GitHub 头部开源方案（`Presenton`、`PPTAgent`、`oil-slide`、`pptx-svg`），补齐 `gemini-ppt-studio` 在**傻瓜化 UX**、**真·可编辑率**、**QA 自动修复闭环**与**公网就绪度**上的核心差距。
2. 规划下一代 **「模板 + AI 插画混合引擎」（Hybrid Template Engine v1）**：用确定性版式模板承载 80% 的结构化内容页，仅将封面主视觉与透明插画交给 AI 生图，大幅降本提速并彻底消除擦字残影。

### 非目标（Out-of-Scope）
- 本阶段不开发完整的自由画布 PPT 在线编辑器（如 Canva 全量拖拽/动画时间轴）。
- 本阶段不直接实现支付网关与微信登录代码（仅预留架构边界与接口契约）。
- 不删除现有的 `native_restyle_pptx`、`poster_layer_pptx`、`reconstruct_pptx`、`editable_pptx` 管线；全部保留并收纳至「高级导出」。

---

## 二、GitHub 开源对标改造清单

| 对标项目 | 借鉴的核心设计 | 当前系统现状 | 改造动作 | 优先级 | 验收标准 |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **Presenton** (`presenton/presenton`) | 傻瓜化线性流程 + 隐藏底层技术参数 | 导出弹窗 8 选 1、设置页暴露模型/并发/错峰、首屏缺示范模板 | 导出收口为 **3 个场景选项**（可编辑 PPTX / 定稿零跑版 PPTX / 审阅 PDF+提词卡）；其余折入「高级导出」；设置页增加「极速/均衡/顶级」三档预设；首屏增加 3 个一键体验模板 | **P0** | 新手无需理解 `SVG`/`OCR`/`硬蒙版` 即可 3 步完成创建→生成→导出 |
| **Presenton** | HTML/CSS 确定性排版 + 主题变量（Token） | 目前结构页依赖 LLM 手写 SVG 或 `hybrid_composer` 硬编码布局 | 新增 **Layout DSL + 主题 Token**，先落地 8 套高频商业版式（封面、目录、KPI 总览、对比表、三/四柱卡片、流程时间轴、左图右文、结束页） | **P0** | 8 套版式均支持浅色/深色主题与 `16:9` / `4:3`，文本 100% 为 PPT 原生文本框 |
| **PPTAgent** (`icip-cas/PPTAgent`) | 生成 → 渲染 → 视觉审稿 → **自动修复**闭环 | 已有 `qa-audit` 体检拼图与告警，但仅展示报告，需用户手动重绘 | 新增 `auto_fix_page_issues()`：针对 `layout_overflow` / `low_contrast` 自动执行缩字号、精简换行、切换宽松版式并复检 | **P1** | 对模拟溢出页面触发一键修复后，字号/换行自动调整且 QA 告警清零或明确报告原因 |
| **oil-slide** (`oil-oil/oil-slide`) | 视觉/封面页先行 + 结构页原生重建 | `auto` 路由已在 `render_router.py`，但前端仍暴露 4 个 `render_mode` | 保持 `auto` 为唯一默认入口；仅在「单页精修 → 高级」保留手动切换渲染模式 | **P1** | 主工作台卡片默认不再展示技术性模式标签，改为人话状态（如「原生表格」「视觉海报」） |
| **pptx-svg** (`t-ujiie-g/pptx-svg-ai-demo`) | 浏览器内点选元素直接改字/改色 | `SlideStudioModal` 偏重位图涂抹蒙版与 OCR 替换 | 对「模板引擎页」提供**表单/点选式即时改字**（改完毫秒级重渲预览，不调生图 API，0 Token） | **P2** | 修改模板页标题/卡片文案后，无需重新生图即可实时更新预览与导出 PPTX |

---

## 三、「模板 + AI 插画混合引擎」v1 架构规划

### 3.1 核心思路：80 / 20 分工
- **80% 结构化信息页（零残影、毫秒级、极低成本）**：
  - 由 **LLM（文本模型）** 输出严格校验的 `TemplateSlideSpec` JSON（选择版式 ID + 填充标题、要点、KPI、表格、脚注）。
  - 由 **确定性渲染器** 同步输出两份结果：
    - **浏览器实时预览**：HTML/CSS 卡片组件（所见即所得，改字零成本）。
    - **导出交付**：`python-pptx` 原生形状、原生表格、原生文本框（100% 可编辑，文件仅数百 KB）。
- **20% 高视觉页与插画槽位（保持“哇塞感”）**：
  - **封面主视觉 / 章节氛围页**：调用 `Nano Banana / Seedream` 生成无字氛围背景图（`image_slot`）。
  - **复杂概念图 / 2.5D 等轴测配图**：仅在模板包含 `illustration_slot` 时，生成**纯白/透明背景孤立插画**，自动裁边后嵌入模板指定槽位。

```mermaid
flowchart LR
    A["用户主题 / 文档 / 旧PPT"] --> B["大纲与内容结构化<br/>(LLM JSON)"]
    B --> C{"页面分工路由<br/>(render_router)"}
    C -->|"80% 内容/表格/KPI/流程"| D["TemplateSlideSpec<br/>(选版式 + 填槽位)"]
    C -->|"20% 封面/概念插画"| E["AI 生图<br/>(无字背景 / 透明RGBA插画)"]
    E --> D
    D --> F["浏览器即时预览<br/>(HTML/Tailwind)"]
    D --> G["原生 PPTX 编译<br/>(python-pptx)"]
    G --> H["QA 自动检查与修复<br/>(防溢出 / 对比度 / 备注)"]
```

### 3.2 统一数据契约：`TemplateSlideSpec`（草案）
```json
{
  "layout_id": "kpi_cards_3",
  "theme_id": "business_blue",
  "header": {
    "kicker": "核心成效",
    "title": "智能化巡检让隐患发现时效提升 4.2 倍",
    "subtitle": "覆盖 14 路定点视频与空地协同装备"
  },
  "slots": {
    "cards": [
      { "metric": "96.4%", "label": "识别准确率", "detail": "6 类典型故障联合判研" },
      { "metric": "< 60s", "label": "发现到派单", "detail": "定-空-地三级联动闭环" },
      { "metric": "-38%", "label": "人工巡检工时", "detail": "替代高危区夜间例行巡检" }
    ],
    "illustration": {
      "enabled": false,
      "prompt": "",
      "asset_url": null
    }
  },
  "footer_note": "数据口径：试点车间 2026 Q3 试运行统计",
  "speaker_notes": "这一页用三个量化指标收口智能化改造的直接收益。"
}
```

### 3.3 首批 8 套高频商业版式（MVP）
1. `cover_hero` — 封面页（无字氛围底图 + 大标题 + 副标题 + 汇报人/日期）
2. `toc_grid` — 目录页（4 / 6 项双栏编号卡片）
3. `section_divider` — 章节过渡页（章节号 + 标题 + 导语 + 氛围图槽位）
4. `kpi_cards_3` — 三/四联指标卡（大数字 + 标签 + 说明）
5. `comparison_table` — 原生数据对比表（表头 + 行数据 + 底部结论条）
6. `process_timeline` — 3~5 步横向流程图/时间轴（节点徽章 + 连线 + 要点）
7. `split_media_text` — 左图右文 / 左文右图（嵌入透明 RGBA 插画或原稿照片）
8. `closing_cta` — 结束页（3 条行动建议 / 请批事项 + 致谢）

---

## 四、关键行为规范（EARS 语法）

1. **零配置首跑**：`WHEN` 用户首次打开公网版或未选择高级参数 `THEN THE SYSTEM SHALL` 使用托管默认配置直接完成主题大纲、排版生成与「可编辑版 PPTX」导出，且界面不出现模型名/并发数/硬蒙版等底层术语。
2. **模板页即时编辑**：`WHEN` 用户修改模板页的标题、要点、KPI 或表格单元格 `THEN THE SYSTEM SHALL` 立即更新页面预览并在下次导出时写入原生 PPTX，不触发 AI 生图调用。
3. **文本溢出自动兜底**：`WHEN` 某槽位文本超出版式安全字数或 QA 检测到 `layout_overflow` `THEN THE SYSTEM SHALL` 先尝试自动缩小字号至下限（正文不小于 11pt），仍溢出时自动切换为更宽松的版式或拆分为两页，并向用户记录提示。
4. **插画槽位安全降级**：`WHEN` AI 插画生成失败或超时 `THEN THE SYSTEM SHALL` 保留已渲染的原生文字与结构卡片，将插画槽位优雅折叠为纯文本留白版式，不得阻塞整套 PPT 导出。
5. **向后兼容**：`WHEN` 用户打开已有旧项目（纯海报/SVG/重建页） `THEN THE SYSTEM SHALL` 保持原有预览与「高级导出」全部可用，不强制迁移或破坏旧数据。

---

## 五、分阶段实施任务清单（Tasks）

### Phase 1：傻瓜化 UX 收口 + 模板引擎 MVP（本地验证）
- [x] **T1.1** 前端导出弹窗从 8 选 1 收口为 3 个场景卡片 + 可折叠「高级导出选项」
- [x] **T1.2** 设置弹窗新增「极速省钱 / 均衡推荐 / 顶级画质」三档预设，隐藏底层滑块至「高级」
- [x] **T1.3** 创建页新增 3 个一键体验示范模板（高管汇报 / 方案提案 / 培训课件）
- [x] **T1.4** 后端新增 `ppt_engine/template_engine.py`（定义 `TemplateSlideSpec`、校验器与 8 套版式的 `python-pptx` 原生渲染器）
- [x] **T1.5** 前端新增对应的 React 预览组件（`TemplateSlideRenderer.tsx`），实现浏览器实时改字零 Token 预览
- [x] **T1.6** 补充单元测试：8 套版式浅色/深色/溢出兜底与 `.pptx` 回读校验

### Phase 2：PPTAgent 式自动质检修复闭环
- [x] **T2.1** 在 `template_engine.py` 增加确定性排版体检（字数超限、表格列宽过窄/行数过多、插画缺失、对比度不足）
- [x] **T2.2** 实现 `auto_fix_slide_overflow()`：自动折叠缺失插画 → 标题后半句下移副标题 → 切换宽松版式 → 仍超限标记 `split_suggested`
- [x] **T2.3** 工作台增加醒目的「一键体检并修复」按钮，展示修复前后告警数与操作对比

### Phase 3：公网发布基础设施（SaaS 准备）
- [ ] **T3.1** 抽离存储接口（`LocalStore` / `Postgres + S3/R2`）与签名 URL 鉴权
- [ ] **T3.2** 后台任务迁至队列（Redis + Worker），支持跨重启恢复与并发限流
- [ ] **T3.3** 接入账号体系、免费试用额度、积分预扣/失败自动退回，并保留「BYOK 自带 Key」模式
- [ ] **T3.4** 将 `ReviewShareModal` 升级为只读公开分享短链（裂变入口）
