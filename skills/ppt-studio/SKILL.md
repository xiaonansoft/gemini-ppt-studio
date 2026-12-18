---
name: ppt-studio
description: >
  高管汇报与工业级 PPT 生产流 Skill（MD设计稿 → 串行参考图锁定生图 → 视觉QA缩略图巡检 → 带讲稿PPTX合成）。
  融合 GitHub 主流 PPT Skill 最佳实践：反AI味视觉护栏、客户品牌预设、行业术语/证据预检、串行风格锚点、单页版本化重绘与自动讲稿封装。
---

# PPT Studio 标准化生产工作流（SKILL.md）

## 适用场景
- 需要从大纲、Word/MD 草稿或项目材料，端到端产出**高管汇报级 16:9 演示文稿**。
- 采用 **「逐页 Markdown 设计稿 → 单页高保真效果图 → 原生带备注 PPTX」** 三段式流水线。

---

## 核心铁律（执行前必读）

1. **先读预设与护栏，再动笔**：
   - 读取 `references/presets/.active_preset` 指定的品牌预设文件（默认 `inspur-metallurgy.md`）。
   - 严格遵守 `references/design-guardrails.md` 中的**反 AI 模板味禁令**与**版式防堆叠规则**。
2. **禁止裸跑生图**：
   - 任何 `.md` 设计稿在调用生图脚本前，**必须先通过 `scripts/validate_slides.py` 预检**（清零禁用词、检查字数超标与五段式结构完整性）。
3. **禁止全并发盲目生图（防画风漂移）**：
   - 严格实行 **「P01 风格定锚 → 串行参考图锁定」**：必须先生成并人工/视觉确认 `P01`，从 `P02` 起通过 `--reference-images` 自动传入 `P01`（及可选上一页 `P(N-1)`）作为视觉锚点。
4. **单页版本化重绘（不推倒重来）**：
   - 修改单页时使用 `--only P05`，脚本自动递增输出 `P05_v2.png`、`P05_v3.png`，历史版本保留可回滚。
5. **必须经过视觉 QA 缩略图巡检才能交付**：
   - 生图完成后必须运行 `scripts/make_thumbnail_grid.py` 生成 4 列全景图 `qa_grid.png`，逐页排查四类缺陷：**文字裁切、元素重叠、贴边拥挤、画风漂移**。

---

## 6 步标准执行流程

### Step 1：需求拆解与高管叙事重构
- 明确 **受众角色**（如厂长/总经理、总工程师、财务/OT 负责人）、**汇报立场**（联合攻关伙伴 vs 内部汇报）与 **核心决策目标**。
- 压缩信息噪音：高管汇报主讲版建议控制在 **12–16 页**，每页只讲 **1 个核心论点（Action Title）**，技术长篇细节沉入附录或演讲者备注。

### Step 2：生成逐页 Markdown 设计稿
在目标目录（如 `slides_md/`）生成 `00_全局视觉规范.md` 与 `P01_xxx.md` ~ `PNN_xxx.md`。
**每页 MD 必须包含标准 5 段结构**：
```markdown
# P0X 页面标题
## 1. 页面定位与核心结论（含页码、模块、角标、一句话结论）
## 2. 上屏精简文案（严格控字 60–110 字，表格页 ≤ 140 字）
## 3. 16:9 版面网格与视觉布局规范（区块占比、色板、Logo清浄区）
## 4. 效果图生成指令（纯中文完整画面构图描述，无抽象形容词堆砌）
## 5. 演讲者备注与高管 Q&A 预案（将自动写入 PPTX 备注栏）
```

### Step 3：运行前置质检（术语 + 字数 + 结构）
```bash
python skills/ppt-studio/scripts/validate_slides.py \
  --md-dir ./slides_md \
  --rules skills/ppt-studio/references/terminology-rules.json
```
- 若报告存在 **ERROR（禁用词命中 / 缺少生图指令 / 字数严重超标）**，必须修正 `.md` 后重跑直至通过。

### Step 4：串行参考图锁定生成单页效果图
先 `--dry-run` 抽检拼接后的完整 Prompt，确认无误再实际出图：
```bash
# 1) 预检 Prompt 拼接结果（不消耗生图额度）
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./slides_md \
  --out-dir ./slides_img \
  --dry-run

# 2) 先生成 P01 作为全套风格锚点
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./slides_md \
  --out-dir ./slides_img \
  --only P01

# 3) 确认 P01 满意后，串行生成其余页面（自动锁定 P01 + 上一页风格）
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./slides_md \
  --out-dir ./slides_img \
  --lock-mode anchor_and_prev
```
- **局部返工重绘**（自动生成 `_v2.png`）：
  ```bash
  python skills/ppt-studio/scripts/render_slide_images.py \
    --md-dir ./slides_md \
    --out-dir ./slides_img \
    --only P05
  ```

### Step 5：4 列缩略图全景视觉 QA
```bash
python skills/ppt-studio/scripts/make_thumbnail_grid.py \
  --img-dir ./slides_img \
  --out ./slides_img/qa_grid.png \
  --cols 4
```
打开 `qa_grid.png`（或交给多模态模型审查），对照以下清单逐页打勾：
- [ ] 全套色温、字体风格、标题位置是否高度统一？
- [ ] 是否有文字被边缘裁切、乱码、错别字或公式溢出？
- [ ] Logo 区域是否保持纯色干净背景，无线条穿插？
- [ ] 是否存在连续两页版式完全雷同导致视觉疲劳？

### Step 6：一键合成带演讲者备注的 16:9 PPTX
```bash
python skills/ppt-studio/scripts/compose_pptx.py \
  --img-dir ./slides_img \
  --md-dir ./slides_md \
  --out ./output_deck.pptx
```
脚本会自动为每一页选取**最新版本号的图片**（如优先选 `P05_v3.png` 而非 `P05_v1.png`），铺满标准 16:9 画幅，并自动抽取对应 `.md` 中 `## 5. 演讲者备注` 填入 PPT 原生备注栏。
