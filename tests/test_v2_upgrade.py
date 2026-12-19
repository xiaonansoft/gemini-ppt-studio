"""Unit & concurrency verification suite for Gemini PPT Studio v0.4 upgrade kit."""
from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from PIL import Image
from pptx import Presentation
from pydantic import Field

from ppt_engine.anchor_qa import (
    build_qa_contact_sheet,
    estimate_generation_cost,
    parse_qa_response,
    select_anchor_pages,
)
from ppt_engine.job_stream import JobEventBus
from ppt_engine.markdown_compiler import parse_structured_ppt_markdown
from ppt_engine.models_v2 import BrandKit, PageV2Fields, ProjectV2Fields
from ppt_engine.notes_exporter import export_teleprompter_markdown, inject_speaker_notes_to_pptx
from ppt_engine.storage import ProjectStore


class DemoPage(PageV2Fields):
    id: str
    page_num: int
    page_role: str = "内容页"
    title: str = ""
    content: str = ""
    image_path: Optional[str] = None


class DemoProject(ProjectV2Fields):
    id: str
    title: str = "测试项目"
    updated_at: float = 0.0
    pages: list[DemoPage] = Field(default_factory=list)


class TestV2Upgrade(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.store = ProjectStore(self.tmp_dir, project_cls=DemoProject)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_concurrent_atomic_project_store(self):
        pages = [DemoPage(id=f"p{i}", page_num=i, title=f"页 {i}") for i in range(1, 13)]
        proj = DemoProject(id="proj_conc", title="并发压测", pages=pages)
        self.store.save_project(proj)

        def worker(idx: int):
            img_path = self.store.save_unique_bytes("proj_conc", "slides", f"p{idx}", "png", b"PNGDATA")

            def _update(p: DemoProject):
                target = next(pg for pg in p.pages if pg.id == f"p{idx}")
                target.image_path = str(img_path)
                target.push_version(str(img_path), action="generate", resolution="2K", prompt_note=f"gen {idx}")
                return p

            self.store.mutate_project("proj_conc", _update)

        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(worker, range(1, 13)))

        final_proj = self.store.load_project("proj_conc")
        self.assertIsNotNone(final_proj)
        assert final_proj is not None
        self.assertEqual(len(final_proj.pages), 12)
        for pg in final_proj.pages:
            self.assertIsNotNone(pg.image_path)
            self.assertEqual(len(pg.history), 1)
            self.assertEqual(pg.active_version_id, pg.history[0].id)

    def test_02_version_rollback(self):
        pg = DemoPage(id="p1", page_num=1, title="封面")
        v1 = pg.push_version("/a/v1.png", action="generate", resolution="2K")
        v2 = pg.push_version("/a/v2.png", action="inpaint", resolution="2K", prompt_note="改标题色")
        self.assertEqual(pg.active_version_id, v2.id)
        rolled = pg.rollback_to(v1.id)
        self.assertIsNotNone(rolled)
        self.assertEqual(pg.active_version_id, v1.id)
        self.assertEqual(len(pg.history), 2)

    def test_03_markdown_compiler_speaker_notes_and_routing(self):
        md = """---
title: 铜冶炼行业本体架构汇报
preset_style: 简洁商务
main_color: "#1E3A8A"
---

## 【P1｜封面页】 工业软件中试基地行业本体建设
**主标题**：行业本体建设架构与实施路线图
**副标题**：打造制造领域动态语义操作系统
> 讲稿备注：各位领导好，今天汇报行业本体三层架构。
> 重点讲清为什么必须用本体承接工艺机理。

## 【P2｜对比页】 实施路径与里程碑
| 阶段 | 核心目标 | 里程碑交付 |
| --- | --- | --- |
| 1-3月 | 建骨架 | 架构白皮书 |
| 4-9月 | 立标准 | 中试评测规范 |
排版建议：三列清爽表格，表头深蓝
讲稿备注：这里分三个阶段推进。
  第一阶段优先跑通冶金转炉样板闭环。

## 【P3｜概念页】 透明插画架构展示
- 语义对象层对齐设备拓扑
- 数据机理层映射实时点位
透明插画：3D 等距工业数字孪生工厂透明插画
讲稿备注：这一页配合等距插画讲三层联动。

# 附一：补充参考（不上页）
这段内容绝不应变成第 4 页。
"""
        deck = parse_structured_ppt_markdown(md)
        self.assertEqual(deck.meta["title"], "铜冶炼行业本体架构汇报")
        self.assertEqual(len(deck.slides), 3)
        self.assertEqual(deck.slides[0].resolved_render_mode, "hybrid_layered")
        self.assertIn("各位领导好", deck.slides[0].speaker_notes)
        self.assertIn("承接工艺机理", deck.slides[0].speaker_notes)
        self.assertEqual(deck.slides[1].resolved_render_mode, "vector_svg")
        self.assertTrue(deck.slides[1].has_table)
        self.assertIn("冶金转炉样板闭环", deck.slides[1].speaker_notes)
        self.assertIn("三列清爽表格", deck.slides[1].custom_prompt)
        self.assertEqual(deck.slides[2].resolved_render_mode, "hybrid_layered")
        self.assertIn("数字孪生工厂", deck.slides[2].transparent_asset_prompt)
        preview = deck.to_preview_dict()
        self.assertTrue(preview["is_structured"])
        self.assertEqual(preview["notes_coverage"]["with_notes"], 3)
        self.assertEqual(preview["notes_coverage"]["ratio"], 1.0)

    def test_04_pptx_speaker_notes_injection_and_teleprompter(self):
        prs = Presentation()
        blank = prs.slide_layouts[6]
        prs.slides.add_slide(blank)
        prs.slides.add_slide(blank)
        pptx_file = self.tmp_dir / "sample.pptx"
        prs.save(str(pptx_file))

        inject_speaker_notes_to_pptx(pptx_file, ["第一页口播\n第二行重点", "第二页数据解读"])
        reloaded = Presentation(str(pptx_file))
        self.assertEqual(reloaded.slides[0].notes_slide.notes_text_frame.text, "第一页口播\n第二行重点")
        self.assertEqual(reloaded.slides[1].notes_slide.notes_text_frame.text, "第二页数据解读")

        md_cue = export_teleprompter_markdown(
            "行业本体汇报",
            [DemoPage(id="p1", page_num=1, title="封面", speaker_notes="开场白测试内容")],
        )
        self.assertIn("演讲提词卡：行业本体汇报", md_cue)
        self.assertIn("开场白测试内容", md_cue)

    def test_05_brand_kit_and_bundle_roundtrip_plus_zip_slip_guard(self):
        kit = BrandKit(name="浪潮云洲深蓝规范", main_color="#0F4C81", accent_color="#00A8E8")
        self.store.save_brand_kit(kit)
        kits = self.store.list_brand_kits()
        self.assertEqual(len(kits), 1)
        self.assertEqual(kits[0].name, "浪潮云洲深蓝规范")

        img_p = self.store.save_bytes("proj_b", "slides", "p1.png", b"FAKEPNG")
        proj = DemoProject(
            id="proj_b",
            title="导出包测试",
            pages=[DemoPage(id="p1", page_num=1, title="P1", image_path=str(img_p))],
        )
        self.store.save_project(proj)
        bundle_bytes = self.store.export_project_bundle("proj_b")

        imported = self.store.import_project_bundle(bundle_bytes, new_project_id="proj_b_copy")
        self.assertEqual(imported.id, "proj_b_copy")
        self.assertIn("proj_b_copy", imported.pages[0].image_path)
        self.assertTrue(Path(imported.pages[0].image_path).exists())

        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zf.writestr("project.json", "{}")
            zf.writestr("assets/../../evil.txt", "pwned")
        with self.assertRaises(ValueError):
            self.store.import_project_bundle(bad_buf.getvalue())

    def test_06_sse_job_bus_and_anchor_qa_contact_sheet(self):
        bus = JobEventBus(state_file=self.tmp_dir / "jobs.json")
        job = bus.create_job("generate", "proj_1", total=2)

        async def _consume():
            events = []

            async def _producer():
                await asyncio.sleep(0.02)
                bus.publish(job.job_id, status="running", stage="image_gen", done=1, page_id="p1", message="生成 P1")
                await asyncio.sleep(0.02)
                bus.publish(job.job_id, status="partial", stage="completed", done=1, failed_page_id="p2", message="P2 超时")

            task = asyncio.create_task(_producer())
            async for chunk in bus.stream_sse(job.job_id, heartbeat_seconds=1.0):
                if chunk.startswith("event: progress"):
                    events.append(chunk)
            await task
            return events

        evts = asyncio.run(_consume())
        self.assertGreaterEqual(len(evts), 2)
        final_state = bus.get(job.job_id)
        self.assertEqual(final_state.failed_page_ids, ["p2"])

        pages = [
            DemoPage(id="p1", page_num=1, page_role="封面页", title="封面"),
            DemoPage(id="p2", page_num=2, page_role="目录页", title="目录"),
            DemoPage(id="p3", page_num=3, page_role="内容页", title="核心架构"),
        ]
        anchors = select_anchor_pages(pages)
        self.assertEqual(anchors, ["p1", "p3"])

        est = estimate_generation_cost(pages, stage="draft")
        self.assertEqual(est.page_count, 3)
        self.assertGreater(est.estimated_seconds, 0)

        slide_imgs = []
        for idx, color in enumerate([(30, 58, 138), (15, 23, 42), (14, 165, 233)], start=1):
            p = self.tmp_dir / f"s{idx}.png"
            Image.new("RGB", (640, 360), color=color).save(p)
            slide_imgs.append((idx, str(p)))
        sheet = build_qa_contact_sheet(slide_imgs, self.tmp_dir / "qa" / "sheet.jpg", cols=2)
        self.assertTrue(sheet.exists())

        qa = parse_qa_response(
            '```json\n{"overall_score": 88, "summary": "整体统一", "issues": [{"page_num": 3, "severity": "warning", "category": "color_drift", "summary": "背景偏亮"}]}\n```',
            {1: "p1", 2: "p2", 3: "p3"},
            str(sheet),
        )
        self.assertEqual(qa.overall_score, 88)
        self.assertEqual(qa.issues[0].page_id, "p3")

    def test_07_style_gene_pack_roundtrip_selective_erase_and_white_bg(self):
        # 1. Brand Kit 4-in-1 Style Gene Package export/import roundtrip
        img_buf = io.BytesIO()
        Image.new("RGB", (320, 180), color=(20, 40, 90)).save(img_buf, format="PNG")
        ref_bytes = img_buf.getvalue()

        kit = BrandKit(
            name="四位一体工业风",
            main_color="#0F4C81",
            accent_color="#00A8E8",
            page_prompts={"封面页": "深蓝科技网格背景", "正文页": "左图右表清爽卡片"},
            style_prompt="工业数字孪生极简汇报风",
        )
        ref_p = self.store.save_brand_kit_reference_image(kit.id, "ref.png", ref_bytes)
        kit.reference_image_path = str(ref_p)
        self.store.save_brand_kit(kit)

        pkg = self.store.export_brand_kit_package(kit.id)
        self.assertEqual(pkg["format"], "gemini-ppt-studio-stylegene")
        self.assertTrue(pkg["reference_image_data_url"].startswith("data:image/png;base64,"))

        imported = self.store.import_brand_kit_package(pkg)
        self.assertNotEqual(imported.id, kit.id)
        self.assertEqual(imported.page_prompts["正文页"], "左图右表清爽卡片")
        self.assertIsNotNone(imported.reference_image_path)
        self.assertTrue(Path(imported.reference_image_path).exists())

        # 2. Selective OCR text erase + White-bg remaster via FastAPI TestClient
        from fastapi.testclient import TestClient
        from ppt_engine.config import EngineSettings
        from ppt_engine.schemas import OCRTextItem, Project, SlideCard
        from server import create_app

        class _FakeGemini:
            def generate_image(self, prompt, **kwargs):
                out = io.BytesIO()
                Image.new("RGB", (640, 360), color=(255, 255, 255)).save(out, format="PNG")
                return out.getvalue()

        settings = EngineSettings(data_dir=self.tmp_dir / "api_data", gemini_api_key="test-key")
        app = create_app(settings_override=settings, gemini_override=_FakeGemini())
        client = TestClient(app)

        api_store = ProjectStore(settings.data_dir)
        slide_img_path = api_store.save_bytes("proj_sel", "slides", "p1.png", ref_bytes)
        proj = Project(
            id="proj_sel",
            name="精擦与白底测试",
            pages=[
                SlideCard(
                    id="s1",
                    page_role="正文页",
                    title="测试页",
                    generated_image_path=str(slide_img_path),
                    ocr_items=[
                        OCRTextItem(id="t1", original_text="要擦掉的水印", bounding_box=[100, 100, 180, 400]),
                        OCRTextItem(id="t2", original_text="保留的正文", bounding_box=[300, 100, 380, 500]),
                    ],
                )
            ],
        )
        api_store.save_project(proj)

        # Selective erase only t1
        r_erase = client.post("/api/projects/proj_sel/pages/s1/erase-text", json={"item_ids": ["t1"]})
        self.assertEqual(r_erase.status_code, 200)
        p_after = r_erase.json()["pages"][0]
        self.assertEqual([it["id"] for it in p_after["ocr_items"]], ["t2"])
        self.assertEqual(len(p_after["history"]), 1)

        # One-click white background remaster
        r_wb = client.post("/api/projects/proj_sel/pages/s1/white-bg")
        self.assertEqual(r_wb.status_code, 200)
        p_wb = r_wb.json()["pages"][0]
        self.assertEqual(len(p_wb["history"]), 2)
        self.assertEqual(p_wb["history"][-1]["prompt_note"], "一键纯白底重制")

        # Extract 4-in-1 Brand Kit from project
        r_ext = client.post("/api/brand-kits/from-project/proj_sel")
        self.assertEqual(r_ext.status_code, 200)
        self.assertIsNotNone(r_ext.json().get("reference_image_url"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
