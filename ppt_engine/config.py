"""Configuration & runtime settings for Gemini PPT Studio."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _resolve_data_dir(raw: Optional[str]) -> Path:
    if not raw:
        return (BASE_DIR / "data").resolve()
    p = Path(raw)
    return p.resolve() if p.is_absolute() else (BASE_DIR / p).resolve()


class EngineSettings(BaseModel):
    """Runtime settings for Gemini / Volcengine Ark API models and local storage."""

    provider: Literal["gemini", "volcengine"] = Field(
        default_factory=lambda: (os.getenv("LLM_PROVIDER", "gemini").strip() or "gemini")  # type: ignore[arg-type]
    )
    gemini_api_key: str = Field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip()
    )
    gemini_base_url: str = Field(
        default_factory=lambda: os.getenv("GEMINI_BASE_URL", "").strip()
    )
    text_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_TEXT_MODEL", "gemini-4-hydrogen").strip()
    )
    vision_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip()
    )
    image_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-3").strip()
    )
    api_version: str = Field(
        default_factory=lambda: os.getenv("GEMINI_API_VERSION", "v1beta").strip()
    )

    # Volcengine Ark (火山方舟: DeepSeek + Doubao-Seed + Seedream)
    ark_api_key: str = Field(
        default_factory=lambda: os.getenv("ARK_API_KEY", "").strip()
    )
    ark_base_url: str = Field(
        default_factory=lambda: os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").strip()
    )
    ark_text_model: str = Field(
        default_factory=lambda: os.getenv("ARK_TEXT_MODEL", "deepseek-v4-1-flash-261017").strip()
    )
    ark_vision_model: str = Field(
        default_factory=lambda: os.getenv("ARK_VISION_MODEL", "doubao-seed-2-1-pro-260915").strip()
    )
    ark_image_model: str = Field(
        default_factory=lambda: os.getenv("ARK_IMAGE_MODEL", "doubao-seedream-5-5-261028").strip()
    )

    timeout_ms: int = Field(default=300_000)
    data_dir: Path = Field(
        default_factory=lambda: _resolve_data_dir(os.getenv("DATA_DIR"))
    )
    stagger_seconds: float = Field(default=2.0)
    max_concurrency: int = Field(default=4)

    @staticmethod
    def _mask_key(key: str) -> str:
        if not key:
            return ""
        return f"{key[:6]}...{key[-4:]}" if len(key) > 12 else "****"

    def masked_dict(self) -> dict:
        active_key = self.ark_api_key if self.provider == "volcengine" else self.gemini_api_key
        return {
            "provider": self.provider,
            "has_api_key": bool(active_key),
            "has_gemini_api_key": bool(self.gemini_api_key),
            "api_key_masked": self._mask_key(self.gemini_api_key),
            "gemini_base_url": self.gemini_base_url,
            "text_model": self.text_model,
            "vision_model": self.vision_model,
            "image_model": self.image_model,
            "api_version": self.api_version,
            "has_ark_api_key": bool(self.ark_api_key),
            "ark_api_key_masked": self._mask_key(self.ark_api_key),
            "ark_base_url": self.ark_base_url,
            "ark_text_model": self.ark_text_model,
            "ark_vision_model": self.ark_vision_model,
            "ark_image_model": self.ark_image_model,
            "stagger_seconds": self.stagger_seconds,
            "max_concurrency": self.max_concurrency,
            "data_dir": str(self.data_dir),
        }


def _settings_file(data_dir: Path) -> Path:
    return data_dir / "settings.json"


def load_settings(data_dir: Optional[Path] = None) -> EngineSettings:
    """Load settings from env + persisted data/settings.json (env wins only if file empty)."""
    settings = EngineSettings()
    if data_dir is not None:
        settings.data_dir = Path(data_dir).resolve()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    sf = _settings_file(settings.data_dir)
    if sf.exists():
        try:
            saved = json.loads(sf.read_text(encoding="utf-8"))
            for field in (
                "provider",
                "gemini_api_key",
                "gemini_base_url",
                "text_model",
                "vision_model",
                "image_model",
                "api_version",
                "ark_api_key",
                "ark_base_url",
                "ark_text_model",
                "ark_vision_model",
                "ark_image_model",
                "stagger_seconds",
                "max_concurrency",
            ):
                if field in saved and saved[field] not in (None, ""):
                    setattr(settings, field, saved[field])
        except Exception:
            pass
    return settings


def save_settings(settings: EngineSettings) -> EngineSettings:
    """Persist runtime settings to data/settings.json."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    sf = _settings_file(settings.data_dir)
    payload = {
        "provider": settings.provider,
        "gemini_api_key": settings.gemini_api_key,
        "gemini_base_url": settings.gemini_base_url,
        "text_model": settings.text_model,
        "vision_model": settings.vision_model,
        "image_model": settings.image_model,
        "api_version": settings.api_version,
        "ark_api_key": settings.ark_api_key,
        "ark_base_url": settings.ark_base_url,
        "ark_text_model": settings.ark_text_model,
        "ark_vision_model": settings.ark_vision_model,
        "ark_image_model": settings.ark_image_model,
        "stagger_seconds": settings.stagger_seconds,
        "max_concurrency": settings.max_concurrency,
    }
    sf.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return settings
