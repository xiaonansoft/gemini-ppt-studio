# 接入指南：沉淀到 `xiaonansoft/gemini-ppt-studio`

本增强包将 GitHub 头部 PPT Skills（`deer-flow`、`tekion-slide-generator`、`anthropics/skills`、`pptx-deck-creation`、`classmethod`）的核心工程机制封装为即插即用模块，直接解压到 `gemini-ppt-studio` 仓库根目录即可启用。

---

## 1. 一键落库步骤（macOS / Terminal）

```bash
# 1) 进入本地仓库目录并解压覆盖
cd ~/Projects/gemini-ppt-studio
unzip /path/to/gemini-ppt-studio-skills-pack.zip -d .

# 2) 安装 Python 依赖（建议在虚拟环境内）
pip install -r requirements-ppt-skill.txt

# 3) 将 AGENTS_SNIPPET.md 中的规则片段追加到仓库的 AGENTS.md 或 .cursorrules
#    如使用 Cursor / Gemini CLI / Antigravity，亦可在 .cursor/skills/ 下建立软链接：
mkdir -p .cursor/skills
ln -s ../../skills/ppt-studio .cursor/skills/ppt-studio
```

---

## 2. 端到端实跑示例（以贵冶 14 页 v3 工业验证版 MD 包为例）

```bash
# Step 1：前置质检（拦截禁用词、超长文案与缺失生图指令）
python skills/ppt-studio/scripts/validate_slides.py \
  --md-dir ./贵冶转炉汇报_14页MD设计稿

# Step 2：预检组装后的完整 Prompt（不消耗额度）
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./贵冶转炉汇报_14页MD设计稿 \
  --out-dir ./output/guiye_imgs \
  --dry-run

# Step 3：先出 P01 定视觉锚点，满意后串行锁定全套画风
export GEMINI_API_KEY="你的API_KEY"
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./贵冶转炉汇报_14页MD设计稿 \
  --out-dir ./output/guiye_imgs \
  --only P01

python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./贵冶转炉汇报_14页MD设计稿 \
  --out-dir ./output/guiye_imgs \
  --skip-existing \
  --lock-mode anchor_and_prev

# （如需单独返工第 5 页，自动输出 P05_v2.png 不覆盖旧版）
python skills/ppt-studio/scripts/render_slide_images.py \
  --md-dir ./贵冶转炉汇报_14页MD设计稿 \
  --out-dir ./output/guiye_imgs \
  --only P05

# Step 4：生成 4 列视觉 QA 全景缩略图，一眼查漂移/裁切
python skills/ppt-studio/scripts/make_thumbnail_grid.py \
  --img-dir ./output/guiye_imgs

# Step 5：自动取最新版 PNG + MD 演讲者备注，合成最终 16:9 PPTX
python skills/ppt-studio/scripts/compose_pptx.py \
  --img-dir ./output/guiye_imgs \
  --md-dir ./贵冶转炉汇报_14页MD设计稿 \
  --out ./output/贵冶转炉精益智能90天工业验证方案.pptx
```

---

## 3. 提交到 GitHub 建议的 Commit 信息

```bash
git add skills/ requirements-ppt-skill.txt INTEGRATION_GUIDE.md AGENTS_SNIPPET.md
git commit -m "feat(skills): add ppt-studio skill with terminology linter, serial style-locked rendering, visual QA grid, and notes-aware pptx composer"
git push origin main
```
