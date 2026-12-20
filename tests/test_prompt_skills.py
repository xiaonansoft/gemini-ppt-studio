"""Tests for GitHub & X PPT Prompt Skills registry, prompt injection, Markdown frontmatter, and API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from ppt_engine.config import EngineSettings
from ppt_engine.prompts import (
    PRESET_STYLES,
    build_global_blueprint,
    build_outline_prompt,
    build_slide_generation_prompt,
    build_text_split_prompt,
)
from ppt_engine.schemas import DeckOptions
from ppt_engine.skill_registry import load_prompt_skills
from ppt_engine.storage import ProjectStore
from ppt_engine.workflow import PPTWorkflowEngine
from server import create_app


EXPECTED_SKILL_IDS = {
    "mckinsey-scqa",
    "apple-bento-keynote",
    "guizang-swiss-editorial",
    "qiaomu-anti-slop",
    "industrial-25d-blueprint",
    "feynman-story-course",
}


def test_load_all_curated_prompt_skills() -> None:
    skills = load_prompt_skills()
    loaded_ids = {s.id for s in skills}
    assert EXPECTED_SKILL_IDS.issubset(loaded_ids)
    for sk in skills:
        if sk.id not in EXPECTED_SKILL_IDS:
            continue
        assert sk.preset_style in PRESET_STYLES
        assert sk.outline_rules.strip()
        assert sk.split_rules.strip()
        assert sk.visual_rules.strip()
        assert sk.external_script_prompt.strip()
        assert f"skill: {sk.id}" in sk.external_script_prompt


def test_prompt_injection_across_outline_split_blueprint_and_slide() -> None:
    outline_p = build_outline_prompt("企业 AI 转型战略", 10, skill_id="mckinsey-scqa")
    assert "麦肯锡金字塔" in outline_p
    assert "SCQA" in outline_p

    split_p = build_text_split_prompt("测试长文内容", 0, 1, skill_id="qiaomu-anti-slop")
    assert "乔木论断体" in split_p
    assert "反 AI Slop" in split_p or "vector_svg" in split_p

    opts = DeckOptions(preset_style="苹果Bento", prompt_skill_id="apple-bento-keynote")
    bp = build_global_blueprint("新一代智能终端发布", opts)
    assert "苹果 Bento" in bp
    assert "Bento" in bp

    slide_p = build_slide_generation_prompt(
        title="响应提速 15 倍",
        content="- 核心延迟降至 3 分钟\n- 覆盖率提升至 98%",
        page_role="正文页",
        options=opts,
        global_blueprint=bp,
    )
    assert "ACTIVE PROMPT SKILL GUARDRAILS" in slide_p
    assert "Bento" in slide_p


def test_markdown_frontmatter_skill_binding(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path)
    store = ProjectStore(tmp_path)
    engine = PPTWorkflowEngine(settings=settings, store=store)

    md_script = """---
title: 瑞士网格品牌研究
skill: guizang-swiss-editorial
---

## 【P1｜封面页】 瑞士网格品牌研究
副标题：2026 设计趋势洞察

## 【P2｜正文页】 极简坐标网格让阅读效率提升 40%
- 1px 极细分割线替代笨重色块
- 单一瑞士国际橙锁定核心视觉焦点
> 讲稿备注：强调瑞士国际主义排版的秩序感。
"""
    proj = engine.create_from_text_or_word(text=md_script)
    assert proj.options.prompt_skill_id == "guizang-swiss-editorial"
    assert proj.options.preset_style == "瑞士杂志"
    assert proj.options.use_smart_color is False
    assert proj.options.color_palette.accent == "#EA580C"
    assert "瑞士网格" in proj.global_blueprint


def test_skills_api_endpoints(tmp_path: Path) -> None:
    settings = EngineSettings(gemini_api_key="test-key", data_dir=tmp_path)
    app = create_app(settings_override=settings)
    client = TestClient(app)

    meta_res = client.get("/api/meta")
    assert meta_res.status_code == 200
    meta_json = meta_res.json()
    assert "prompt_skills" in meta_json
    assert len(meta_json["prompt_skills"]) >= 6

    list_res = client.get("/api/skills")
    assert list_res.status_code == 200
    ids = {s["id"] for s in list_res.json()["skills"]}
    assert EXPECTED_SKILL_IDS.issubset(ids)

    detail_res = client.get("/api/skills/mckinsey-scqa")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == "mckinsey-scqa"
    assert "SCQA" in detail["raw_markdown"]

    missing_res = client.get("/api/skills/non-existent-skill")
    assert missing_res.status_code == 404
