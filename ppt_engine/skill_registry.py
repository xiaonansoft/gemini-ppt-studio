"""Dynamic PPT Prompt Skill registry backed directly by `skills/*/SKILL.md` + `skill.json`.

Single Source of Truth:
- Coding agents (Antigravity, Claude Code, Cursor, WorkBuddy) discover and read `skills/<id>/SKILL.md`.
- The Gemini PPT Studio backend parses the exact same `skills/<id>/SKILL.md` + `skill.json` at runtime
  (with mtime caching for zero-restart hot reload) and injects the skill's rules into outline generation,
  document splitting, global visual blueprint, and slide rendering.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from .schemas import ColorPalette

DEFAULT_SKILLS_ROOT = Path(__file__).resolve().parent.parent / "skills"

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_HEADING_H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_FENCED_BLOCK_RE = re.compile(r"```(?:markdown|md|text)?\s*\n(.*?)```", re.DOTALL)


class PromptSkill(BaseModel):
    id: str
    order: int = 100
    title: str
    short_label: str = ""
    badge: str = ""
    tagline: str = ""
    sources: list[str] = Field(default_factory=list)
    recommended_for: list[str] = Field(default_factory=list)
    preset_style: str = "简洁商务"
    default_pages: int = 10
    palette: ColorPalette = Field(default_factory=ColorPalette)
    description: str = ""
    outline_rules: str = ""
    split_rules: str = ""
    visual_rules: str = ""
    external_script_prompt: str = ""
    raw_markdown: str = ""
    skill_dir: str = ""

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "order": self.order,
            "title": self.title,
            "short_label": self.short_label or self.title,
            "badge": self.badge,
            "tagline": self.tagline,
            "sources": self.sources,
            "recommended_for": self.recommended_for,
            "preset_style": self.preset_style,
            "default_pages": self.default_pages,
            "palette": self.palette.model_dump(),
            "description": self.description,
            "outline_rules": self.outline_rules,
            "split_rules": self.split_rules,
            "visual_rules": self.visual_rules,
            "external_script_prompt": self.external_script_prompt,
        }

    def to_detail_dict(self) -> dict[str, Any]:
        data = self.to_summary_dict()
        data["raw_markdown"] = self.raw_markdown
        return data


def _extract_description_from_frontmatter(md_text: str) -> tuple[str, str]:
    """Return `(description, body_without_frontmatter)`."""
    m = _FRONTMATTER_RE.match(md_text)
    if not m:
        return "", md_text
    fm = m.group(1)
    body = md_text[m.end() :]
    desc_lines: list[str] = []
    in_desc = False
    for line in fm.splitlines():
        if line.startswith("description:"):
            rest = line.partition(":")[2].strip()
            if rest not in ("", ">", ">-", "|", "|-"):
                desc_lines.append(rest.strip("\"'"))
            in_desc = True
            continue
        if in_desc:
            if line.startswith((" ", "\t")):
                desc_lines.append(line.strip())
            else:
                in_desc = False
    return " ".join(desc_lines).strip(), body


def _parse_skill_markdown_sections(md_text: str) -> dict[str, str]:
    desc, body = _extract_description_from_frontmatter(md_text)
    matches = list(_HEADING_H2_RE.finditer(body))
    sections: dict[str, str] = {"description": desc}
    for idx, match in enumerate(matches):
        heading = match.group(1).strip()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        chunk = body[start:end].strip()
        if "叙事" in heading or "大纲" in heading or "Outline" in heading:
            sections["outline_rules"] = chunk
        elif "拆页" in heading or "净化" in heading or "Split" in heading:
            sections["split_rules"] = chunk
        elif "视觉" in heading or "护栏" in heading or "Visual" in heading:
            sections["visual_rules"] = chunk
        elif "剧本" in heading or "外部" in heading or "External" in heading:
            fenced = _FENCED_BLOCK_RE.search(chunk)
            sections["external_script_prompt"] = (fenced.group(1) if fenced else chunk).strip()
    return sections


_CACHE: dict[Path, tuple[tuple[tuple[str, int, int], ...], list[PromptSkill]]] = {}


def _compute_signature(root: Path) -> tuple[tuple[str, int, int], ...]:
    if not root.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for manifest in sorted(root.glob("*/skill.json")):
        skill_md = manifest.parent / "SKILL.md"
        if not skill_md.is_file():
            continue
        st_j = manifest.stat()
        st_m = skill_md.stat()
        entries.append((manifest.parent.name, st_j.st_mtime_ns, st_m.st_mtime_ns))
    return tuple(entries)


def load_prompt_skills(skills_root: Optional[Path] = None) -> list[PromptSkill]:
    root = (skills_root or DEFAULT_SKILLS_ROOT).resolve()
    sig = _compute_signature(root)
    cached = _CACHE.get(root)
    if cached is not None and cached[0] == sig:
        return cached[1]

    loaded: list[PromptSkill] = []
    if root.is_dir():
        for manifest_path in sorted(root.glob("*/skill.json")):
            md_path = manifest_path.parent / "SKILL.md"
            if not md_path.is_file():
                continue
            try:
                meta = json.loads(manifest_path.read_text(encoding="utf-8"))
                raw_md = md_path.read_text(encoding="utf-8")
            except (OSError, json.JSONDecodeError):
                continue
            sections = _parse_skill_markdown_sections(raw_md)
            pal_raw = meta.get("palette") or {}
            palette = ColorPalette(
                main=pal_raw.get("main", "#1E3A8A"),
                secondary=pal_raw.get("secondary", "#FFFFFF"),
                accent=pal_raw.get("accent", "#2563EB"),
            )
            skill_id = str(meta.get("id") or manifest_path.parent.name).strip()
            loaded.append(
                PromptSkill(
                    id=skill_id,
                    order=int(meta.get("order", 100)),
                    title=str(meta.get("title") or skill_id),
                    short_label=str(meta.get("short_label") or meta.get("title") or skill_id),
                    badge=str(meta.get("badge") or ""),
                    tagline=str(meta.get("tagline") or ""),
                    sources=[str(x) for x in (meta.get("sources") or [])],
                    recommended_for=[str(x) for x in (meta.get("recommended_for") or [])],
                    preset_style=str(meta.get("preset_style") or "简洁商务"),
                    default_pages=int(meta.get("default_pages", 10)),
                    palette=palette,
                    description=sections.get("description", ""),
                    outline_rules=sections.get("outline_rules", ""),
                    split_rules=sections.get("split_rules", ""),
                    visual_rules=sections.get("visual_rules", ""),
                    external_script_prompt=sections.get("external_script_prompt", ""),
                    raw_markdown=raw_md,
                    skill_dir=str(manifest_path.parent),
                )
            )

    loaded.sort(key=lambda s: (s.order, s.id))
    _CACHE[root] = (sig, loaded)
    return loaded


def list_prompt_skill_summaries(skills_root: Optional[Path] = None) -> list[dict[str, Any]]:
    return [s.to_summary_dict() for s in load_prompt_skills(skills_root)]


def get_prompt_skill(skill_id: Optional[str], skills_root: Optional[Path] = None) -> Optional[PromptSkill]:
    if not skill_id:
        return None
    norm = skill_id.strip().lower()
    if not norm:
        return None
    for s in load_prompt_skills(skills_root):
        if s.id.lower() == norm or s.short_label.lower() == norm or s.title.lower() == norm:
            return s
    return None
