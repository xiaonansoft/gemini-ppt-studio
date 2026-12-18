# 追加到 gemini-ppt-studio 根目录 AGENTS.md / .cursorrules 的规则片段

```markdown
## PPT Studio Skill 工作流约束

当在本仓库内策划、撰写或生成 PPT 演示文稿时，必须优先遵循 `skills/ppt-studio/SKILL.md`：

1. **先读预设与视觉禁令**：读取 `skills/ppt-studio/references/presets/.active_preset` 与 `design-guardrails.md`。
2. **前置质检必跑**：产出逐页 `P*.md` 后，必须先运行 `python skills/ppt-studio/scripts/validate_slides.py --md-dir <dir>` 清零行业禁用词（如“影子验证”“旁路试运行”）与字数超标问题。
3. **串行锚点锁风格**：调用 `render_slide_images.py` 时禁止全并发裸跑；必须先确认 `P01`，再用 `--lock-mode anchor_and_prev` 串行生成后续页面；单页调优使用 `--only P0X` 自动递增版本号（`_v2.png`）。
4. **视觉 QA 后再合成**：出图后必须运行 `make_thumbnail_grid.py` 生成 4 列全景图自检，再运行 `compose_pptx.py` 将最新版效果图与 Markdown 演讲者备注一键封装为 16:9 `.pptx`。
```
