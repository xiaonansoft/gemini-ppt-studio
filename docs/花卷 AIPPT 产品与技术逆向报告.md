# 花卷 AIPPT（ai.pptcool.com）产品与技术逆向报告

> **调研方式**：基于已登录 `https://ai.pptcool.com/` 的 Ego Lite 浏览器，结合真实登录态页面遍历、DOM/IndexedDB 实测、Network 抓包（已脱敏 Cookie/Token）以及前端 Vite Bundle 静态逆向分析完成。
> **调研时间**：2026-12-18

---

## 一、登录态页面与路由地图

### 1.1 路由架构特征
花卷 AIPPT 采用 **状态驱动的单页应用（State-Driven React + Vite SPA）**，核心主入口始终停留在 `https://ai.pptcool.com/`，侧边栏切换、编辑器进入、个人中心、充值、案例广场等均通过 React 内部状态 + 24 个按需懒加载 Chunk（`React.lazy`）+ Modal 抽屉实现，而非传统多 URL 路由。

### 1.2 完整功能导航与模块映射表

| 区域 | 菜单 / 入口名称 | 底层模块（Lazy Chunk） | 核心功能与数据来源 |
| :--- | :--- | :--- | :--- |
| **左侧主导航** | **开始创作** | `index.js` + `PptSetManager.js` | 双主模式切换：**单页 PPT 美化** / **成套 PPT 创作**（主题生成、PDF 原稿优化、空白新建、文本/Word 拆分）+ 底部**精品案例广场**（188 套案例，8 大分类） |
| **左侧主导航** | **我的成套 PPT** | `PptSetManager.js` | **纯本地优先存储**（`IndexedDB: PptFixerDB v2` + `localStorage: ppt_manager_draft`），点击不触发后端请求；支持手动「备份到云端」 |
| **左侧主导航** | **我的单页 PPT** | `InfographicView.js` | 单页智图创作台与历史作品库，含回收站（`RecycleBinModal.js`）及单页自动云备份开关（`CloudSpace/space_list?biz_type=2`） |
| **左侧主导航** | **云备份（NEW）** | `CloudBackupSpace.js` | 云端空间容量管理、成套项目备份（`biz_type=1`）、单页备份（`biz_type=2`）、扩容套餐订阅（`CloudSpace/plan_list`） |
| **左侧主导航** | **企业用户专区** | `CompanyManager.js` | 企业组织架构管理、分组/成员审批、企业灵石池统一划拨（`AiCompany/*`） |
| **左侧底部** | **下载中心** | `DownloadCenter.js` | **异步元素分层 PPTX（Codia）任务队列与下载列表**（`AigeminipptCodia/get_user_tasks`） |
| **左侧底部** | **操作教程** | `TutorialView.js` | 图文/视频使用指南 |
| **顶部导航栏** | **系统公告 / 通知中心** | `MajorUpdateModal.js` | 公告弹窗（`Announcement/latest`）与 5 类站内信通知（云备份空间、案例中心、案例克隆、系统通知、发票中心） |
| **顶部导航栏** | **邀请好友赚 100 灵石** | `InviteModal.js` | 微信裂变邀请码与 10% 充值分销返佣 |
| **顶部导航栏** | **充值灵石（余额展示）** | `RechargeModal.js` | 4 档修仙命名套餐（练气/筑基/结丹/元婴）+ 微信/支付宝扫码支付 + 算力券兑换（`CdkeyModal.js`） |
| **顶部导航栏** | **个人中心（用户头像）** | `UserCenter.js` | 5 个子面板：**账号概览**（含 11 类精确灵石收支明细 `UserCenter/gold_log_list`）、**充值订单**、**发票中心**、**邀请好友**、**商务合作** |
| **案例广场内部** | **市场 / 收藏 / 已购 / 我的作品 / 案例收益** | `PptSetManager.js` + `StyleLibrary.js` | 创作者提交成套案例审核（`CaseCenter/submit_case`）、设定 0~100 灵石克隆定价、查看 `CaseCenter/my_case_earnings` 收益明细 |

---

## 二、核心编辑器前端渲染原理（关键发现）

### 2.1 画布 DOM 实测结论
对「单页 PPT 美化」和「成套 PPT 编辑页」实测 DOM：
- **`<canvas>` 数量**：主编辑态为 **`0`**；仅在用户主动打开**红笔局部重绘（涂抹蒙版）**或客户端 **PDF.js 光栅化切片**时按需创建临时 HTML5 `<canvas>`。
- **`contenteditable` 节点数量**：**`0`**。
- **矢量图形引擎**：**未使用 Fabric.js、Konva.js、Pixi.js**。
- **核心渲染本质**：**「文本卡片表单 + 纯光栅成图预览（`<img>` PNG/WebP/JPEG）」架构**。每一页 PPT 的预览区都是一张由多模态图像模型直接渲染的整页高清图片，而非网页端 DOM/SVG 拼装的在线幻灯片编辑器。

### 2.2 前端技术栈与核心 JS 库清单
- **UI 框架**：React 18/19 + Vite（代码分割为 24 个 Chunk）+ Tailwind CSS + Framer Motion（`vendor-motion`）+ Lucide Icons（`vendor-icons`）+ Markdown 渲染（`vendor-markdown`）。
- **本地离线持久化**：`IndexedDB`（`PptFixerDB` v2 存储成套/单页图片与草稿，`keyval-store` v1 缓存键值）+ `localStorage`（SWR 案例广场缓存、配色偏好、草稿指针）。
- **浏览器端重型文档处理库**：
  - **`pdfjs` + `pdf.worker`**：在浏览器本地直接将用户上传的 PDF 原稿逐页渲染为高分辨率位图，零服务器 PDF 解析压力；
  - **`pptxgenjs` + `jszip`**：在浏览器本地直接打包生成「图片版 PPT」与「图文基础分层 PPT（抹字底图 + 原生文本框）」；
  - **`jspdf` + `html2canvas`**：客户端 PDF 合成与导出。

### 2.3 页内微调操作矩阵
所有页内微调均围绕**「多模态图生图 / 蒙版重绘 / OCR 逆向擦字」**展开：
1. **红笔局部重绘（Mask Inpainting）**：在临时 `<canvas>` 上涂抹蒙版 + 输入修改指令 + 可选上传替换素材图，调用 **Seedream 编辑接口**（`create_chat_info_seedream`）执行局部重绘。
2. **局部改文字 / 擦除文字（`text` / `erase` / `erase_precision`）**：先调用 `baidu_ocr_recognition` 获取文字框，再勾选需要修改或清除的区域，走 `model_id: 25` 专用清字模型或局部重绘。
3. **一键主题换色（Theme Recolor）**：通过 `ColorStudioModal` 选定三色色板，携带原图与色板条重绘。
4. **一键白底重制（White Background Remaster）**：锁定 `isSolidBackground: true, secondary: "#FFFFFF"` 重绘，适配打印或汇报投影。
5. **换图 / 配图素材注入**：每页支持挂接最多 4 张专属配图素材（`添加配图(0/4)`）及独立背景底图（`上传底图`）。
6. **结构编排**：支持修改页面角色（`封面页 / 目录页 / 章节过渡页 / 正文页 / 结束页`）、修改正文/配图提示词、插入新页（文字页/截图页）、调整页面顺序、放大预览、单页重生成。

---

## 三、5 条核心业务链路的 API 协议逆向

花卷 AIPPT 后端采用**双网关架构**：
- **主业务与计费/AI 代理网关（PHP）**：`https://aippt.pptcool.com/aiapi/...`（鉴权方式：`credentials: "include"` Cookie 会话，下述请求均已隐去 Cookie/Token）。
- **轻量视觉/提示词微服务（同源 Node/Edge）**：`https://ai.pptcool.com/api/...`（`credentials: "same-origin"`）。

```mermaid
flowchart LR
    FE["React + Vite SPA<br/>(pdfjs / pptxgenjs / IndexedDB)"]
    PHP["主业务网关<br/>aippt.pptcool.com/aiapi/*"]
    EDGE["同源轻量视觉服务<br/>ai.pptcool.com/api/*"]
    MODELS["多模型路由<br/>Gemini 3.1 Flash Image / Qwen3.5-Flash / Seedream / Baidu OCR / Codia"]

    FE -->|"认证/计费/生图/案例/云备份/Codia"| PHP
    FE -->|"截图读取/参考图分析/单页排版建议"| EDGE
    PHP --> MODELS
    EDGE --> MODELS
```

### 链路 A：案例广场「一键克隆风格」
- **列表与详情**：
  - `GET https://aippt.pptcool.com/aiapi/CaseCenter/category_list`（前端 `localStorage` 缓存）
  - `GET https://aippt.pptcool.com/aiapi/CaseCenter/case_list?page=1&page_size=20&category_id=&sort_by=create_time&sort_order=desc`
  - `GET https://aippt.pptcool.com/aiapi/CaseCenter/case_detail?case_id={id}`
- **触发克隆（付费/免费统一入口）**：
  - `POST https://aippt.pptcool.com/aiapi/CaseCenter/clone_style`
  - `Content-Type: application/x-www-form-urlencoded`
  - **Request**：`case_id=305`
- **“风格基因”完整数据结构**（从 `CaseCenter/submit_case` 上传字段与克隆后应用逻辑逆向还原）：
  并非单一 ID，而是**「文本基因 + 逐页提示词 + 正文参考图 + 项目 JSON」四位一体**：
  ```json
  {
    "case_id": 305,
    "title": "2026 年度产品经理述职报告",
    "style_price": 30,
    "style_gene": "JSON/文本格式的全局视觉规范（配色、字体层级、装饰语言、光影基调）",
    "custom_prompt": "全局自定义风格提示词",
    "page_prompts": ["第1页排版提示词", "第2页排版提示词"],
    "page_types": ["封面页", "目录页", "正文页"],
    "body_reference_image_base64": "核心正文页视觉参考图（生图时直接作为参考图送入模型）",
    "json_file": "成套项目结构化元数据"
  }
  ```
- **长图参考自动切分**：当用户手动上传多页拼接参考图时，前端会调用视觉模型（`qwen3.5-flash`）识别每个区域的 `backgroundTone`（`dark|light|mixed`）及 `regions: [{ role, x, y, width, height, confidence }]`（0~1000 归一化坐标），生图时按页面角色精准裁切对应参考区域。

### 链路 B：输入主题生成大纲 / 文本拆分 / 单页建议
- **核心文本生成网关**：
  - `POST https://aippt.pptcool.com/aiapi/aigeminippt/create_chat_info?rand={random}`
  - **特点**：**非 SSE 流式，采用标准同步 HTTP POST JSON（超时 72s+，遇 502 自动退避重试）**。
  - **Request 结构**（兼容 Gemini `generateContent` 协议）：
    ```json
    {
      "model": "qwen3.5-flash 或 gemini-3.1-flash-image-preview-code",
      "contents": [{ "role": "user", "parts": [{ "text": "系统提示词 + 主题/原文切片" }] }],
      "generationConfig": { "temperature": 0.1, "responseMimeType": "application/json" }
    }
    ```
  - **文本无损拆分输出 Schema**：
    ```json
    [
      {
        "level": 0,
        "title": "大标题或封面标题",
        "content": "100% 忠于原文的正文内容",
        "suggestions": "仅保留原文中已有的配图或设计建议"
      }
    ]
    ```
- **单页智能配图/排版建议（同源轻量接口）**：
  - `POST https://ai.pptcool.com/api/single/advice`
  - **Request**：`{ "action": "advice", "fields": { ... } }`
  - **Response**：`{ "illustration": "配图建议", "layout": "设计排版建议" }`

### 链路 C：PDF 原稿优化设计状态机
1. **前端本地切片**：用户上传 PDF → 浏览器端 `pdfjs`（`pdf.worker`）逐页渲染为高清图像，生成 `type: "image"` 的页面卡片队列。
2. **Pass 1（原稿视觉解析）**：
   - 调用 `POST https://ai.pptcool.com/api/slide/read`（超时 72s）
   - **Request**：`{ "image": "data:image/png;base64,...", "labels": [...] }`
   - **Response**：`{ "extractedText": "提取的原稿完整文案与数据", "assets": [ /* 原稿内的真实照片/图表坐标 */ ] }`
   - 若用户上传风格参考图，则调用 `POST https://ai.pptcool.com/api/slide/reference`（`{ "kind": "...", "image": "data:image/...;base64,..." }`）提取结构化参考描述。
3. **Pass 2（保图美化重绘）**：将 `extractedText` + 裁切出的真实素材图 + 全局风格基因送入生图链路，保留原稿核心数据与真实配图的同时完成版式重构。

### 链路 D：单页 / 整套生图异步任务与轮询机制
- **非 WebSocket / 非 SSE，采用「同步兼容 + 异步轮询（Short Polling）」双态机制**，并内建**失败自动退还灵石**保障：
  1. **提交生图**：
     - 常规生图：`POST https://aippt.pptcool.com/aiapi/ImageGeneration/create_chat_info`
     - 局部编辑/修图：`POST https://aippt.pptcool.com/aiapi/ImageGeneration/create_chat_info_seedream`
     - **Request**：
       ```json
       {
         "model_id": 0,
         "contents": [{ "role": "user", "parts": [{ "text": "Prompt" }, { "inlineData": { "data": "data:image/...;base64,..." } }] }],
         "generationConfig": {
           "pageCount": 1,
           "imageConfig": { "aspectRatio": "16:9", "imageSize": "2K" }
         }
       }
       ```
     - **底层模型映射**：前端 UI 展示的 `GPT2 标清 / GPT2 超清` 实际路由至 `gemini-3.1-flash-image-preview-222`（另有 `model3 -> gemini-3.1-flash-image-preview-333`，`model1 -> gemini-3.1-flash-image-preview-code`，视觉分析 -> `qwen3.5-flash`，修图 -> `Seedream`）。
  2. **同步/异步分流**：若响应中 `is_async !== 1`，直接解析 `candidates[].content.parts[].inlineData` 或 `images[]`；若 `is_async === 1`，提取 `openai_id` 与后端下发的 `retry_after`（默认 5 秒）。
  3. **状态轮询**：
     - `POST https://aippt.pptcool.com/aiapi/ImageGeneration/get_task_status`
     - **Request**：`{ "openai_id": 123456 }`
     - **轮询上限**：最多 60 次（按后端动态 `retry_after` 间隔等待）。
     - **终态响应**：`is_finish === 1` 时，若 `is_success === 1` 返回图片 URL/Base64；否则抛出异常且标记 `refunded: 1`（提示“图片生成失败，灵石已自动退回”）。

### 链路 E：导出 PPTX / PDF 的 3 档分级架构
花卷 AIPPT 严格区分 **3 种 PPTX 导出管线** + **1 种 PDF 导出**，技术路径与定价完全分离：

| 导出模式 | 扣费 | 技术实现路径 |
| :--- | :--- | :--- |
| **1. 图片版 PPT** | **免费** | 纯前端 `pptExportService.js` 调用 `pptxgenjs` 将每页高清图直接铺满画布打包下载，零后端消耗 |
| **2. 可选择文字编辑 PPT（图文基础分层）** | **10 灵石/页** | ① 调用 `POST /aiapi/aigeminippt/baidu_ocr_recognition`（传 `image` Base64）识别文字框；<br>② 调用 `POST /aiapi/ImageGeneration/create_chat_info`（指定 **`model_id: 25, is_page: 0`**）执行 AI 清字生成无字底图；<br>③ 浏览器端 `pptxgenjs` 将无字底图 + 原生可编辑文本框组装为 `.pptx` |
| **3. 元素分层并可编辑文字 PPT（旗舰推荐）** | **20 灵石/页** | **接入第三方 Codia 逆向分层引擎（异步任务）**：<br>① 前端将所有页合成 PDF Base64，调用 `POST /aiapi/AigeminipptCodia/upload`（`FormData: pdfBase64, pdf_count`）获取 `upload_id`；<br>② 调用 `POST /aiapi/AigeminipptCodia/create_task`（`FormData: upload_id, pdf_count, title`）获取 `task_id`；<br>③ 前端轮询 `GET /aiapi/AigeminipptCodia/get_status?task_id={task_id}`，同时在「下载中心」通过 `GET /aiapi/AigeminipptCodia/get_user_tasks?user_id=...` 持久化追踪与下载成品 `.pptx` |
| **4. 导出 PDF** | **免费** | 纯前端 `jspdf` 将成图合成为 PDF 下载 |

---

## 四、商业化与灵石计费模型

### 4.1 灵石充值档位（实测 `get_combo_list` 真实数据）

| 套餐名 | 售价（元） | 基础灵石 | 赠送灵石 | 实得总灵石 | 折合单价（元/灵石） | 折合单页 2K 生图成本 | 邀请分销返佣（10%） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **练气** | ¥18.00 | 180 | +50 | **230** | ¥0.0783 | ¥0.78 / 页 | ¥1.80 |
| **筑基** | ¥68.00 | 680 | +300 | **980** | ¥0.0694 | ¥0.69 / 页 | ¥6.80 |
| **结丹** | ¥158.00 | 1580 | +1000 | **2580** | ¥0.0612 | ¥0.61 / 页 | ¥15.80 |
| **元婴** | ¥288.00 | 2880 | +2000 | **4880** | ¥0.0590 | ¥0.59 / 页 | ¥28.80 |

> 另设有老用户/会员体系（如实测流水中的「永恒卡」每月赠送 300 灵石）、**灵石算力券（CDK 兑换）**、以及 **企业账户灵石统一采购与成员划拨**（`AiCompany/assign_credit`）。

### 4.2 全链路精确扣费规则（实测 `get_user_info` + 账单流水 + 前端逻辑）

| 业务动作 | 精确扣费 | 补充说明 |
| :--- | :--- | :--- |
| **输入主题生成大纲 / 文本拆分 / 单页建议** | **免费（0 灵石）** | 降低冷启动门槛，把计费点集中在高价值图像与分层导出环节 |
| **单页 / 成套生图 — 标清（`model2`）或 1K** | **5 灵石 / 页** | 失败自动退还灵石（`refunded: 1`） |
| **单页 / 成套生图 — 2K 超清（默认）** | **10 灵石 / 页** | 来自 `get_user_info.inspiration_2k = "10"`；PDF 原稿美化按实际生成页数同样扣 **10 灵石/页** |
| **单页 / 成套生图 — 4K 超清** | **12 灵石 / 页** | 来自 `get_user_info.inspiration_4k = "12"` |
| **单页局部重绘 / 换色 / 白底重制 / 改字** | **10 灵石 / 次** | 每次重新出图均按 2K 生图标准计费 |
| **导出：图片版 PPT / PDF** | **免费（0 灵石）** | 纯客户端 `pptxgenjs` / `jspdf` 打包 |
| **导出：可选择文字编辑 PPT（图文基础分层）** | **10 灵石 / 页** | 覆盖 Baidu OCR + `model_id: 25` AI 清字算力成本 |
| **导出：元素分层并可编辑文字 PPT（Codia）** | **20 灵石 / 页** | 核心高毛利变现点（单页生图 10 + 导出分层 20 = 30 灵石/页，约 ¥1.8~2.3/页） |
| **案例广场「一键克隆风格」** | **0 ~ 100 灵石 / 套** | 由创作者提交案例时通过滑块自主定价（0~100 灵石）；一次购买永久复用（`is_purchased=1`），收益以灵石算力结算至创作者账户（具体平台抽成比例在后端 `CaseCenter/clone_style` 结算，前端不硬编码） |
| **云备份空间订阅** | **100 灵石 / 月起** | 轻量版 300 MB = 100 灵石/月，支持灵石余额自动续费 |

---

## 五、1:1 复刻差距清单（对照本地 Gemini PPT Studio v0.4）

对照我们已建成的本地 **Gemini PPT Studio v0.4**，将花卷 AIPPT 的能力拆分为「**必须 1:1 复刻的核心护城河**」与「**可延后开发的边缘功能**」：

### 5.1 必须 1:1 复刻的核心护城河（P0 / P1）

| 核心能力 | 花卷 AIPPT 实现方式 | 我们本地 Studio 现状 | 差距与行动建议 |
| :--- | :--- | :--- | :--- |
| **1. 高精度“元素级分层”可编辑 PPTX** | 独立接入 **Codia** 异步逆向引擎（`20 灵石/页`），把整页效果图拆成独立矢量图形、图标、卡片与可编辑文本框 | 已有 `native_layered_pptx`（SVG+RGBA 混合）与 `reconstruct_pptx`（VLM 逆向重建），但海报整图转原生元素精度仍有提升空间 | **最高优先级**：持续打磨 `reconstruct.py` 逆向重建与「生成阶段即分层（`vector_svg` / `hybrid_layered`）」，或预留 Codia / 自研 CV+VLM 拆层引擎插件位 |
| **2. 专用 AI 清字模型 + 高精度 OCR 擦字** | `baidu_ocr_recognition` + 专用清字模型 `model_id: 25` | 已有 `gemini-3.5-flash-lite` 混合高精度 OCR + 拓扑护栏本地梯度擦除 + 可选 Nano Banana 3 硬蒙版精擦 | **已基本对齐且本地更省钱**；可增加「仅勾选部分文本框擦除」的精细交互（对应花卷的 `selectedEraseIds`） |
| **3. 案例风格基因（四位一体）克隆** | `style_gene + custom_prompt + page_prompts + body_reference_image` + 长图版式区域自动切分（`qwen3.5-flash`） | 已有 `StyleGene` 区域切分 + v0.4 **Brand Kit 品牌规范库** | **已具备 85% 能力**；下一步把 Brand Kit 升级为支持一键导入/导出「整套风格基因包（含正文参考图 + 逐页模板提示词）」 |
| **4. 异步任务容错与失败自动重试** | `openai_id` 异步轮询（60 次退避）+ 失败自动退还灵石 + 502 自动重试 | 已有 `JobEventBus` SSE + 失败页单独重试（`retry-failed`）+ 4 路并发断点保存 | **已超越花卷（我们支持 SSE 实时流 + 本地持久化断点续传）** |
| **5. PDF 原稿双通保图美化** | 浏览器端 `pdfjs` 切片 + `/api/slide/read` 提取文字与真实素材 + 保图重绘 | 已有 PyMuPDF 切片 + 双通 `PhotoRestore` 无损贴回 + 原稿白底锁定 | **已 1:1 复刻且新增白底背景锁防偏色** |
| **6. 页内一键白底重制 & 局部修图** | 红笔蒙版（Seedream）+ 主题换色 + 一键白底重制 | 已有红笔硬蒙版零漂移修图 + 智能换色 + 局部改字 + 4K 超分 + 卷帘对比 + 版本回滚 | 仅缺「**一键转纯白底（打印/投影版）**」快捷按钮，可在 `SlideStudioModal` 10 分钟补齐 |

### 5.2 可延后开发的商业化与边缘功能（P2 / P3）

| 功能模块 | 说明 | 建议节奏 |
| :--- | :--- | :--- |
| **灵石支付、发票中心、算力券 CDK、微信裂变分销** | 纯 SaaS 商业化变现基础设施（微信/支付宝扫码、10% 分销返佣） | 个人/内部工具阶段完全无需开发；未来对外公测 SaaS 时再统一接入 |
| **案例广场 UGC 审核与创作者分润后台** | `CaseCenter` 社区投稿、审核消息、0~100 灵石交易分成 | 延后；先用本地 `Brand Kit` + `.pptstudio.zip` 模板库满足团队复用 |
| **企业组织架构与子账号灵石划拨** | `AiCompany` 部门/成员/审批/额度分配 | 延后至 ToB 私有化/团队版阶段 |
| **云备份付费订阅空间（300MB/100灵石/月）** | 因花卷前端存 IndexedDB 易丢失才衍生出的付费云备份 | 我们本地引擎直接落盘 `data/projects/` 配合 `.pptstudio.zip` 跨机打包，天然无浏览器清缓存丢失风险，无需复刻此付费点 |
| **下载中心异步任务列表** | 专为 Codia 慢速异步转换设计的取件箱 | 待后续接入慢速云端拆层引擎时再启用 |
