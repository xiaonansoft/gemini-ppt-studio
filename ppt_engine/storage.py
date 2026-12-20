"""Thread-safe, atomic local filesystem store for Gemini PPT Studio.

Upgrades over v0.1.0:
1. Per-project reentrant lock (`RLock`) preventing concurrent read/write races
   when `max_concurrency > 1`.
2. Atomic file writes (`tempfile` in same directory + `os.replace`) so
   `project.json` can never be half-written or corrupted on crash/concurrency.
3. `mutate_project()` transactional helper for safe concurrent page updates.
4. Global Brand Kit persistence under `data_dir/brand_kits/`.
5. `.pptstudio.zip` full bundle export & secure zip-slip-checked import.
"""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Type, TypeVar

from urllib.parse import quote

from pydantic import BaseModel

from .models_v2 import BrandKit
from .security import (
    MAX_ZIP_ENTRIES,
    MAX_ZIP_SINGLE_BYTES,
    MAX_ZIP_TOTAL_BYTES,
    is_within_dir,
    validate_raster_image_bytes,
    validate_safe_folder,
    validate_safe_id,
)

TProject = TypeVar("TProject", bound=BaseModel)


def _atomic_write_bytes(target: Path, data: bytes, *, mode: Optional[int] = None) -> None:
    """Write bytes to a sibling temp file and atomically replace `target`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _atomic_write_text(target: Path, text: str, encoding: str = "utf-8", *, mode: Optional[int] = None) -> None:
    _atomic_write_bytes(target, text.encode(encoding), mode=mode)


class ProjectStore:
    """Manages projects, binary assets, brand kits, and zip bundles under `data_dir`."""

    def __init__(self, data_dir: Path, project_cls: Optional[Type[TProject]] = None) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.projects_dir = self.data_dir / "projects"
        self.brand_kits_dir = self.data_dir / "brand_kits"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.brand_kits_dir.mkdir(parents=True, exist_ok=True)

        if project_cls is None:
            from .schemas import Project  # type: ignore
            self._project_cls: Type[Any] = Project
        else:
            self._project_cls = project_cls

        self._locks_guard = threading.Lock()
        self._project_locks: dict[str, threading.RLock] = {}
        self._brand_kit_lock = threading.RLock()

    # ------------------------------------------------------------------
    # Concurrency primitives
    # ------------------------------------------------------------------
    def _get_lock(self, project_id: str) -> threading.RLock:
        safe_id = validate_safe_id(project_id, label="project_id")
        with self._locks_guard:
            lock = self._project_locks.get(safe_id)
            if lock is None:
                lock = threading.RLock()
                self._project_locks[safe_id] = lock
            return lock

    @contextmanager
    def project_lock(self, project_id: str) -> Iterator[None]:
        """Acquire exclusive reentrant lock for a single project."""
        lock = self._get_lock(project_id)
        lock.acquire()
        try:
            yield
        finally:
            lock.release()

    def _resolve_project_dir(self, project_id: str) -> Path:
        safe_id = validate_safe_id(project_id, label="project_id")
        d = (self.projects_dir / safe_id).resolve()
        if not is_within_dir(d, self.projects_dir) or d == self.projects_dir.resolve():
            raise ValueError(f"非法的 project_id: {project_id!r}")
        return d

    def _resolve_brand_kit_dir(self, kit_id: str) -> Path:
        safe_id = validate_safe_id(kit_id, label="kit_id")
        d = (self.brand_kits_dir / safe_id).resolve()
        if not is_within_dir(d, self.brand_kits_dir) or d == self.brand_kits_dir.resolve():
            raise ValueError(f"非法的 kit_id: {kit_id!r}")
        return d

    # ------------------------------------------------------------------
    # Directory & binary asset helpers
    # ------------------------------------------------------------------
    def project_dir(self, project_id: str) -> Path:
        d = self._resolve_project_dir(project_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def subdir(self, project_id: str, name: str) -> Path:
        safe_sub = validate_safe_folder(name)
        pdir = self.project_dir(project_id)
        d = (pdir / safe_sub).resolve()
        if not is_within_dir(d, pdir) or d == pdir:
            raise ValueError(f"非法的子目录名: {name!r}")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_bytes(self, project_id: str, folder: str, filename: str, raw: bytes) -> Path:
        target_dir = self.subdir(project_id, folder)
        safe_name = Path(filename).name
        if not safe_name or safe_name in (".", ".."):
            raise ValueError(f"非法的文件名: {filename!r}")
        out_path = (target_dir / safe_name).resolve()
        if not is_within_dir(out_path, target_dir):
            raise ValueError(f"非法的文件路径: {filename!r}")
        _atomic_write_bytes(out_path, raw)
        return out_path

    def save_unique_bytes(
        self, project_id: str, folder: str, prefix: str, ext: str, raw: bytes
    ) -> Path:
        import re as _re

        ext_clean = _re.sub(r"[^a-zA-Z0-9]", "", ext.lstrip(".")).lower() or "png"
        prefix_clean = _re.sub(r"[^a-zA-Z0-9._-]", "_", prefix).strip("._-") or "file"
        fname = f"{prefix_clean}_{uuid.uuid4().hex[:8]}.{ext_clean}"
        return self.save_bytes(project_id, folder, fname, raw)

    # ------------------------------------------------------------------
    # Project CRUD (thread-safe & atomic)
    # ------------------------------------------------------------------
    def save_project(self, project: Any) -> Any:
        with self.project_lock(project.id):
            project.updated_at = time.time()
            pdir = self.project_dir(project.id)
            meta_file = pdir / "project.json"
            payload = project.model_dump_json(indent=2)
            _atomic_write_text(meta_file, payload, encoding="utf-8")
            return project

    def load_project(self, project_id: str) -> Optional[Any]:
        try:
            pdir = self._resolve_project_dir(project_id)
        except ValueError:
            return None
        with self.project_lock(project_id):
            meta_file = pdir / "project.json"
            if not meta_file.exists():
                return None
            return self._project_cls.model_validate_json(meta_file.read_text(encoding="utf-8"))

    def mutate_project(
        self, project_id: str, mutator: Callable[[Any], Any]
    ) -> Optional[Any]:
        """Atomic read-modify-write under the project's lock.

        Use this inside concurrent slide generation workers so worker A never
        overwrites worker B's completed page result.
        """
        with self.project_lock(project_id):
            proj = self.load_project(project_id)
            if proj is None:
                return None
            updated = mutator(proj)
            target = proj if updated is None else updated
            return self.save_project(target)

    def list_projects(self) -> list[Any]:
        items: list[Any] = []
        if not self.projects_dir.exists():
            return items
        for child in self.projects_dir.iterdir():
            meta = child / "project.json"
            if child.is_dir() and meta.exists():
                try:
                    with self.project_lock(child.name):
                        items.append(
                            self._project_cls.model_validate_json(
                                meta.read_text(encoding="utf-8")
                            )
                        )
                except Exception:
                    continue
        items.sort(key=lambda p: getattr(p, "updated_at", 0.0), reverse=True)
        return items

    def delete_project(self, project_id: str) -> bool:
        pdir = self._resolve_project_dir(project_id)
        with self.project_lock(project_id):
            if pdir.exists() and pdir.is_dir():
                shutil.rmtree(pdir)
                return True
            return False

    def project_exists(self, project_id: str) -> bool:
        try:
            pdir = self._resolve_project_dir(project_id)
        except ValueError:
            return False
        return (pdir / "project.json").is_file()

    def to_media_url(self, file_path: Optional[str]) -> Optional[str]:
        """Convert an absolute path inside data_dir to a URL-encoded `/media/...` path."""
        if not file_path:
            return None
        try:
            rel = Path(file_path).resolve().relative_to(self.data_dir)
            return "/media/" + "/".join(quote(part, safe="") for part in rel.parts)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Global Brand Kit Store (`data_dir/brand_kits/`)
    # ------------------------------------------------------------------
    def save_brand_kit(self, kit: BrandKit) -> BrandKit:
        with self._brand_kit_lock:
            kit.updated_at = time.time()
            kdir = self._resolve_brand_kit_dir(kit.id)
            kdir.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(kdir / "kit.json", kit.model_dump_json(indent=2))
            return kit

    def save_brand_kit_logo(self, kit_id: str, filename: str, raw: bytes) -> Path:
        safe_ext = validate_raster_image_bytes(raw)
        with self._brand_kit_lock:
            kdir = self._resolve_brand_kit_dir(kit_id)
            kdir.mkdir(parents=True, exist_ok=True)
            out_path = kdir / f"logo.{safe_ext}"
            _atomic_write_bytes(out_path, raw)
            return out_path

    def save_brand_kit_master_pptx(
        self, kit_id: str, filename: str, raw: bytes
    ) -> tuple[Path, dict[str, str]]:
        """Validate & store a corporate `.pptx` template and extract theme hints."""
        import zipfile
        from pptx import Presentation
        from .security import parse_safe_xml

        if not raw or len(raw) < 128:
            raise ValueError("上传的 PPTX 母版文件为空或损坏。")
        try:
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                total_uncompressed = 0
                for info in zf.infolist():
                    if ".." in info.filename or info.filename.startswith(("/", "\\")):
                        raise ValueError("PPTX 压缩包内包含不安全路径。")
                    total_uncompressed += info.file_size
                    if total_uncompressed > 120 * 1024 * 1024:
                        raise ValueError("PPTX 解压体积超出安全上限（120 MB）。")
                theme_hints: dict[str, str] = {}
                if "ppt/theme/theme1.xml" in zf.namelist():
                    try:
                        root = parse_safe_xml(zf.read("ppt/theme/theme1.xml"))
                        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                        for tag, out_key in (("accent1", "main_color"), ("accent2", "accent_color")):
                            node = root.find(f".//a:clrScheme/a:{tag}/a:srgbClr", ns)
                            if node is not None and node.attrib.get("val"):
                                theme_hints[out_key] = f"#{node.attrib['val'].upper()[:6]}"
                        ea_font = root.find(".//a:fontScheme/a:majorFont/a:ea", ns)
                        if ea_font is not None and ea_font.attrib.get("typeface"):
                            tf = ea_font.attrib["typeface"].strip()
                            if tf:
                                theme_hints["font_family"] = tf
                    except Exception:
                        pass
        except zipfile.BadZipFile as exc:
            raise ValueError("文件不是有效的 .pptx (OpenXML) 演示文稿。") from exc

        try:
            prs = Presentation(io.BytesIO(raw))
            if len(prs.slide_layouts) == 0:
                raise ValueError("该 PPTX 母版不包含任何可用版式（Slide Layouts）。")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"无法解析 PPTX 母版结构：{exc}") from exc

        with self._brand_kit_lock:
            kdir = self._resolve_brand_kit_dir(kit_id)
            kdir.mkdir(parents=True, exist_ok=True)
            out_path = kdir / "master_template.pptx"
            _atomic_write_bytes(out_path, raw)
            return out_path, theme_hints

    def load_brand_kit(self, kit_id: str) -> Optional[BrandKit]:
        try:
            kdir = self._resolve_brand_kit_dir(kit_id)
        except ValueError:
            return None
        with self._brand_kit_lock:
            f = kdir / "kit.json"
            if not f.exists():
                return None
            return BrandKit.model_validate_json(f.read_text(encoding="utf-8"))

    def list_brand_kits(self) -> list[BrandKit]:
        with self._brand_kit_lock:
            kits: list[BrandKit] = []
            for child in self.brand_kits_dir.iterdir():
                f = child / "kit.json"
                if child.is_dir() and f.exists():
                    try:
                        kits.append(BrandKit.model_validate_json(f.read_text(encoding="utf-8")))
                    except Exception:
                        continue
            kits.sort(key=lambda k: k.updated_at, reverse=True)
            return kits

    def delete_brand_kit(self, kit_id: str) -> bool:
        kdir = self._resolve_brand_kit_dir(kit_id)
        with self._brand_kit_lock:
            if kdir.exists() and kdir.is_dir():
                shutil.rmtree(kdir)
                return True
            return False

    def save_brand_kit_reference_image(self, kit_id: str, filename: str, data: bytes) -> Path:
        safe_ext = validate_raster_image_bytes(data)
        with self._brand_kit_lock:
            kdir = self._resolve_brand_kit_dir(kit_id)
            kdir.mkdir(parents=True, exist_ok=True)
            target = kdir / f"reference.{safe_ext}"
            _atomic_write_bytes(target, data)
            return target

    def export_brand_kit_package(self, kit_id: str) -> dict[str, Any]:
        """Export a portable 4-in-1 `.stylegene.json` package with embedded base64 logo & reference image."""
        kit = self.load_brand_kit(kit_id)
        if kit is None:
            raise FileNotFoundError(f"Brand kit {kit_id} not found")
        kdir = self._resolve_brand_kit_dir(kit_id)

        def _encode_file(path_str: Optional[str]) -> Optional[str]:
            if not path_str:
                return None
            fp = Path(path_str)
            if not is_within_dir(fp, kdir) or not fp.exists() or not fp.is_file():
                return None
            ext = fp.suffix.lower().lstrip(".") or "png"
            mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
            return f"data:{mime};base64,{base64.b64encode(fp.read_bytes()).decode('ascii')}"

        data = kit.model_dump()
        data.pop("logo_path", None)
        data.pop("master_pptx_path", None)
        data.pop("reference_image_path", None)
        if isinstance(data.get("style_gene"), dict):
            data["style_gene"] = {
                k: v for k, v in data["style_gene"].items() if k != "reference_image_path"
            }
        return {
            "format": "gemini-ppt-studio-stylegene",
            "version": "1.0",
            "exported_at": time.time(),
            "brand_kit": data,
            "logo_data_url": _encode_file(kit.logo_path),
            "reference_image_data_url": _encode_file(kit.reference_image_path),
        }

    def import_brand_kit_package(self, payload: dict[str, Any]) -> BrandKit:
        """Import a portable `.stylegene.json` package into local Brand Kit library."""
        if not isinstance(payload, dict) or not isinstance(payload.get("brand_kit"), dict):
            raise ValueError("无效的风格基因包格式（缺少 brand_kit 字段）")

        def _decode_data_url(url: Optional[str]) -> tuple[Optional[bytes], str]:
            if not url or not isinstance(url, str) or "," not in url:
                return None, "png"
            header, b64 = url.split(",", 1)
            if len(b64) > 30 * 1024 * 1024:
                raise ValueError("嵌入图片数据过大。")
            raw = base64.b64decode(b64)
            ext = validate_raster_image_bytes(raw)
            return raw, ext

        raw_kit = dict(payload["brand_kit"])
        new_id = f"bk_{uuid.uuid4().hex[:8]}"
        raw_kit["id"] = new_id
        raw_kit["logo_path"] = None
        raw_kit["master_pptx_path"] = None
        raw_kit["master_pptx_name"] = ""
        raw_kit["reference_image_path"] = None
        if isinstance(raw_kit.get("style_gene"), dict):
            raw_kit["style_gene"] = {
                k: v for k, v in raw_kit["style_gene"].items() if k != "reference_image_path"
            }
        raw_kit["created_at"] = time.time()
        raw_kit["updated_at"] = time.time()

        kit = BrandKit.model_validate(raw_kit)
        logo_bytes, logo_ext = _decode_data_url(payload.get("logo_data_url"))
        if logo_bytes:
            kit.logo_path = str(self.save_brand_kit_logo(new_id, f"logo.{logo_ext}", logo_bytes))
        ref_bytes, ref_ext = _decode_data_url(payload.get("reference_image_data_url"))
        if ref_bytes:
            kit.reference_image_path = str(
                self.save_brand_kit_reference_image(new_id, f"reference.{ref_ext}", ref_bytes)
            )
        return self.save_brand_kit(kit)

    # ------------------------------------------------------------------
    # `.pptstudio.zip` Project Bundle Export / Import
    # ------------------------------------------------------------------
    _PATH_FIELD_NAMES = frozenset(
        {
            "source_image_path",
            "generated_image_path",
            "erased_image_path",
            "svg_path",
            "native_svg_path",
            "bg_image_path",
            "cropped_path",
            "reference_image_path",
            "image_path",
            "thumbnail_path",
            "original_image_path",
            "clean_bg_path",
            "contact_sheet_path",
            "rgba_path",
            "asset_paths",
        }
    )

    def _rewrite_paths(self, obj: Any, old_root: str, new_root: str, *, sanitize_external: bool = False) -> Any:
        if isinstance(obj, str):
            norm_old = old_root.replace("\\", "/").rstrip("/")
            norm_val = obj.replace("\\", "/")
            if norm_val.startswith(norm_old + "/") or norm_val == norm_old:
                suffix = norm_val[len(norm_old):].lstrip("/")
                if not suffix:
                    return new_root
                if new_root.startswith("__"):
                    return f"{new_root}/{suffix}"
                base = Path(new_root).resolve()
                resolved = (base / suffix).resolve()
                if not is_within_dir(resolved, base):
                    raise ValueError(f"Unsafe path reference in bundle: {obj}")
                return str(resolved)
            return obj
        if isinstance(obj, list):
            return [self._rewrite_paths(v, old_root, new_root, sanitize_external=sanitize_external) for v in obj]
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                rewritten = self._rewrite_paths(v, old_root, new_root, sanitize_external=sanitize_external)
                if sanitize_external and k in self._PATH_FIELD_NAMES:
                    base = Path(new_root).resolve()
                    if isinstance(rewritten, str) and rewritten:
                        if not is_within_dir(Path(rewritten), base):
                            rewritten = None
                    elif isinstance(rewritten, list):
                        rewritten = [
                            item for item in rewritten
                            if isinstance(item, str) and is_within_dir(Path(item), base)
                        ]
                out[k] = rewritten
            return out
        return obj

    def export_project_bundle(self, project_id: str) -> bytes:
        """Pack `project.json` + all slide/asset files into a portable `.pptstudio.zip`."""
        pdir = self._resolve_project_dir(project_id)
        with self.project_lock(project_id):
            meta_file = pdir / "project.json"
            if not meta_file.exists():
                raise FileNotFoundError(f"Project {project_id} not found")

            raw_meta = json.loads(meta_file.read_text(encoding="utf-8"))
            portable_meta = self._rewrite_paths(raw_meta, str(pdir.resolve()), "__PROJECT_ROOT__")

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "format": "gemini-ppt-studio-bundle",
                            "version": "2.0",
                            "original_project_id": project_id,
                            "exported_at": time.time(),
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                )
                zf.writestr(
                    "project.json",
                    json.dumps(portable_meta, indent=2, ensure_ascii=False),
                )
                for fpath in pdir.rglob("*"):
                    if not fpath.is_file():
                        continue
                    rel = fpath.relative_to(pdir).as_posix()
                    if rel == "project.json" or rel.endswith(".tmp"):
                        continue
                    zf.write(fpath, arcname=f"assets/{rel}")
            return buf.getvalue()

    def import_project_bundle(
        self, raw_zip: bytes, new_project_id: Optional[str] = None
    ) -> Any:
        """Validate and unpack a `.pptstudio.zip` into a fresh project directory safely."""
        pid = validate_safe_id(new_project_id, label="new_project_id") if new_project_id else f"proj_{uuid.uuid4().hex[:10]}"
        dest_dir = self._resolve_project_dir(pid)

        with self.project_lock(pid):
            if dest_dir.exists():
                raise ValueError(f"项目目录已存在，拒绝覆盖导入: {pid}")
            staging_dir = Path(
                tempfile.mkdtemp(prefix=f".import_{pid}_", dir=str(self.projects_dir))
            )
            try:
                with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_ZIP_ENTRIES:
                        raise ValueError(f"工程包文件数量过多（上限 {MAX_ZIP_ENTRIES}）。")
                    names = [m.filename for m in infos]
                    if "project.json" not in names:
                        raise ValueError("Invalid bundle: missing project.json")

                    total_bytes = 0
                    for member in infos:
                        mpath = Path(member.filename)
                        if mpath.is_absolute() or ".." in mpath.parts or "\\" in member.filename:
                            raise ValueError(f"Unsafe path in bundle: {member.filename}")
                        if member.file_size > MAX_ZIP_SINGLE_BYTES:
                            raise ValueError(f"工程包内单文件过大: {member.filename}")
                        total_bytes += member.file_size
                        if total_bytes > MAX_ZIP_TOTAL_BYTES:
                            raise ValueError("工程包解压总大小超出安全限制。")

                    allowed_bundle_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf", ".pptx", ".md", ".json", ".txt"}
                    for member in infos:
                        if member.is_dir() or not member.filename.startswith("assets/"):
                            continue
                        rel_asset = member.filename[len("assets/"):]
                        if not rel_asset:
                            continue
                        ext = Path(rel_asset).suffix.lower()
                        if ext and ext not in allowed_bundle_exts:
                            raise ValueError(f"工程包包含不允许的文件类型: {member.filename}")
                        out_file = (staging_dir / rel_asset).resolve()
                        if not is_within_dir(out_file, staging_dir):
                            raise ValueError(f"Path escape detected: {member.filename}")
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(member, "r") as src:
                            data = src.read(MAX_ZIP_SINGLE_BYTES + 1)
                        if len(data) > MAX_ZIP_SINGLE_BYTES:
                            raise ValueError(f"工程包内单文件解压超出限制: {member.filename}")
                        _atomic_write_bytes(out_file, data)

                    with zf.open("project.json", "r") as pf:
                        meta_raw = pf.read(MAX_ZIP_SINGLE_BYTES + 1)
                    if len(meta_raw) > MAX_ZIP_SINGLE_BYTES:
                        raise ValueError("project.json 过大。")
                    portable_meta = json.loads(meta_raw.decode("utf-8"))
                    portable_meta["id"] = pid
                    hydrated = self._rewrite_paths(
                        portable_meta,
                        "__PROJECT_ROOT__",
                        str(dest_dir.resolve()),
                        sanitize_external=True,
                    )
                    project = self._project_cls.model_validate(hydrated)
                    project.updated_at = time.time()
                    _atomic_write_text(
                        staging_dir / "project.json",
                        project.model_dump_json(indent=2),
                        encoding="utf-8",
                    )
                os.replace(staging_dir, dest_dir)
                return project
            except Exception:
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                raise
