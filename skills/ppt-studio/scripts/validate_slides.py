#!/usr/bin/env python3
"""
validate_slides.py — PPT 设计稿前置质检器（借鉴 pptx-deck-creation 审计机制）

功能：
1. 检查每页 P*.md 是否符合标准 5 段结构（定位/上屏文案/版面规范/效果图指令/演讲备注）。
2. 检查行业术语黑名单（如禁止出现“影子验证”“旁路试运行”“签字：____”等）。
3. 统计「## 2. 上屏精简文案」实际字数，拦截信息过载的 Word 贴图页。
4. 校验「## 4. 效果图生成指令」非空，避免盲目烧图。

用法：
    python validate_slides.py --md-dir ./slides_md --rules ../references/terminology-rules.json
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple


def extract_section(text: str, section_prefix: str) -> str:
    """提取指定二级标题（如 '## 2.'）到下一个 '##' 之间的正文。"""
    pattern = rf"(?ms)^{re.escape(section_prefix)}[^\n]*\n(.*?)(?=^##\s|\Z)"
    m = re.search(pattern, text)
    return m.group(1).strip() if m else ""


def count_visible_chars(md_block: str) -> int:
    """统计上屏 Markdown 块中的可读文字数（去除 Markdown 语法符号与空白）。"""
    cleaned = re.sub(r"[#*`>|_\-\[\]\(\)]", "", md_block)
    cleaned = re.sub(r"\s+", "", cleaned)
    return len(cleaned)


def validate_file(md_path: Path, rules: Dict) -> Tuple[List[str], List[str], Dict]:
    text = md_path.read_text(encoding="utf-8")
    errors: List[str] = []
    warnings: List[str] = []

    # 1. 结构完整性检查
    for sec in rules.get("required_sections", []):
        if not re.search(rf"(?m)^{re.escape(sec)}", text):
            errors.append(f"缺少必备章节 `{sec}`")

    # 2. 效果图生成指令非空检查（兼容历史编号如 '## 5. 效果图生成指令'）
    prompt_sec = extract_section(text, "## 4.")
    if "画面构图" not in prompt_sec and "效果图" not in prompt_sec:
        m_prompt = re.search(r"(?ms)^##\s*\d+\.\s*效果图生成指令[^\n]*\n(.*?)(?=^##\s|\Z)", text)
        if m_prompt and m_prompt.group(1).strip():
            warnings.append("效果图生成指令章节编号非 `## 4.`，建议统一修正为 `## 4.`")
            prompt_sec = m_prompt.group(1).strip()
        else:
            errors.append("缺少有效的 `## 4. 效果图生成指令` 内容")
    elif len(prompt_sec) < 40:
        warnings.append("效果图生成指令偏短（< 40 字），可能无法稳定控制版式")

    # 3. 上屏文案字数检查
    onscreen_sec = extract_section(text, "## 2.")
    char_count = count_visible_chars(onscreen_sec)
    is_table = "| :---" in onscreen_sec or "|---" in onscreen_sec
    is_mockup = "原型" in md_path.name or "UI" in onscreen_sec
    limits = rules.get("word_count_limits", {})
    if is_mockup:
        max_limit = limits.get("mockup_slide_max_chars", 540)
    elif is_table:
        max_limit = limits.get("table_slide_max_chars", 460)
    else:
        max_limit = limits.get("normal_slide_max_chars", 420)
    warn_limit = limits.get("warn_chars", 340)

    if char_count == 0:
        errors.append("`## 2. 上屏精简文案` 为空")
    elif char_count > max_limit:
        errors.append(f"上屏文案过长（{char_count} 字 > 上限 {max_limit} 字），存在 Word 贴图风险")
    elif char_count > warn_limit and not is_table:
        warnings.append(f"上屏文案偏密（{char_count} 字 > 建议值 {warn_limit} 字），建议进一步精简")

    # 4. 禁用词 / 行业术语校验（扫描全文，含上屏与备注）
    for rule in rules.get("forbidden_terms", []):
        term = rule["term"]
        severity = rule.get("severity", "ERROR").upper()
        max_allowed = rule.get("max_allowed_per_slide", 0)
        count = text.count(term)
        if count > max_allowed:
            msg = f"命中词汇 `{term}` ({count}次) → 建议：{rule.get('replacement', '')}（{rule.get('reason', '')}）"
            if severity == "ERROR":
                errors.append(msg)
            else:
                warnings.append(msg)

    stats = {
        "file": md_path.name,
        "onscreen_chars": char_count,
        "is_table": is_table,
        "errors": len(errors),
        "warnings": len(warnings),
    }
    return errors, warnings, stats


def main():
    parser = argparse.ArgumentParser(description="PPT 逐页 Markdown 设计稿前置质检器")
    parser.add_argument("--md-dir", required=True, help="包含 P01_*.md ~ PNN_*.md 的目录")
    parser.add_argument(
        "--rules",
        default=str(Path(__file__).resolve().parent.parent / "references" / "terminology-rules.json"),
        help="术语与质检规则 JSON 路径",
    )
    parser.add_argument("--strict", action="store_true", help="将 WARN 也视为失败（返回非零退出码）")
    args = parser.parse_args()

    md_dir = Path(args.md_dir)
    rules_path = Path(args.rules)

    if not md_dir.is_dir():
        print(f"[FATAL] 目录不存在: {md_dir}", file=sys.stderr)
        sys.exit(2)
    if not rules_path.is_file():
        print(f"[FATAL] 规则文件不存在: {rules_path}", file=sys.stderr)
        sys.exit(2)

    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    slide_files = sorted(
        p for p in md_dir.glob("*.md") if re.match(r"^P\d+", p.name, re.IGNORECASE)
    )
    if not slide_files:
        print(f"[FATAL] 在 {md_dir} 未找到 P01_*.md 格式的幻灯片设计稿", file=sys.stderr)
        sys.exit(2)

    total_errors = 0
    total_warnings = 0

    print(f"=== PPT Studio 前置质检报告（共 {len(slide_files)} 页）===")
    for sf in slide_files:
        errs, warns, st = validate_file(sf, rules)
        total_errors += len(errs)
        total_warnings += len(warns)
        badge = "PASS" if not errs and not warns else ("FAIL" if errs else "WARN")
        kind = "表格页" if st["is_table"] else "图文页"
        print(f"[{badge}] {sf.name} | {kind} | 上屏 {st['onscreen_chars']} 字")
        for e in errs:
            print(f"    ❌ ERROR: {e}")
        for w in warns:
            print(f"    ⚠️  WARN : {w}")

    print("-" * 60)
    print(f"汇总：页面 {len(slide_files)} | ERROR {total_errors} | WARN {total_warnings}")
    if total_errors > 0 or (args.strict and total_warnings > 0):
        print("❌ 质检未通过，请先修复后再进入生图环节。")
        sys.exit(1)
    print("✅ 质检通过，可以安全进入串行生图流程！")


if __name__ == "__main__":
    main()
