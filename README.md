# Gemini PPT Studio

基于 **Google Gemini 4 (`gemini-4-hydrogen` / `gemini-3.5-flash-lite`) + Nano Banana 3 (`gemini-nano-banana-3`)**，并原生支持无缝切换 **火山引擎方舟（DeepSeek + Doubao-Seed + Seedream）** 的一站式多模态 AI PPT 解决方案工作台、混合原生分层引擎与 CLI 自动化流水线。

融合了 **「80% 零成本原生可编辑模板 + 20% AI 视觉高光精绘」** 的现代工程化 PPT 工作流：既能 0 秒实时预览并导出 **100% 原生可编辑 PowerPoint 形状/表格/文本框（零底图文字残影）**，又能按需调用生图模型完成封面海报、2.5D 透明 RGBA 独立架构插画与局部硬蒙版精修。

---

## 核心特性

1. **多源资料篮 + 方案 3 问对齐门禁（Context Basket & Briefing Gate）**
   - 支持一次性拖入多份异构参考资料（`.docx` / `.pdf` / `.md` / `.txt` / `.csv`）及真实系统截图/现场照片（`.png` / `.jpg` / `.webp`）；
   - 0 Token 毫秒级提取核心量化指标锚点，自动生成 **3 问对齐卡**（汇报立场、架构版式侧重、全篇锁死的关键数字口径），并将上传的真实截图智能挂载至系统样机展示页。
2. **6 大 GitHub & X 大师 PPT 提示词流派（Skills 单一事实源融合）**
   - 内置 `skills/*/SKILL.md` 标准技能包（同时兼容 Antigravity / Claude Code / Cursor / WorkBuddy 调用与 Web 工作台热加载）：
     - `mckinsey-scqa`（麦肯锡金字塔 SCQA 战略汇报）
     - `apple-bento-keynote`（苹果发布会 Bento 便当盒路演）
     - `guizang-swiss-editorial`（归藏瑞士国际主义编辑部网格）
     - `qiaomu-anti-slop`（向阳乔木 Anti-Slop 极简论断体）
     - `industrial-25d-blueprint`（政企/工业智能 2.5D 原生分层蓝图）
     - `feynman-story-course`（费曼沉浸式故事教学课件）
3. **80/20 混合原生模板引擎（10 种高阶版式 + 企业 `.pptx` 母版继承 + 0-Token QA 自愈）**
   - 拆页/生成大纲后 **0 秒渲染全部幻灯片原生排版预览**，涵盖封面、目录、章节过渡、双栏/三栏卡片、KPI 指标卡、对比矩阵表格、里程碑时间轴、**多层总体架构栈（`architecture_stack`）** 与 **真实系统截图浏览器样机页（`screenshot_showcase`）** 等 10 种原生版式；
   - **企业 `.pptx` 母版继承**：品牌规范库支持上传企业自有 `.pptx` 母版文件，原生导出直接继承母版 Slide Master 的 Logo、页眉页脚与主题字体；
   - **确定性 QA 自动体检与修复闭环**：毫秒级检测字号过小、行数溢出、对比度不足并一键压缩冗余前缀与超长标题。
4. **故事线看板（Storyline Board）与全篇口径一致性副驾（Consistency Copilot）**
   - 一键切换 **4 列全篇缩略图看板视图**，宏观审视 Action Title 叙事流、拖拽调序，自动巡检连续 3 页同构版式疲劳与文字墙超载；
   - 跨页扫描同一核心指标（总投资、工期、路数/台套数、百分比）的前后数字冲突及专有名词混用，支持全篇一键批量对齐替换（含备注讲稿）。
5. **真·原生分层 PPTX 与多管线导出**
   - **原生可编辑 PPTX（推荐）**：直接由混合模板引擎或分层 SVG / 混合透明 RGBA 图层编译为 100% PowerPoint 原生 AutoShape、`<a:tbl>` 表格与文本框；
   - **PDF / 截图原稿双通保图美化（PhotoRestore）**、**参考图/PDF 视觉基因克隆**、**效果图 VLM 逆向重建** 与 **两段式防幻觉无痕擦字导出**；
   - **单页精修工作台**：支持红笔硬蒙版局部重绘（非涂抹区 0 像素漂移）、OCR 识字改字、一键换色、4K 超分与分层 SVG 转换。

---

## 快速开始

### 1. 安装依赖与配置 API Key

确保使用 **Python 3.11+**（推荐 `uv` 或 `venv`），复制 `.env.example` 为 `.env` 并填入 `GEMINI_API_KEY` 或火山方舟 `ARK_API_KEY`（也可启动后直接在 Web 界面右上角「模型设置」中配置）：

```bash
cp .env.example .env
# 编辑 .env，填入 GEMINI_API_KEY=... 或切换 LLM_PROVIDER=volcengine 并填入 ARK_API_KEY=...
```

### 2. 启动本地 Web 工作台

```bash
# 方式 A：通过 CLI 启动
.venv/bin/gemini-ppt serve --port 8765

# 方式 B：直接通过 uvicorn 启动
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

浏览器打开 **http://127.0.0.1:8765** 即可使用完整可视化工作台（前端产物已预构建在 `web/dist`；如需前端开发调试，可在 `web/` 目录运行 `npm install && npm run dev`）。

### 3. 命令行 / Agent 自动化流水线

```bash
# 一键端到端：主题 -> 大纲 -> 成套高清生图 -> 可编辑 PPTX
.venv/bin/gemini-ppt pipeline "2026年具身智能机器人商业化趋势" --pages 8 --style 简洁商务 --mode editable_pptx

# 分步导入 Word / Markdown / PDF 并导出
.venv/bin/gemini-ppt split ./report.docx --style 政企汇报
.venv/bin/gemini-ppt import-pdf ./old_slides.pdf --style 科技未来
.venv/bin/gemini-ppt generate <PROJECT_ID>
.venv/bin/gemini-ppt export <PROJECT_ID> --mode native_layered_pptx
```

---

## 目录结构

```text
gemini-ppt-studio/
├── ppt_engine/
│   ├── config.py              # 环境变量与持久化双引擎（Gemini / 火山方舟）配置
│   ├── schemas.py             # Pydantic v2 领域模型 & Structured Output Schema
│   ├── security.py            # SSRF/Fake-IP 校验、安全 XML 解析、路径与上传大小防线
│   ├── skill_registry.py      # skills/*/SKILL.md 热加载注册表（单一事实源）
│   ├── solution_briefing.py   # 多源资料篮解析、方案 3 问门禁与真实截图自动挂载
│   ├── template_engine.py     # 10 种原生 PPTX 版式渲染器、企业母版继承与 0-Token QA 自愈
│   ├── deck_consistency.py    # 故事线叙事体检、跨页数字/术语冲突扫描与安全批量替换
│   ├── prompts.py             # 12 种预设风格、页型协议与技能规则注入器
│   ├── gemini_client.py       # Google GenAI Interactions API (v1beta) 封装
│   ├── ark_client.py          # 火山引擎方舟（DeepSeek / Doubao-Seed / Seedream）适配器
│   ├── hybrid_composer.py     # 混合分层（原生表格卡片 + 透明 RGBA 独立插画）合成器
│   ├── svg_to_pptx.py         # 分层 SVG 转 100% 原生 PowerPoint 形状编译器
│   ├── reconstruct.py         # 整页效果图 VLM 逆向原生重建管线
│   ├── export_pptx.py         # 多管线 PPTX / PDF 并发导出器
│   ├── workflow.py            # 核心创作工作流与单页精修编排引擎
│   ├── routes_v2.py           # Brand Kit 品牌库（含企业母版）、SSE 任务流、工程包导入导出
│   ├── storage.py             # 本地原子化项目与品牌资产存储
│   └── cli.py                 # Typer + Rich 命令行入口 (`gemini-ppt`)
├── skills/                    # 6 大 PPT 大师提示词流派 + ppt-studio 标准 Agent Skills
├── workbuddy-skills/          # WorkBuddy 专用分镜架构师技能包与桥接脚本
├── specs/                     # SDD 架构宪章与混合模板引擎技术规范
├── DESIGN.md                  # Web 工作台设计系统规范（Swiss Precision Light）
├── server.py                  # FastAPI 后端服务入口
├── web/                       # React 19 + TypeScript + Vite + Tailwind CSS v4 前端工作台
└── tests/                     # pytest 全链路单元测试、安全回归与 API 验收测试
```
