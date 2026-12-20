"""Engineered prompt library & page-role heuristics for Gemini PPT Studio."""

from __future__ import annotations

import re
from typing import Optional

from .schemas import (
    ColorPalette,
    ConcreteRenderMode,
    DeckOptions,
    IllustrationPlacement,
    PageRole,
    SlideLayerPlan,
    StyleGene,
    VisualAsset,
)


PRESET_STYLES: dict[str, str] = {
    "智能匹配": "",
    "简洁商务": (
        "正文的字号不可以过小，要大于12号字，商业杂志专业版式极简构图风格，"
        "空间设计上保留充足的呼吸感，沉稳大气的配色与配图方案、数据视觉化呈现，"
        "上中下多层级布局并结构化呈现"
    ),
    "政企汇报": (
        "正文的字号不可以过小，要大于12号字，商业杂志专业版式设计，"
        "沉稳大气的配色方案与配图方案、图标或插画比例克制，空间设计保留足够呼吸感，"
        "数据视觉化呈现，适合正式政务与国企汇报"
    ),
    "科技未来": (
        "科技企业路演PPT设计风格，对图片和文字内容进行细节精致的创意视觉化呈现，"
        "重点数据可视化，未来科技风格，发光线条、数字界面、精密几何与高科技视觉质感"
    ),
    "学术严谨": (
        "顶级学术期刊简洁排版风格，多层级模块化布局，一、二、三级标题层级清晰明确，"
        "装饰元素克制，空间设计保留足够呼吸感，注重严谨的数据图表化呈现"
    ),
    "创意版式": "优先对数据进行可视化创意排版与版面节奏设计，克制无意义的装饰性配图",
    "会场路演": (
        "类似大型科技产品发布会的PPT设计风格，只突出核心关键词与关键数字，"
        "强对比主标题、聚焦构图与高级光影质感，适合大屏路演演讲"
    ),
    "手绘风格": (
        "创意视觉化呈现，手绘艺术风格，铅笔素描质感、轻水彩插画、有机手绘线条与卡片框，"
        "忠实还原文字内容与逻辑层级"
    ),
    "信息图表": (
        "商业杂志信息图表专业版式设计，重点表现可视化数据、流程关系与结构化模块，"
        "多层级模块化布局，保持清晰的空间呼吸感"
    ),
    "教学课件": (
        "生动清晰的现代教学课件PPT风格，色彩明快友好，大标题用圆角形状或框线强调，"
        "搭配贴合知识点的清晰插画或实景图，层次分明易读"
    ),
    "水墨国风": (
        "中国传统水墨国风设计风格，宣纸肌理、克制水墨笔触、雅致中式构图与东方留白审美，"
        "正文清晰可读"
    ),
    "创赛精美": (
        "创新创业大赛路演PPT风格，主标题具冲击力，搭配高质量实景摄影与精致数据卡片，"
        "视觉层次突出、重点一目了然"
    ),
    "苹果Bento": (
        "Apple Keynote 发布会级 Bento Grid 便当盒模块化圆角卡片布局，1张大尺寸主论点/核心指标 Hero 卡片搭配2至4张紧凑微洞察卡片，"
        "浅银白纯净画布、超大数字视觉锚点、极简留白与单一高能量强调色，零多余装饰"
    ),
    "瑞士杂志": (
        "瑞士国际主义平面设计（Swiss International Grid）与高端商业杂志精排风格，非对称多栏坐标网格、"
        "1px 极细结构分割线、粗黑标题与克制正文的强字重对比、暖纸底色配单一高饱和焦点色"
    ),
}

CURATED_PALETTES: list[dict] = [
    {"id": "smart", "name": "AI智能匹配", "colors": {"main": "#6366F1", "secondary": "#FFFFFF", "accent": "#EC4899"}, "desc": "由 Gemini 根据主题自动决定最佳配色"},
    {"id": "business_blue", "name": "经典商务蓝金", "colors": {"main": "#1E3A8A", "secondary": "#FFFFFF", "accent": "#D4AF37"}, "desc": "专业、稳重、可信赖"},
    {"id": "business_navy", "name": "深海金融蓝", "colors": {"main": "#0F172A", "secondary": "#F8FAFC", "accent": "#2563EB"}, "desc": "高端金融、咨询权威感"},
    {"id": "editorial_slate", "name": "高级咨询灰", "colors": {"main": "#334155", "secondary": "#FFFFFF", "accent": "#3B82F6"}, "desc": "理性、克制、杂志排版"},
    {"id": "gov_red", "name": "党政红金", "colors": {"main": "#B91C1C", "secondary": "#FFFFFF", "accent": "#D97706"}, "desc": "严谨、大气、政务汇报"},
    {"id": "tech_dark", "name": "暗夜科技青", "colors": {"main": "#38BDF8", "secondary": "#0B1120", "accent": "#818CF8"}, "desc": "发布会/AI/硬科技路演"},
    {"id": "minimal_mono", "name": "极简黑白", "colors": {"main": "#111827", "secondary": "#FFFFFF", "accent": "#4B5563"}, "desc": "极致留白、建筑美学"},
    {"id": "nature_green", "name": "森系 ESG 绿", "colors": {"main": "#166534", "secondary": "#F7FAF8", "accent": "#65A30D"}, "desc": "新能源、医疗、可持续发展"},
    {"id": "luxury_black", "name": "黑金奢华", "colors": {"main": "#D4AF37", "secondary": "#141416", "accent": "#F5F5F4"}, "desc": "高端发布与品牌提案"},
    {"id": "warm_editorial", "name": "暖纸陶土", "colors": {"main": "#9A3412", "secondary": "#FAF7F2", "accent": "#0F766E"}, "desc": "人文、设计、艺术叙事"},
    {"id": "academic_indigo", "name": "学术靛青", "colors": {"main": "#1E40AF", "secondary": "#FFFFFF", "accent": "#0D9488"}, "desc": "科研答辩、论文汇报"},
    {"id": "apple_bento", "name": "苹果银蓝 Bento", "colors": {"main": "#1D1D1F", "secondary": "#F5F5F7", "accent": "#0071E3"}, "desc": "发布会 Keynote 模块网格"},
    {"id": "swiss_orange", "name": "瑞士暖纸国际橙", "colors": {"main": "#18181B", "secondary": "#FAF8F5", "accent": "#EA580C"}, "desc": "瑞士网格与商业杂志精排"},
]

GENERIC_ICON_PATTERN = re.compile(
    r"(奖章|勋章|丝带|奖杯|空心圆|线框图标|装饰图标|概念图标|矢量图标|剪贴画|简笔画|灯泡|齿轮|火箭图标|靶心|盾牌图标)",
    re.IGNORECASE,
)


def _alnum_len(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", text or ""))


def normalize_page_role(role: Optional[str]) -> Optional[PageRole]:
    if not role:
        return None
    s = role.strip().lower()
    if re.search(r"封面|cover|title", s):
        return "封面页"
    if re.search(r"目录|大纲|agenda|catalog|content\s*overview|contents", s):
        return "目录页"
    if re.search(r"章节|过渡|chapter|section", s):
        return "章节过渡页"
    if re.search(r"结束|致谢|thank|ending|back_cover|summary", s):
        return "结束页"
    if re.search(r"正文|内容|body|detail", s):
        return "正文页"
    return None


def classify_page_role(title: str, content: str, index: int, total: int) -> PageRole:
    """Deterministic local page-role classifier matching deck narrative structure."""
    t = (title or "").strip()
    c = (content or "").strip()
    full = f"{t}\n{c}"
    t_len = _alnum_len(t)
    c_len = _alnum_len(c)
    f_len = _alnum_len(full)
    numbered_lines = sum(
        1
        for line in (x.strip() for x in c.splitlines() if x.strip())
        if re.match(r"^(\d+[\.\、)]|[一二三四五六七八九十]+[、.．]|第[一二三四五六七八九十\d]+[章节部分篇])", line)
    )
    if re.search(r"(?:谢谢|感谢|致谢|敬请指正|欢迎提问|Q\s*&?\s*A|Thank\s*You|Thanks)", full, re.I) and (
        index >= total - 2 or f_len <= 80
    ):
        return "结束页"
    if (
        re.search(r"(?:目录|目\s*录|大纲|议程|内容导航|CONTENTS|Content\s*Overview|Agenda|Overview)", t, re.I)
        or (re.search(r"(?:目录|目\s*录|大纲|议程|内容导航|CONTENTS|Agenda)", c, re.I) and f_len <= 500)
        or (numbered_lines >= 3 and f_len <= 420 and index <= max(3, int((total + 3) / 4)))
    ):
        return "目录页"
    if re.search(r"(?:第[一二三四五六七八九十\d]+[章节部分篇]|^[一二三四五六七八九十\d]+[、.．]\s*.+|Part\s*\d+|Chapter\s*\d+)", t, re.I) and c_len <= 80:
        return "章节过渡页"
    if index == 0 and 0 < t_len <= 60 and c_len <= 120 and not re.search(r"(?:\d+[\.\、)]|[一二三四五六七八九十]+[、.．])", c):
        return "封面页"
    if f_len <= 80 and t_len > 0 and re.search(r"(?:背景|现状|目标|方案|总结|展望|问题|挑战|价值|策略|路径|计划)", t) and 0 < index < total - 1:
        return "章节过渡页"
    return "正文页"


def clean_toc_content(content: str) -> str:
    """Strip redundant numbering prefixes from TOC lines so slides render clean numbers."""
    lines = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        cleaned = re.sub(
            r"^(?:[（(]\s*(?:\d{1,2}|[一二三四五六七八九十]+)\s*[）)]\s*|"
            r"\d{1,2}\s*[.．、)）]\s*|"
            r"\d{1,2}\s+(?=[^\d])|"
            r"[一二三四五六七八九十]+\s*[、.．)）]\s*|"
            r"[-•*·]\s+)",
            "",
            line,
        ).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines) or content


# ---------------------------------------------------------------------------
# 1. Outline Generation Prompt
# ---------------------------------------------------------------------------


def infer_slide_layer_plan(
    *,
    title: str,
    content: str,
    custom_prompt: str = "",
    page_role: Optional[PageRole] = None,
    explicit_mode: Optional[str] = None,
    explicit_transparent_prompt: str = "",
) -> SlideLayerPlan:
    """
    Deterministic proactive layer-architecture analyzer for slides (used as instant analyzer
    for structured Markdown imports and as fallback/enrichment for LLM split & outline outputs).
    """
    combined = f"{title}\n{content}\n{custom_prompt}"
    has_table = bool(re.search(r"\|.*\|.*\n\s*\|[\s:\-|]+\|", content))
    has_numbered_cards = bool(re.search(r"\b(?:P[1-9]|B[1-9]|0[1-9]|第一阶段|第二阶段|一、|二、)\b", combined))
    has_warning = bool(re.search(r"警示|红线|风险|严禁|兜底|证据不足|出口条件|⚠️|⚠", combined))
    has_3d_diagram = bool(
        re.search(
            r"剖面图|等轴测|2\.5D|3D|三维|立体|示意图|架构图|拓扑图|厂区|无人机|机器人|空地协同|数字孪生|左图右|右图左",
            f"{title}\n{custom_prompt}",
            re.I,
        )
    )
    has_scenic_photo = bool(re.search(r"实景|现场照片|摄影|压暗|电影感|海报级|全景底图", custom_prompt))

    components: list[str] = ["原生标题栏"]
    if has_table:
        components.append("原生数据表格")
    if has_numbered_cards:
        components.append("编号徽章卡片组")
    elif len(content.splitlines()) >= 3:
        components.append("模块化要点卡片")
    if has_warning:
        components.append("高对比警示/红线框")

    valid_modes = ("vector_svg", "hybrid_layered", "raster_editable")
    if explicit_mode in valid_modes:
        mode: ConcreteRenderMode = explicit_mode  # type: ignore[assignment]
    elif explicit_transparent_prompt.strip():
        mode = "hybrid_layered"
    elif page_role == "封面页" or has_scenic_photo:
        mode = "raster_editable"
    elif page_role in ("目录页", "章节过渡页", "结束页"):
        mode = "vector_svg"
    elif has_3d_diagram:
        mode = "hybrid_layered"
    else:
        mode = "vector_svg"

    placement: IllustrationPlacement = "none"
    trans_prompt = explicit_transparent_prompt.strip()
    if mode == "hybrid_layered":
        if re.search(r"左文右图|右侧.*(?:图|示意|剖面|架构)", custom_prompt):
            placement = "right"
        elif re.search(r"上半部.*(?:剖面|示意|架构)|顶.*图", custom_prompt) and not has_table:
            placement = "top"
        else:
            placement = "left"
        if not trans_prompt:
            trans_prompt = (
                f"Clean 2.5D isometric technical illustration representing '{title.strip()}', "
                "modern industrial engineering style, crisp vector-3D geometry isolated on a pure transparent background, "
                "no text labels, no background card, no border frame."
            )
        summary = f"混合分层架构：独立透明RGBA插画层({placement}) + " + " + ".join(components)
    elif mode == "vector_svg":
        summary = "100%纯原生PPT矢量形状层：" + " + ".join(components) + "（免擦字·零位图）"
    else:
        summary = "全画幅主视觉海报底图层 + 拓扑防越界无痕擦字 + 原生可编辑文字层"

    return SlideLayerPlan(
        recommended_mode=mode,
        layer_summary=summary,
        illustration_placement=placement,
        transparent_asset_prompt=trans_prompt,
        native_components=components,
    )


def build_outline_prompt(
    theme: str,
    page_count: int,
    requirements: str = "",
    language: str = "zh",
    skill_id: str = "",
) -> str:
    from .skill_registry import get_prompt_skill

    lang_label = "中文" if language == "zh" else "English"
    skill = get_prompt_skill(skill_id)
    req_block = ""
    if requirements.strip():
        req_block = f"""
【内容要求或大纲（必须严格落实，不得整体作为标题）】
{requirements.strip()}
如果上述内容提供了明确大纲或章节结构，请严格按用户大纲组织页面，不要用通用套话替代。
"""
    skill_block = ""
    if skill is not None:
        skill_block = f"""
【已启用专项大师提示词 Skill：{skill.title}（{skill.id}）— 最高优先级创作准则】
核心定位：{skill.tagline}
[叙事与大纲规范]
{skill.outline_rules}

[视觉与版式节奏护栏]
{skill.visual_rules}
"""
    return f"""你是一位顶级管理咨询与「主动分层可编辑 PPT」总架构师。请围绕主题「{theme.strip()}」构思一套逻辑严密、内容充实的 PPT 大纲、逐页内容与**主动分层出片方案**（使用 {lang_label} 输出）。
{req_block}{skill_block}
【核心要求】
1. 严格页数：生成恰好 {page_count} 页（slides 数组长度必须为 {page_count}），并为每页标注准确的 `page_role`（封面页 / 目录页 / 章节过渡页 / 正文页 / 结束页）。
2. 完整叙事：包含封面页、目录页、章节过渡页（如有多个核心章节）、核心内容展开页、数据/案例支撑页、总结与行动建议页、结束致谢页。
3. 各页内容标准（只写允许上屏的干净文案，禁写“主标题：”等元提示前缀）：
   - **封面页**：`title` 聚焦核心主题，`content` 仅包含副标题与汇报人/团队/日期等简短辅助信息。
   - **目录页**：`content` 仅列出章节标题列表，每行一个章节，**不加任何序号前缀**（不要写 01/1./一、），不写展开描述；建议 4 或 6 个章节。
   - **章节过渡页**：`title` 含清晰章节序号与章节名，`content` 简短精炼（30 字以内引导语）。
   - **正文页**：采用结论先行论断标题（Action / Claim Title，直接写出核心判断，**严禁**只写“市场概况/产品优势”等空洞名词，**严禁**末尾带句号或省略号 `...`）；每页一核心论点并配结构化证据（Markdown 对比表、Bento 模块卡片或流程节点），严禁凭空编造未提供的财务/统计数字。
   - **结束页**：清晰的请批/行动建议或简洁有力的致谢文案。
4. **`custom_prompt` 字段（版式防雷同铁律）**：撰写具体的「版式分区与图示构图建议」，相邻两页必须在版式结构上形成节奏变化（严禁连续两页套用相同的三张等宽并列卡片），且**严禁提及具体颜色词**。
5. **【主动分层架构规划（极其重要）】**——为每一页智能判定最佳 `recommended_mode` 与图层拆解：
   - **`vector_svg`（100% 原生 PPT 矢量形状模式，占常规信息页大多数）**：适用于目录页、章节过渡页、痛点对比表、量化验收表、多维卡片矩阵、时间轴里程碑、结束页。此类页面直接编译为 100% PPT 原生圆角矩形/徽章/线条/文本框，零位图、零擦字残影！
   - **`hybrid_layered`（原生 PPT 表格/卡片骨架 + 独立透明 RGBA 插画层模式）**：适用于**既有结构化表格/要点卡片，又需要高表现力 2.5D 等轴测立体架构图、设备/厂区剖面图、3D 核心概念主视觉**的复合正文页！此时必须同步填写 `illustration_placement`（`left`|`right`|`top`）和英文 `transparent_asset_prompt`（描述孤立在纯透明背景上的无字无外框 2.5D/3D 插画主体）。
   - **`raster_editable`（全画幅海报光影融合 + 无痕擦字模式）**：适用于封面页或需要全屏光影摄影氛围的视觉海报页。
   - 同步填写清晰的中文 `layer_summary` 与 `native_components` 组件清单。

请严格按指定的 JSON Schema 输出。"""


# ---------------------------------------------------------------------------
# 2. Lossless Long-Text / Markdown / Word Splitter Prompt (with Proactive Layering)
# ---------------------------------------------------------------------------


def build_text_split_prompt(chunk_text: str, chunk_index: int, total_chunks: int, skill_id: str = "") -> str:
    from .skill_registry import get_prompt_skill

    skill = get_prompt_skill(skill_id)
    chunk_hint = (
        f"本次仅处理原文的第 {chunk_index + 1}/{total_chunks} 个连续片段。只能输出本片段中的有效上屏页面；"
        "不得补写、遗漏或重复其他片段的文字。除非本片段原文明确包含封面或目录标记，否则不得自行创建封面或目录。\n"
        if total_chunks > 1
        else ""
    )
    skill_hint = ""
    if skill is not None:
        skill_hint = (
            f"\n【已启用专项提示词 Skill：{skill.title}】\n"
            f"{skill.split_rules}\n"
            f"版式建议须契合该 Skill 视觉规范（但 suggestions 字段内仍严禁写具体颜色词）：\n{skill.visual_rules}\n"
        )
    return f"""你是一个专业的 PPT 内容物理分割、上屏净化与「主动分层视觉架构」专家。请将下面的长文本或 Markdown 按 PPT 页面拆分为结构化 JSON。
{chunk_hint}{skill_hint}
【核心规则】
0. 保留结构化语法：`content` 中完整保留要点层级、加粗与 Markdown 表格语法（表格行列与数值单位一字不丢，同一张表尽量保持在同一页）。
1. **显式页标优先 & 忠实保留业务原文**：
   - 若原文已标注页码/分页符（如“第一页”、“P1”、“【P1】”、“Slide 1”、“---”等），严格按已有页标拆分，不合并不同页。
   - `content` 必须 100% 忠实保留所有需要上屏展示的业务原文与数据，严禁删减或篡改事实口径！
   - 封面设 `level: 0`，章节过渡首页设 `level: 1`，目录页与普通正文页设 `level: 2`。
2. **【主动净化不上屏内容与元提示语（防上屏污染铁律）】**：
   - 凡属文档开头的修订记录/口径说明，或明确标有“（不上页）”、“备答口径”、“待核实项”、“不得上屏”、“讲稿节点表”的附录段落，**直接跳过不生成幻灯片**！
   - 页面内部的“排版建议：”、“配图：”、“[画面提示]”以及“⚠️ 注意不要写版本号”等编辑注意事项，必须从 `content` 中干净剥离，将其版式意图提炼进 `suggestions`（禁写具体颜色词）；同时去掉 `**主标题**：`、`**副标题**：` 这类字段标签前缀，只留纯正上屏文案！
3. **【主动分层架构识别（Proactive Layer Planning）】**——根据每页的信息形态主动规划分层渲染模式：
   - **`vector_svg`（100% 纯原生 PPT 矢量形状页）**：当该页由表格、痛点矩阵、编号卡片（如 P1-P5 / B1-B5）、指标清单、时间轴、目录或收口事项构成，无需复杂 3D/写实照片时选用。
   - **`hybrid_layered`（原生 PPT 表格/卡片 + 独立透明 RGBA 插画分层页）**：当该页既包含结构化表格/要点卡片，又明确需要 **2.5D 等轴测架构图、立体剖面图、无人机/机器人协同场景图、设备/产品立体插画** 时选用！并填写 `illustration_placement`（`left`|`right`|`top`）及英文 `transparent_asset_prompt`（仅描述纯透明背景上的孤立 2.5D/3D 插画主体，严禁包含任何文字标签或背景底框）。
   - **`raster_editable`（全画幅光影融合海报页）**：当该页为需要实景压暗/宏大光影氛围的总封面或纯视觉主图页时选用。
   - 同时输出清晰的中文 `layer_summary` 与 `native_components`（如 `["五列痛点对照表", "B1-B5短板卡片组"]`）。

待处理原文：
{chunk_text}"""


# ---------------------------------------------------------------------------
# 3. PDF / Screenshot Original Slide Optimization (2-Pass Asset Preservation)
# ---------------------------------------------------------------------------


SLIDE_OPTIMIZE_MERGED_PROMPT = """请同时完成以下两项视觉解析任务，并严格按 JSON Schema 返回：

1. `assets`：找出该 PPT 原稿中**需要原样保留的真实视觉素材**坐标（最多 10 项，坐标归一化到 0~1000，格式 `[ymin, xmin, ymax, xmax]`）。
   - 可选 `type`：`photo` | `document_screenshot` | `scientific_diagram` | `brand_logo` | `product` | `map`。
   - **严禁框选**通用 PPT 装饰图标（灯泡、齿轮、勋章、丝带、箭头剪贴画）、纯文字卡片或背景底纹；如果是通用图标请忽略或标 `is_generic_decorative_icon: true`。
   - **精准框选规则**：坐标严格贴合每张独立素材的内边缘；并排或上下紧挨的多张独立照片/截图必须分别单独输出各自的 `bounding_box`，严禁合并成一个大框！

2. `extracted_text`：按阅读顺序逐字提取**PPT 页面本身的排版文案**（标题、副标题、正文、数据、表格与标点，不要遗漏或改写；忽略水印或孤立页码）。
   - **【极度重要 — 严禁提取配图素材内部的文字】**：凡是落在上述 `assets` 区域内部的任何文字（现场实拍照片里的背景 LED 大屏、横幅、桌牌、墙面标语、证书/文件截图内小字、产品包装字、科研图示内标注、品牌 Logo/校徽内机构名），**绝对禁止**提取进 `extracted_text`！这些文字只属于图片自身的一部分。"""


def build_photo_restore_locate_prompt(assets: list[VisualAsset]) -> str:
    manifest = "\n".join(
        f"{idx}. 【{a.type_label}】{a.label}" + (f"（相邻文案：{a.associated_text}）" if a.associated_text else "")
        for idx, a in enumerate(assets)
    )
    return f"""请在这张重新美化排版后的 PPT 幻灯片中，精准定位以下每一张真实配图所在区域的矩形边框坐标。
要求只框住照片/截图画面本身的内边缘，不要包含外层卡片边框、投影或图外标题栏。

待定位配图清单：
{manifest}

规则：
1. 坐标归一化到 0~1000，格式为 `[ymin, xmin, ymax, xmax]`。
2. 某张配图若在图中找不到清晰对应的矩形区域，请直接省略该项，不要强行猜测。
3. 严格按 JSON Schema 输出。"""


# ---------------------------------------------------------------------------
# 4. Reference Style Analysis & Color Extraction
# ---------------------------------------------------------------------------


STYLE_REFERENCE_REGIONS_PROMPT = """你是 PPT 长图与多页参考版式识别器。请识别图片内每一个可独立参考的 PPT 页面区域，并判断整体背景明暗基调与各区域对应的页面类型。
- `background_tone`: `dark` | `light` | `mixed`
- `regions`: 每个元素包含 `role`（封面页|目录页|章节过渡页|正文页|结束页）、`x`、`y`、`width`、`height`（相对于整张图片归一化到 0~1000）、`confidence`（0~1）。
- 若图片仅有一页，返回一个覆盖整图的区域；若是拼接长图或网格图，按视觉边界识别各个独立页面，最多返回 12 个区域。"""

COLOR_EXTRACTION_PROMPT = """Analyze the attached PPT reference image and extract the slide's design palette by visual role (not raw pixel count).
First exclude embedded photographs, illustrations, and screenshots so their colors do NOT pollute the slide palette.
Sample only slide-level typography and designed shapes (canvas background, title bars, headers, cards, accents):
- `main`: recurring primary theme color (#RRGGBB) used in headings, bands, and major shapes.
- `secondary`: the canvas/background color (#RRGGBB) covering broad uncovered areas.
- `accent`: distinct highlight color (#RRGGBB) used in badges, highlights, or key numbers.
Return strict JSON with six-digit hex codes."""

ART_DIRECTOR_STYLE_DNA_PROMPT = """[ROLE] Senior Art Director & Presentation Visual Design Forensic Specialist.
[TASK] Deconstruct the visual design system ("Deck DNA") of the attached reference slide(s) so an image generator can reproduce the EXACT same aesthetic family on brand-new content.

[IDENTITY ASSET EXCLUSION — NON-NEGOTIABLE]
The reference is ONLY for abstract visual style. Completely ignore and NEVER describe/reuse any logos, school emblems, company trademarks, watermarks, brand names, or slogans from the reference.

Analyze and output a concise, technical English Design Blueprint covering:
1. BACKGROUND LAYER: exact canvas color/tone (explicitly state light vs dark), subtle gradients, paper/glass/matte textures, atmospheric lighting.
2. COLOR SYSTEM: exact Hex roles for background, primary theme, accent highlights, and heading/body text contrast.
3. SHAPE & DECORATIVE DNA: container styles (border radius, thin borders, shadows, glassmorphism vs flat Swiss grid), dividers, numbering badges, geometric motifs.
4. TYPOGRAPHY & COMPOSITION SKELETON: heading weight/scale contrast, spacing rhythm, grid balance, chart/card styling.
DO NOT describe the reference's specific text content or photos."""


# ---------------------------------------------------------------------------
# 5. Global Blueprint Builder & Master Slide Generation Prompt
# ---------------------------------------------------------------------------


def build_global_blueprint(first_slide_title: str, options: DeckOptions, style_gene: Optional[StyleGene] = None) -> str:
    from .skill_registry import get_prompt_skill

    skill = get_prompt_skill(options.prompt_skill_id)
    preset_desc = PRESET_STYLES.get(options.preset_style, "")
    style_text = (
        options.custom_style_prompt.strip()
        or preset_desc
        or "现代专业商务演示设计风格，层次清晰、克制留白、重点信息可视化呈现"
    )
    if not options.use_smart_color and options.color_palette:
        cp = options.color_palette
        color_text = (
            f"严格统一使用主色 {cp.main}、背景底色 {cp.secondary}、强调色 {cp.accent}，"
            "全套幻灯片保持背景明暗基调与色彩对比完全一致"
        )
    else:
        color_text = "围绕演示主题智能匹配统一的专业配色体系（1个主色 + 1个点缀色 + 统一明暗底色），全套保持一致"

    parts = []
    if first_slide_title.strip():
        parts.append(f"【演示主题】{first_slide_title.strip()}")
    parts.append(f"1. 视觉基调：整体采用「{options.preset_style}」视觉体系，{style_text}。")
    parts.append(f"2. 配色与材质：{color_text}；表面质感细腻干净，禁止杂乱底纹与高饱和彩虹混搭。")
    parts.append(
        "3. 内容与反AI味排版护栏：多层级模块化栅格布局，主标题醒目聚焦（标题下方禁画突兀彩色短横线、末尾不带句号），"
        "正文要点与卡片描述一律左对齐（保证相当于 >=14pt 清晰可读性），禁止悬浮霓虹球或凑数剪贴画，核心数据图表化呈现。"
    )
    parts.append("4. 渲染规范：全套页面保持一致的字体层级、图标语言、圆角与阴影规范，高清锐利渲染，文字精准无乱码。")
    if skill is not None and skill.visual_rules:
        parts.append(f"5. 专项大师 Skill 视觉规范（{skill.title}）：\n{skill.visual_rules}")
    if style_gene and style_gene.visual_dna:
        parts.append(f"6. 参考视觉基因（Visual DNA）：\n{style_gene.visual_dna}")
    return "\n".join(parts)


def build_slide_generation_prompt(
    *,
    title: str,
    content: str,
    page_role: PageRole,
    options: DeckOptions,
    global_blueprint: str,
    custom_prompt: str = "",
    style_gene: Optional[StyleGene] = None,
    has_bg_template: bool = False,
    has_style_reference: bool = False,
    user_asset_count: int = 0,
    extracted_assets: Optional[list[VisualAsset]] = None,
    is_optimization_mode: bool = False,
    deck_cover_context: str = "",
) -> str:
    """Assemble the complete, layered design prompt for a single slide."""
    lang_label = "中文" if options.language == "zh" else "English"
    extracted_assets = extracted_assets or []
    sections: list[str] = []

    sections.append(
        f"【核心指令】必须严格按 {options.aspect_ratio} 比例以及 {options.image_size} 超高清画质生成一张完整的专业 PPT 幻灯片页面。"
        f"画面中所有可见文字必须使用 {lang_label}，绝对清晰、锐利、准确无错别字、无乱码、无重叠。"
    )

    if global_blueprint.strip():
        sections.append(
            f"[GLOBAL DESIGN SYSTEM - STRICT COMPLIANCE]\n"
            f"本页是整套 PPT 的一部分，必须严格遵循以下全局视觉规范（特别是背景明暗与配色体系）：\n{global_blueprint.strip()}"
        )

    # Anti-rainbow + explicit color override
    sections.append(
        "[COLOR HARMONY & ANTI-RAINBOW RULE]\n"
        "- 全页严格收敛配色：仅使用统一的「1 个主色 + 1 个点缀色 + 中性画布底色」，严禁多张并列卡片各换一种高饱和颜色。\n"
        "- 同层级卡片、标题栏、边框与图表必须保持同一主色系，仅通过深浅明暗或小面积点缀色区分主次。"
    )

    if not options.use_smart_color and options.color_palette:
        cp = options.color_palette
        solid_note = f"背景严格锁定为纯净底色 {cp.secondary}，无杂乱底纹。" if options.is_solid_background else ""
        sections.append(
            f"[COLOR OVERRIDE PROTOCOL]\n"
            f"- Background / Canvas Color (最大面积画布底色): {cp.secondary} {solid_note}\n"
            f"- Primary Theme Color (主标题/主要色块/核心图表): {cp.main}\n"
            f"- Accent Focus Color (小面积强调数字/角标/高亮线): {cp.accent}\n"
            "- 严格遵守上述 HEX 色值，禁止擅自引入未要求的额外色相；若附带三色色板条图，仅将其作为颜色采样依据，严禁把色板条画进 PPT 画面。"
        )

    # Fixed template background protocol
    if has_bg_template:
        sections.append(
            "[FIXED TEMPLATE CANVAS PROTOCOL - HIGHEST PRIORITY]\n"
            "已提供「固定企业母版/底图画布」：\n"
            "1. 必须 100% 完整保留底图中的企业品牌标识（Logo）、顶部/底部装饰色带、页脚标语与背景质感纹理。\n"
            "2. 【母版占位符智能清理】：若底图中本身印有 PPT 模板示例占位字样（例如“一、大标题（28号加粗微软雅黑）”、“（一）小标题”、“XXXX”、“xxx”、“此处添加标题”或字体字号说明文字），"
            "必须将这些模板示例占位文字彻底清除或直接替换为当前页的真实标题，**绝对禁止**把“大标题/小标题/XXXX/微软雅黑XX号字”等母版提示词原样保留在成品画面中！\n"
            "3. 在底图安全内容区内工整排版当前页的真实标题、正文、表格、卡片与图表。"
        )

    # Style reference + Identity exclusion
    if has_style_reference:
        tone_hint = ""
        if style_gene and style_gene.background_tone == "dark":
            tone_hint = "参考图为深色画布，当前页必须保持深色大面积背景与高对比浅色文字。"
        elif style_gene and style_gene.background_tone == "light":
            tone_hint = "参考图为浅色画布，当前页必须保持明亮干净的浅色留白背景与清晰深色文字。"
        sections.append(
            "[STYLE REFERENCE & IDENTITY EXCLUSION - CRITICAL]\n"
            "已提供按当前页面类型匹配裁切的「风格参考图」。必须深度继承其背景明暗、配色比例、标题位置、栅格分区、容器轮廓、边框阴影与装饰密度，"
            f"使本页与参考图明显属于同一套专业 PPT 设计系统。{tone_hint}\n"
            "【身份元素排除硬性规定】：严禁复刻、描摹、保留或替代参考图中的任何 Logo、校徽、企业名称、水印、页码、口号、文字、人物或具体无关照片；"
            "仅渲染当前用户提供的文字与素材。"
        )

    # User uploaded assets for this slide
    if user_asset_count > 0:
        sections.append(
            f"[USER ASSET EMBEDDING PROTOCOL]\n"
            f"本页附带了 {user_asset_count} 张用户专属配图。必须全部完整嵌入最终画面（一张不漏），严禁替换为 AI 概念插画或图标；"
            "若为白底文件/报表/界面截图，请配以精致细边框与柔和卡片阴影使其在画布上清晰立住。"
        )

    # Optimization mode (PDF / original slide beautification with preserved real visual assets)
    if is_optimization_mode:
        if extracted_assets:
            manifest = "\n".join(
                f"  {i + 1}. 【{a.type_label}】{a.label}"
                + (f"（对应文案：{a.associated_text}）" if a.associated_text else "")
                for i, a in enumerate(extracted_assets)
            )
            multi_rule = (
                f"\n- 本页共有 {len(extracted_assets)} 张真实素材，必须全量呈现、一张不漏，采用紧凑清晰的图文卡片网格合理分配比例。"
                if len(extracted_assets) >= 4
                else ""
            )
            sections.append(
                f"[ORIGINAL SLIDE BEAUTIFICATION & ASSET PRESERVATION PROTOCOL]\n"
                f"系统已从原稿截图中精准裁切出以下 {len(extracted_assets)} 张真实素材（已剥离旧版式与旧装饰）：\n{manifest}\n"
                "- 必须完整保留全部真实素材的主体内容与清晰度，并将每张真实配图摆放在**标准水平竖直的矩形或微圆角矩形**容器内（严禁斜切、菱形或异形裁切，以便后处理无损贴回原图）。\n"
                "- 彻底打破原稿老旧排版，重构现代高颜值版式与统一风格的装饰图标；严禁把照片内部 LED 屏/横幅/包装上的文字提取到外部重新排版。"
                f"{multi_rule}\n"
                "- 【文字零新增锁字】：除用户额外指令外，下方“页面内容”是唯一允许渲染的文字来源，逐字忠实保留，严禁脑补新增口号、英文装饰或无关标签。"
            )
        else:
            sections.append(
                "[ORIGINAL SLIDE BEAUTIFICATION - PURE LAYOUT REDESIGN]\n"
                "原稿为纯文字/常规排版页。请彻底摆脱原稿呆板结构，围绕下方文字逻辑进行全新高颜值可视化排版；"
                "严格锁字：逐字保留原有文案与数据，严禁新增原稿没有的口号、副标题或英文装饰。"
            )

    # Page-role specific design protocol
    has_visuals = user_asset_count > 0 or len(extracted_assets) > 0
    if page_role == "封面页":
        sections.append(
            "[PAGE ROLE: 封面页 COVER MASTER PROTOCOL]\n"
            "1. 严格忠实呈现标题与汇报人/日期等文案，不增删改写。\n"
            "2. 严禁在封面生成柱状图、折线图或密集分析表格。\n"
            "3. 构造极具高级感与视觉冲击力的核心概念视觉（Hero Visual），主标题超大加粗居中或左对齐视觉统治力强，底部平稳放置辅助信息，留白充沛。"
        )
    elif page_role == "目录页":
        extra = (
            "本页带有专属配图，请做平衡大气的图文混排。"
            if has_visuals
            else "保持极简、干净、克制，严禁堆砌多余插画或3D杂物，让清晰序号（如 01/02/03）与目录层级成为视觉焦点。"
        )
        sections.append(
            "[PAGE ROLE: 目录页 TOC PROTOCOL]\n"
            f"1. 严格完整呈现所有目录章节项，不漏项不编造。\n2. 清晰的列表/卡片对齐结构与编号视觉设计。{extra}"
        )
    elif page_role == "章节过渡页":
        sections.append(
            "[PAGE ROLE: 章节过渡页 SECTION DIVIDER PROTOCOL]\n"
            "1. 严禁增删改写章节号、标题与简短引导语。\n"
            "2. 大面积呼吸留白、大气克制、突出超大章节编号与标题焦点，避免密集小字与多余装饰。"
        )
    elif page_role == "结束页":
        sections.append(
            "[PAGE ROLE: 结束页 ENDING PROTOCOL]\n"
            "1. 100% 忠实还原感谢语/结语/联系方式，不编造多余内容。\n"
            "2. 保持高级感与大面积留白收尾。"
        )
    else:
        sections.append(
            "[PAGE ROLE: 正文页 CONTENT SLIDE PROTOCOL]\n"
            "1. 对文案逻辑做清晰结构化分区（标题层级清晰、要点卡片化/分栏/时间轴/对比表/信息图），避免大段纯文字堆砌。\n"
            "2. 重点数字与核心结论视觉放大高亮；图文互斥去重（已在图表/信息图中直观展示的数据不再重复写大段正文）。\n"
            "3. 保证杂志级商业海报的呼吸留白感，所有中英文与数字排版整齐、高对比清晰可读。"
        )

    if page_role in ("目录页", "章节过渡页") and deck_cover_context.strip():
        sections.append(
            "[DECK TOPIC CONTEXT (VISUAL ONLY — DO NOT RENDER AS TEXT)]\n"
            f"以下封面主题仅供理解配图/概念元素方向，绝对禁止写入本页可见文字中：\n{deck_cover_context.strip()[:500]}"
        )

    if custom_prompt.strip():
        sections.append(
            f"[USER CUSTOM PAGE INSTRUCTION - HIGH PRIORITY]\n{custom_prompt.strip()}"
        )

    if options.preset_style in PRESET_STYLES and PRESET_STYLES[options.preset_style]:
        sections.append(f"[PRESET STYLE: {options.preset_style}]\n{PRESET_STYLES[options.preset_style]}")

    if options.prompt_skill_id:
        from .skill_registry import get_prompt_skill

        active_skill = get_prompt_skill(options.prompt_skill_id)
        if active_skill and active_skill.visual_rules:
            sections.append(
                f"[ACTIVE PROMPT SKILL GUARDRAILS: {active_skill.title}]\n{active_skill.visual_rules}"
            )

    sections.append(
        "[ANTI-SLOP TYPOGRAPHY & LAYOUT DISCIPLINE]\n"
        "- 正文与卡片文字保持清晰大字号（等效 >=14pt）且严格左对齐；除封面主标题与独立大数字外禁止正文居中堆叠。\n"
        "- 禁止在标题下方添加廉价彩色短横线，禁止悬浮发光圆球、伪毛玻璃乱叠与无关装饰剪贴画。"
    )

    sections.append(f"【本页必须呈现的页面内容】\n标题：{title.strip()}\n正文：\n{content.strip()}")
    sections.append(
        "[NEGATIVE CONSTRAINTS]\n"
        "Strictly NO garbled characters, NO overlapping text, NO watermarks, NO UI chrome, "
        "NO rendering of instruction labels/role tags/palette swatches as visible text."
    )
    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# 6. Section Divider 1-Master-to-Many Reuse Prompt
# ---------------------------------------------------------------------------


def build_section_divider_reuse_prompt(title: str, content: str, aspect_ratio: str = "16:9") -> str:
    return f"""请编辑提供的「章节过渡页母版」图片，**仅替换文字内容**。
要求：
1. 100% 保留母版的背景、插画、配色、光影、字体风格、排版位置与装饰元素，绝不重新设计，不新增多余元素。
2. 彻底删除母版中原有的旧章节编号、旧标题与旧副标题，完整替换为下方当前页的新文案；未提供的文字不要保留或编造。
3. 【章节序号同步替换】：必须根据当前页标题/正文识别新的章节数字或序号（如 02、03、第二章、Part 3），替换母版中对应的超大编号；若无编号则移除旧编号。
4. 按文字长度微调字号以适配原布局，输出完整 {aspect_ratio} 高清图片。

当前页标题：{title.strip()}
当前页正文：{content.strip()}"""


# ---------------------------------------------------------------------------
# 7. Editable PPTX Export: Structured OCR & Clinical Text Erasure
# ---------------------------------------------------------------------------


OCR_STRUCTURED_EXTRACT_PROMPT = """[TASK: HIGH-FIDELITY SLIDE TEXT DECONSTRUCTION & OCR]
Extract EVERY readable text element from this presentation slide image into the JSON schema.

CRITICAL RULES:
1. TIGHT BOUNDING BOX: `bounding_box` = `[ymin, xmin, ymax, xmax]` (integers 0~1000) strictly wrapping the ink pixels of that text line/block. Split separate visual lines or columns into separate items unless they clearly form a single tight multi-line paragraph block.
2. VISUAL CENTER: `visual_center` = `[x, y]` (0~1000).
3. STYLING: accurately estimate `font_color` (#RRGGBB), `font_size` (PPT pt, typically 10–48), `font_weight` (`bold` or `normal`), `text_align` (`left` | `center` | `right`), `is_vertical` (true for vertical Chinese text), and `is_multi_line`.
4. `is_artistic` (VERY IMPORTANT):
   - Set `is_artistic: true` ONLY for heavily stylized 3D extruded text, calligraphy/brushstroke art fonts, dramatically rotated/warped display slogans, giant watermark numbers embedded behind cards, OR small text labels painted directly onto complex 3D isometric illustrations/pyramids/robots/holographic screens where erasing would damage the 3D artwork.
   - Set `is_artistic: false` for all normal flat titles, subtitles, KPI numbers, card text, table cells, and body copy so they become crisp editable PPTX textboxes!
5. Do NOT miss small chart axis labels, bullet items, or footer text. Return clean exact text without hallucination."""


CLINICAL_TEXT_ERASURE_PROMPT = """[TASK: CLINICAL TEXT ERASURE & SEAMLESS BACKGROUND RECONSTRUCTION]
You are given a presentation slide (`base_image`, where previous text regions have already been pre-covered with flat local background patches) and a binary edit mask (`mask`, where WHITE regions mark those erased text patches and BLACK regions MUST remain 100% untouched).

STRICT EXECUTION RULES:
1. ONLY edit inside the WHITE masked regions. Preserve all BLACK unmasked pixels (photos, charts, icons, borders, decorative art, artistic titles) identically.
2. Seamlessly blend and harmonize each WHITE masked patch into the surrounding clean card fill, subtle gradient, solid background color, or ambient lighting so no patch edges or text ghosting remain.
3. ZERO HALLUCINATION & ZERO OUTLINES: Strictly FORBIDDEN to draw any borders, hollow outlines, rounded pills, capsules, frames, drop shadows, text characters, scribbles, grey placeholder bars, icons, badges, or decorative lines inside or along the edges of the WHITE masked regions. Leave each erased region as a pure, continuous blank background surface ready for editable PPTX text overlay."""


# ---------------------------------------------------------------------------
# 8. Single-Page Studio Editing Prompts (Refine / Recolor / Replace / Extract BG)
# ---------------------------------------------------------------------------


def build_hard_mask_refine_prompt(instruction: str, replacement_count: int = 0) -> str:
    rep_note = (
        f"\nAdditionally, {replacement_count} user replacement asset image(s) are attached after the mask. "
        "Integrate them faithfully into the white masked region(s) following the instruction."
        if replacement_count > 0
        else ""
    )
    return f"""[TASK: PRECISION HARD-MASK LOCAL REFINEMENT]
You are given `base_image` and a binary `mask` (WHITE regions = areas to modify; BLACK regions = strictly preserve pixel-for-pixel).
1. Modify ONLY inside the WHITE masked area(s) according to the user's instruction below.
2. Maintain 100% seamless consistency with the slide's existing typography, color palette, lighting, and visual style.
3. Do NOT alter anything outside the mask, and do NOT render any red markings, masks, or instruction labels.{rep_note}

User Modification Instruction:
{instruction.strip()}"""


def build_recolor_prompt(palette: ColorPalette) -> str:
    return f"""[TASK: FULL THEME RECOLOR & VISUAL REMASTERING]
Use the attached slide image as the STRICT structural and textual reference.
1. KEEP EXACT COMPOSITION & TEXT: Do NOT move, add, or remove any cards, layouts, charts, photos, or text characters. Every word and number must stay identical and crisp.
2. RECOLOR ONLY THE DESIGN SYSTEM using this exact palette:
   - Background / Canvas Color: {palette.secondary}
   - Primary Theme Color (headers, major shapes, charts): {palette.main}
   - Accent Focus Color (highlights, badges, accents): {palette.accent}
3. Preserve natural colors of embedded photographs while harmonizing all slide UI elements, backgrounds, borders, icons, and typography contrast to the new palette."""


def build_text_replace_prompt(changes: list[tuple[str, str]]) -> str:
    lines = "\n".join(f'- Replace "{old}" with "{new}"' for old, new in changes)
    return f"""[TASK: PRECISION IN-PLACE TEXT REPLACEMENT]
Use the attached slide image as the strict pixel reference.
Apply ONLY the following exact text replacements in place, preserving the exact font style, color, alignment, size hierarchy, background, layout, and every other untouched element:
{lines}
Ensure sharp, zero-artifact typography with no garbled characters."""


EXTRACT_BG_PROMPT = """[TASK: CLEAN SLIDE BACKGROUND EXTRACTION]
Use the attached slide image as the visual reference.
1. Completely remove ALL foreground text, content cards, charts, photos, and icons.
2. Seamlessly reconstruct and preserve ONLY the clean slide canvas background, subtle gradients, ambient lighting, and subtle edge decorative motifs so it can serve as a reusable blank PPT background template.
3. Zero text, zero cards, zero artifacts."""
