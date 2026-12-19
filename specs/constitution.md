# Gemini PPT Studio — 项目宪法 (Constitution)

> 本文件遵循 GitHub Spec-Driven Development (SDD) 规范，是后续所有功能规划、重构与 AI Agent 协作的最高约束（SSOT）。

## 1. 产品北极星
- **让零基础用户 3 步出好片**：默认零术语、零 API Key 配置门槛（公网版托管 Key，保留极客 BYOK 模式）、默认产出**真·可编辑 PPTX**。
- **质量优先于花哨**：宁可简洁清晰、文字 100% 锐利可改，绝不交付带底图残影、错字、溢出的幻灯片。

## 2. 技术栈基线
- **后端**：Python 3.12 + FastAPI (`server.py`) + Pydantic v2 + `python-pptx` + Pillow + PyMuPDF
- **前端**：React 19 + TypeScript + Vite + Tailwind CSS v4 (`web/`)
- **AI 提供商**：抽象为双引擎（Google Gemini / 火山方舟 Ark），**默认禁止跨厂商隐式回退**（`allow_cross_provider_ocr = False`）
- **单机/公网演进**：当前为本地文件存储（`data/`）；公网版迁至 Postgres + 对象存储 + 任务队列（Redis）

## 3. 安全与质量红线
1. **绝不暴露凭据**：禁止在日志、前端、异常栈、仓库文档中输出原始 API Key。
2. **严格边界校验**：所有 `project_id` / `kit_id` / `trial_id` 经 `validate_safe_id`；HTTP `/media` 严格走白名单目录；上传仅限位图/合法文档；SVG 一律经过 `sanitize_svg` + `parse_safe_xml`。
3. **并发安全**：项目 JSON 读写必须经 `store.mutate_project()` 原子事务提交，严禁在工作线程直接覆盖整份 `project`。
4. **验证门禁**：每次功能合并必须通过 `pytest tests`、`tsc --noEmit`、`npm --prefix web run build`。
5. **诚实文档**：凡涉及“待开发”或“已实现”能力，必须与代码事实严格一致，防止 Spec Drift。

## 4. 范围控制原则
- 每个需求 Spec 必须写明 **Out-of-Scope（非目标）** 和 **Acceptance Criteria（可执行的验收标准）**。
- 涉及用户行为的需求优先采用 **EARS 句式**：`WHEN [条件] THE SYSTEM SHALL [期望行为]`。
- 小修小补直接改代码+补测试，不强制走重流程。
