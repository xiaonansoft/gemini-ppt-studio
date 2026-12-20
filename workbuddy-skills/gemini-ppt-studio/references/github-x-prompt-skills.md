# GitHub & X 6 大精品 PPT 提示词流派（Frontmatter `skill:` 速查表）

在生成的 `.md` 剧本顶部 YAML Frontmatter 中声明 `skill: <id>`，本地 Gemini PPT Studio 会自动注入对应的叙事框架、配色基因与反 AI 味视觉护栏：

| `skill` ID | 风格流派 | 来源沉淀 | 推荐 `preset_style` | 推荐三色 (`main` / `secondary` / `accent`) | 核心提示词纪律 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `mckinsey-scqa` | 麦肯锡金字塔 · 咨询汇报 | `anthropics/skills (pptx)` + Minto SCQA | `简洁商务` | `#0F172A` / `#F8FAFC` / `#2563EB` | SCQA 故事线、强制 Action Title 结论判断句（禁句号）、上表下卡 + 底部 Takeaway、零数据编造 |
| `apple-bento-keynote` | 苹果 Bento · 发布会路演 | X Apple Bento Prompt + `nyblnet/bento` | `苹果Bento` | `#1D1D1F` / `#F5F5F7` / `#0071E3` | 非对称 Bento 圆角模块（1 大 Hero 卡 + 2~4 微洞察卡）、超大核心数字、单页严控 45~85 字 |
| `guizang-swiss-editorial` | 瑞士网格 · 商业杂志精排 | `op7418/guizang-ppt-skill` + `frontend-slides` | `瑞士杂志` | `#18181B` / `#FAF8F5` / `#EA580C` | 瑞士国际主义非对称坐标网格、`1px` 极细分割线、暖纸底色 + 唯一瑞士橙高能焦点 |
| `qiaomu-anti-slop` | 乔木论断体 · 去 AI 味实战 | `qiaomu-ppt (ppt-anti-slop)` + `presentation-skill` | `信息图表` | `#334155` / `#FFFFFF` / `#2563EB` | 12~24 字 Claim Title 短论断（禁名词标签/省略号）、按语义切换版式（禁连续两页三并列卡）、反 AI 八不准 |
| `industrial-25d-blueprint` | 政企立项 · 2.5D 原生分层蓝图 | `hugohe3/ppt-master` + X Nano Banana 2.5D | `政企汇报` | `#1E3A8A` / `#FFFFFF` / `#0284C7` | 预算/痛点/验收表强制 `vector_svg` 原生表格；总体架构页走 `hybrid_layered` 独立透明 2.5D 工程插画 |
| `feynman-story-course` | 费曼图解 · 沉浸式培训课件 | Nano Banana / 秘塔双师课堂流派 | `教学课件` | `#3730A3` / `#FFFFFF` / `#0D9488` | 直觉提问 Hook → 类比拆解 → ❌错误 vs ✅正确对照表 → 随堂清单 + 双师互动口播备注 |
