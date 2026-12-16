"""Local filesystem project & binary asset store for Gemini PPT Studio."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from .schemas import Project


class ProjectStore:
    """Manages projects and slide/asset files under `data_dir/projects/<id>/`."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.projects_dir = self.data_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    def project_dir(self, project_id: str) -> Path:
        safe_id = Path(project_id).name
        d = self.projects_dir / safe_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def subdir(self, project_id: str, name: str) -> Path:
        d = self.project_dir(project_id) / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_bytes(self, project_id: str, folder: str, filename: str, raw: bytes) -> Path:
        target_dir = self.subdir(project_id, folder)
        safe_name = Path(filename).name
        out_path = target_dir / safe_name
        out_path.write_bytes(raw)
        return out_path

    def save_unique_bytes(self, project_id: str, folder: str, prefix: str, ext: str, raw: bytes) -> Path:
        ext_clean = ext.lstrip(".") or "png"
        fname = f"{prefix}_{uuid.uuid4().hex[:8]}.{ext_clean}"
        return self.save_bytes(project_id, folder, fname, raw)

    def save_project(self, project: Project) -> Project:
        project.updated_at = time.time()
        pdir = self.project_dir(project.id)
        meta_file = pdir / "project.json"
        meta_file.write_text(
            project.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return project

    def load_project(self, project_id: str) -> Optional[Project]:
        pdir = self.projects_dir / Path(project_id).name
        meta_file = pdir / "project.json"
        if not meta_file.exists():
            return None
        return Project.model_validate_json(meta_file.read_text(encoding="utf-8"))

    def list_projects(self) -> list[Project]:
        items: list[Project] = []
        if not self.projects_dir.exists():
            return items
        for child in self.projects_dir.iterdir():
            meta = child / "project.json"
            if child.is_dir() and meta.exists():
                try:
                    items.append(Project.model_validate_json(meta.read_text(encoding="utf-8")))
                except Exception:
                    continue
        items.sort(key=lambda p: p.updated_at, reverse=True)
        return items

    def delete_project(self, project_id: str) -> bool:
        pdir = self.projects_dir / Path(project_id).name
        if pdir.exists() and pdir.is_dir():
            shutil.rmtree(pdir)
            return True
        return False

    def to_media_url(self, file_path: Optional[str]) -> Optional[str]:
        """Convert an absolute path inside data_dir to a `/media/...` URL path."""
        if not file_path:
            return None
        try:
            rel = Path(file_path).resolve().relative_to(self.data_dir)
            return "/media/" + rel.as_posix()
        except Exception:
            return None
