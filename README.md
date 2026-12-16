# Gemini PPT Studio

基于 **Google Gemini 4 (`gemini-4-hydrogen` / `gemini-3.5-flash-lite`) + Nano Banana 3 (`gemini-nano-banana-3`)** 的纯 Gemini 一站式多模态 AI PPT 引擎、CLI 自动化流水线与本地 Web 工作台。

深度复刻并升级了「AI 整页生图 PPT + 后处理可编辑化」架构，充分利用 Gemini Interactions API (`v1beta`) 的原生结构化输出、Google Search 实时联网、原生硬蒙版局部编辑（`base_image + mask`）、4K 超分与分层 SVG 能力。

---

## 核心特性

1. **① 主题一键生成成套 PPT**：支持 Google Search 联网检索，结构化生成大纲、详实内容卡片与独立页面排版提示词（与全局配色解耦）；批量生图时自动锁定视觉基因、统一色板，并采用**章节过渡页一母多子复用**确保整套不跑偏。
2. **② 长文本 / Markdown / Word (`.docx`) 无损拆分**：`python-docx` 还原标题层级与 Markdown 表格，按 6000 字无损切片拆分为成套页面，自动剥离配图/排版建议并合成目录页。
3. **③ PDF / 截图原稿双通保图美化**：PyMuPDF 渲染每页原稿 → 第一通 Gemini 同步提取排版文案（过滤照片内部 LED/横幅文字）并裁切真实照片/科研图/Logo（剔除通用图标）→ Nano Banana 3 创意重排 → 第二通定位新图坐标，Canvas/Pillow **无损圆角贴回原始高清配图（PhotoRestore）**。
4. **④ 单页精修工作台**：
   - **硬蒙版涂抹精修**：红笔涂抹生成二值 PNG mask，调用 Nano Banana 3 原生 `base_image + mask` 局部重绘 + 本地羽化零漂移合成（非涂抹区 0 像素漂移）。
   - **OCR 识字改字 / 一键换色 / 提取纯净底图 / 4K 原生超分 / 原生分层 SVG**。
5. **⑤ 参考图 / PDF 风格克隆**：上传参考长图或参考 PDF（自动拼装前 10 页），Gemini 并行提取背景明暗、三色色板、Art Director 视觉 DNA 以及各页型（封面/目录/过渡/正文/结束）切片坐标；生图时按当前页型精准裁切参考图，并严格排除参考图 Logo/水印/文字。
6. **效果图逆向重建（原生可编辑）**：把已经渲染好的整页效果图**逆向拆解成 100% 原生 PPT 元素**——
   - VLM 从效果图 + OCR 文字清单逆向出结构化版式蓝图（卡片/胶囊/色条/表格/文本/图标/照片，0~1000 归一化坐标）；
   - 像素测量几何（边界扫描）并采样真实填充色、描边色、圆角半径；检测多色标题并按像素切分 `runs`；
   - 局部无痕去字生成干净底图（照片页自动回退 AI 硬蒙版修复），未被原生元素覆盖的插画/照片留在底图层；
   - `python-pptx` 组装原生 AutoShape、`<a:tbl>` 表格与文本框，OCR 清单为唯一文案真相（漏字自动补录、杜撰文字自动剔除）。
7. **文字可编辑版 PPTX 导出管线**：
   - **Gemini 结构化 OCR + 艺术字判定（`is_artistic`）**：自动识别 3D/笔刷艺术主标保留像素，普通标题与正文转为可编辑文本框。
   - **像素级排版还原**：采样外框背景色与墨水前景色、收紧 bbox、单行多色标题自动拆分 `runs`、竖排中文 `eaVert`、多行正文聚类与行距反推。
   - **防幻觉两段式无痕擦字**：边缘采样梯度预覆盖 → Nano Banana 3 硬蒙版精擦 → 逐框像素差异校验（发现 AI 幻觉自动平滑回退本地梯度）→ 羽化圆角贴回原 2K 图。
   - **`python-pptx` 原生组装 + OOXML 封面缩略图注入**（同时内置图片版 PPTX 与 PDF 极速导出）。

---

## 快速开始

### 1. 配置 Gemini API Key

复制 `.env.example` 为 `.env` 并填入 `GEMINI_API_KEY`（或在 Web 界面右上角「模型设置」中填写）：

```bash
cp .env.example .env
# 编辑 .env，设置 GEMINI_API_KEY=AIza...
```

也可以通过 CLI 持久化配置：

```bash
.venv/bin/gemini-ppt config --api-key "YOUR_GEMINI_API_KEY"
```

### 2. 启动本地 Web 工作台

```bash
.venv/bin/gemini-ppt serve --port 8765
```

浏览器打开 **http://127.0.0.1:8765** 即可使用完整可视化工作台（前端已预构建到 `web/dist`；如需开发热更新，可在 `web/` 目录运行 `npm run dev`）。

### 3. 命令行 / Agent 自动化流水线（无需浏览器）

```bash
# 一键端到端：主题 -> 大纲 -> 成套 2K 生图 -> 文字可编辑版 PPTX
.venv/bin/gemini-ppt pipeline "2026年具身智能机器人商业化趋势" --pages 8 --style 简洁商务 --mode editable_pptx

# 挂载参考风格 PDF 克隆整套设计
.venv/bin/gemini-ppt pipeline "Q4 战略复盘" --pages 10 --ref ./my_style_reference.pdf

# 分步执行（支持 Word / Markdown / PDF 导入）
.venv/bin/gemini-ppt split ./report.docx --style 政企汇报
.venv/bin/gemini-ppt import-pdf ./old_slides.pdf --style 科技未来
.venv/bin/gemini-ppt clone-style <PROJECT_ID> ./ref_deck.pdf
.venv/bin/gemini-ppt generate <PROJECT_ID>
.venv/bin/gemini-ppt export <PROJECT_ID> --mode editable_pptx
```

---

## 目录结构

```text
gemini-ppt-studio/
├── ppt_engine/
│   ├── config.py          # 环境变量与持久化模型配置
│   ├── schemas.py         # Pydantic v2 领域模型 & Gemini Structured Output Schema
│   ├── prompts.py         # 完整提示词工程库（12种预设、5类页型协议、保图重排、反彩虹卡等）
│   ├── gemini_client.py   # google-genai Interactions API (v1beta) 统一封装
│   ├── image_ops.py       # Pillow/NumPy 视觉后处理（色板、PhotoRestore、防幻觉擦字、像素OCR精修）
│   ├── parsers.py         # Word(.docx) 转 Markdown、PDF 渲染与参考长图拼接、6000字无损切片
│   ├── workflow.py        # 五大核心工作流 + 单页精修编排引擎
│   ├── export_pptx.py     # 文字可编辑 PPTX（OCR+擦字+原生文本框+封面缩略图）/ 图片PPTX / PDF
│   ├── storage.py         # 本地项目与媒体文件存储
│   └── cli.py             # Typer + Rich 命令行入口 (`gemini-ppt`)
├── server.py              # FastAPI 后端（REST + 后台异步任务轮询 + 静态前端托管）
├── web/                   # React 19 + Vite + Tailwind v4 工作台前端
└── tests/                 # pytest 单元测试与端到端 API/PPTX 验收测试
```
