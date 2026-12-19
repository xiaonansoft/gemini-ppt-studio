"""Modern Google GenAI Interactions API client wrapper (v1beta, Gemini 4 + Nano Banana 3)."""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from typing import Any, Optional, Sequence, Type, TypeVar

from google import genai
from pydantic import BaseModel

from .config import EngineSettings
from .security import sanitize_svg, validate_external_url

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class GeminiClientError(RuntimeError):
    """Raised when a Gemini API call fails after retries."""


def _detect_mime(raw_bytes: bytes) -> str:
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"RIFF") and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _strip_json_fences(text: str) -> str:
    s = (text or "").strip().lstrip("\ufeff")
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _extract_image_from_interaction(interaction: Any) -> tuple[bytes, str]:
    """Extract raw image bytes and mime_type from an Interaction response."""
    out_img = getattr(interaction, "output_image", None)
    if out_img and getattr(out_img, "data", None):
        data = out_img.data
        raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
        mime = getattr(out_img, "mime_type", None) or _detect_mime(raw)
        return raw, mime

    steps = getattr(interaction, "steps", None) or []
    for step in reversed(steps):
        if getattr(step, "type", None) != "model_output":
            continue
        for item in reversed(getattr(step, "content", None) or []):
            if getattr(item, "type", None) == "image" and getattr(item, "data", None):
                data = item.data
                raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
                mime = getattr(item, "mime_type", None) or _detect_mime(raw)
                return raw, mime

    raise GeminiClientError("Gemini Interactions API 未返回图像内容，请检查提示词或模型配额。")


def _extract_svg_and_png_from_interaction(interaction: Any) -> tuple[Optional[str], Optional[bytes]]:
    """Extract layered SVG text and flattened PNG preview from an svg_layering interaction."""
    svg_text: Optional[str] = None
    png_bytes: Optional[bytes] = None
    steps = getattr(interaction, "steps", None) or []
    for step in steps:
        if getattr(step, "type", None) != "model_output":
            continue
        for item in getattr(step, "content", None) or []:
            if getattr(item, "type", None) == "image" and getattr(item, "data", None):
                mime = str(getattr(item, "mime_type", "") or "").lower()
                raw = base64.b64decode(item.data) if isinstance(item.data, str) else bytes(item.data)
                if "svg" in mime:
                    raw_svg = raw.decode("utf-8", errors="replace")
                    try:
                        svg_text = sanitize_svg(raw_svg)
                    except ValueError:
                        svg_text = None
                else:
                    png_bytes = raw
    if png_bytes is None:
        out_img = getattr(interaction, "output_image", None)
        if out_img and getattr(out_img, "data", None):
            raw = base64.b64decode(out_img.data) if isinstance(out_img.data, str) else bytes(out_img.data)
            if "svg" in str(getattr(out_img, "mime_type", "") or "").lower():
                raw_svg = raw.decode("utf-8", errors="replace")
                try:
                    svg_text = sanitize_svg(raw_svg)
                except ValueError:
                    svg_text = None
            else:
                png_bytes = raw
    return svg_text, png_bytes


class GeminiService:
    """Unified Gemini API service using google-genai Interactions API (v1beta)."""

    def __init__(self, settings: EngineSettings) -> None:
        self.settings = settings
        self._client: Optional[genai.Client] = None
        self._client_lock = threading.Lock()

    def _get_client(self) -> genai.Client:
        with self._client_lock:
            if self._client is not None:
                return self._client
            if not self.settings.gemini_api_key:
                raise GeminiClientError(
                    "未配置 GEMINI_API_KEY。请在右上角「模型设置」中填写，或设置环境变量 GEMINI_API_KEY。"
                )
            http_opts: dict[str, Any] = {
                "api_version": self.settings.api_version or "v1beta",
                "timeout": self.settings.timeout_ms,
            }
            if self.settings.gemini_base_url:
                try:
                    http_opts["base_url"] = validate_external_url(self.settings.gemini_base_url)
                except ValueError as exc:
                    raise GeminiClientError(f"非法的 GEMINI_BASE_URL: {exc}") from exc
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options=http_opts,
            )
            return self._client

    def _call_with_retry(self, fn, *, retries: int = 3, base_delay: float = 1.5, model_name: str = "") -> Any:
        last_err: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                return fn()
            except Exception as exc:
                last_err = exc
                msg = str(exc).lower()
                status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                try:
                    status_int = int(status_code) if status_code is not None else None
                except (TypeError, ValueError):
                    status_int = None
                is_4xx_non_retry = status_int in (400, 401, 402, 403) or bool(
                    re.search(r"(?:http[/\s]+|status[:\s=]+|code[:\s=]+|\berror[:\s]+)(?:400|401|402|403)\b", msg)
                )
                non_retryable = is_4xx_non_retry or any(
                    marker in msg
                    for marker in (
                        "invalid_argument",
                        "permission_denied",
                        "api key not valid",
                        "invalid api key",
                        "limit: 0",
                        "prepayment credits are depleted",
                    )
                )
                if non_retryable or attempt >= retries:
                    if "limit: 0" in msg:
                        label = model_name or self.settings.text_model
                        raise GeminiClientError(
                            f"当前 Gemini API Key 处于 Free Tier，模型 {label} 限额为 0。"
                            "请在 Google AI Studio (https://aistudio.google.com/api-keys) 为该项目开启结算（Paid Tier）后再试。"
                        ) from exc
                    if status_int == 402 or "prepayment credits are depleted" in msg or bool(
                        re.search(r"(?:http[/\s]+|status[:\s=]+|code[:\s=]+)402\b", msg)
                    ):
                        raise GeminiClientError(
                            "当前 Gemini API Key 的预付/试用额度已耗尽（HTTP 402），请在 Google AI Studio 激活结算或充值后再试。"
                        ) from exc
                    raise GeminiClientError(f"Gemini API 调用失败: {exc}") from exc
                delay = base_delay * (2 ** (attempt - 1))
                logger.warning("Gemini transient error (attempt %d/%d): %s; retrying in %.1fs", attempt, retries, exc, delay)
                time.sleep(delay)
        raise GeminiClientError(f"Gemini API 调用失败: {last_err}")

    @staticmethod
    def _build_multimodal_input(
        prompt: str,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
    ) -> Any:
        if not labeled_images:
            return prompt
        blocks: list[dict[str, Any]] = []
        for label, img_bytes in labeled_images:
            if label:
                blocks.append({"type": "text", "text": label})
            blocks.append(
                {
                    "type": "image",
                    "mime_type": _detect_mime(img_bytes),
                    "data": base64.b64encode(img_bytes).decode("utf-8"),
                }
            )
        blocks.append({"type": "text", "text": prompt})
        return blocks

    def generate_text(
        self,
        prompt: str,
        *,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.4,
        use_search: bool = False,
        system_instruction: Optional[str] = None,
    ) -> str:
        client = self._get_client()
        target_model = model or self.settings.text_model
        input_payload = self._build_multimodal_input(prompt, labeled_images)

        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": input_payload,
            "generation_config": {"temperature": temperature},
            "store": False,
        }
        if use_search:
            kwargs["tools"] = [{"type": "google_search"}]
        if system_instruction:
            kwargs["system_instruction"] = system_instruction

        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), model_name=target_model)
        return (getattr(interaction, "output_text", None) or "").strip()

    def generate_structured(
        self,
        prompt: str,
        schema_cls: Type[T],
        *,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.2,
        thinking_level: Optional[str] = None,
        use_search: bool = False,
        system_instruction: Optional[str] = None,
    ) -> T:
        client = self._get_client()
        target_model = model or self.settings.text_model
        input_payload = self._build_multimodal_input(prompt, labeled_images)

        gen_cfg: dict[str, Any] = {"temperature": temperature}
        if thinking_level:
            gen_cfg["thinking_level"] = thinking_level

        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": input_payload,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema_cls.model_json_schema(),
            },
            "generation_config": gen_cfg,
            "store": False,
        }
        if use_search:
            kwargs["tools"] = [{"type": "google_search"}]
        if system_instruction:
            kwargs["system_instruction"] = system_instruction

        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), model_name=target_model)
        raw_text = _strip_json_fences(getattr(interaction, "output_text", None) or "")
        if not raw_text:
            raise GeminiClientError(f"模型 {target_model} 未返回结构化 JSON 内容。")
        try:
            return schema_cls.model_validate_json(raw_text)
        except Exception as first_exc:
            # Fallback: slice outermost JSON object/array if model added wrapper prose
            start_obj, start_arr = raw_text.find("{"), raw_text.find("[")
            if start_obj != -1 and (start_arr == -1 or start_obj < start_arr):
                end_obj = raw_text.rfind("}")
                sliced = raw_text[start_obj : end_obj + 1] if end_obj >= start_obj else ""
            elif start_arr != -1:
                end_arr = raw_text.rfind("]")
                sliced = raw_text[start_arr : end_arr + 1] if end_arr >= start_arr else ""
            else:
                sliced = ""
            if not sliced:
                err = GeminiClientError(f"模型 {target_model} 返回了无效 JSON: {first_exc}")
                err.raw_text = raw_text  # type: ignore[attr-defined]
                raise err from first_exc
            try:
                parsed = json.loads(sliced)
                return schema_cls.model_validate(parsed)
            except Exception as parse_exc:
                err = GeminiClientError(f"模型 {target_model} 返回的结构化 JSON 校验失败: {parse_exc}")
                err.raw_text = raw_text  # type: ignore[attr-defined]
                raise err from parse_exc

    def generate_image(
        self,
        prompt: str,
        *,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
        model: Optional[str] = None,
        aspect_ratio: str = "16:9",
        image_size: str = "2K",
        thinking_level: str = "medium",
        use_search: bool = False,
        mime_type: str = "image/png",
    ) -> bytes:
        client = self._get_client()
        target_model = model or self.settings.image_model
        # Nano Banana 3 supports thinking_level: minimal | medium | high (never "low")
        tl = thinking_level if thinking_level in ("minimal", "medium", "high") else "medium"
        input_payload = self._build_multimodal_input(prompt, labeled_images)

        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": input_payload,
            "response_modalities": ["text", "image"],
            "generation_config": {"thinking_level": tl},
            "response_format": {
                "type": "image",
                "mime_type": mime_type,
                "aspect_ratio": aspect_ratio,
                "image_size": image_size,
            },
            "store": False,
        }
        if use_search:
            kwargs["tools"] = [{"type": "google_search"}]

        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), retries=2, base_delay=2.0)
        raw, _ = _extract_image_from_interaction(interaction)
        return raw

    def generate_transparent_image(
        self,
        prompt: str,
        *,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
        model: Optional[str] = None,
        aspect_ratio: str = "4:3",
        image_size: str = "2K",
        thinking_level: str = "medium",
    ) -> bytes:
        """Nano Banana 3 native RGBA transparent cutout generation (`response_format.background='transparent'`) on v1beta."""
        client = self._get_client()
        target_model = model or self.settings.image_model
        tl = thinking_level if thinking_level in ("minimal", "medium", "high") else "medium"
        input_payload = self._build_multimodal_input(prompt, labeled_images)

        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": input_payload,
            "response_modalities": ["text", "image"],
            "generation_config": {"thinking_level": tl},
            "response_format": {
                "type": "image",
                "background": "transparent",
                "mime_type": "image/png",
                "aspect_ratio": aspect_ratio,
                "image_size": image_size,
            },
            "store": False,
        }
        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), retries=2, base_delay=2.0)
        raw, _ = _extract_image_from_interaction(interaction)
        return raw

    def edit_image_with_hard_mask(
        self,
        base_image_bytes: bytes,
        mask_image_bytes: bytes,
        prompt: str,
        *,
        extra_images: Optional[Sequence[tuple[str, bytes]]] = None,
        model: Optional[str] = None,
        aspect_ratio: str = "16:9",
        image_size: str = "2K",
        thinking_level: str = "medium",
    ) -> bytes:
        """Nano Banana 3 native hard-mask editing on v1beta (white > 127 = edit, black = preserve)."""
        client = self._get_client()
        target_model = model or self.settings.image_model
        tl = thinking_level if thinking_level in ("minimal", "medium", "high") else "medium"

        blocks: list[dict[str, Any]] = [
            {
                "type": "image",
                "mime_type": _detect_mime(base_image_bytes),
                "data": base64.b64encode(base_image_bytes).decode("utf-8"),
                "annotations": [{"type": "image_metadata", "reference_type": "base_image"}],
            },
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(mask_image_bytes).decode("utf-8"),
                "annotations": [{"type": "image_metadata", "reference_type": "mask"}],
            },
        ]
        for label, img_bytes in (extra_images or []):
            if label:
                blocks.append({"type": "text", "text": label})
            blocks.append(
                {
                    "type": "image",
                    "mime_type": _detect_mime(img_bytes),
                    "data": base64.b64encode(img_bytes).decode("utf-8"),
                }
            )
        blocks.append({"type": "text", "text": prompt})

        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": blocks,
            "response_modalities": ["image"],
            "generation_config": {"thinking_level": tl},
            "response_format": {
                "type": "image",
                "mime_type": "image/png",
                "aspect_ratio": aspect_ratio,
                "image_size": image_size,
            },
            "store": False,
        }
        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), retries=2, base_delay=2.0)
        raw, _ = _extract_image_from_interaction(interaction)
        return raw

    def upscale_image(
        self,
        image_bytes: bytes,
        *,
        target_size: str = "4K",
        model: Optional[str] = None,
    ) -> bytes:
        """Nano Banana 3 direct image upscaling (image-only input, omit aspect_ratio)."""
        client = self._get_client()
        target_model = model or self.settings.image_model
        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": [
                {
                    "type": "image",
                    "mime_type": _detect_mime(image_bytes),
                    "data": base64.b64encode(image_bytes).decode("utf-8"),
                }
            ],
            "response_modalities": ["image"],
            "generation_config": {"image_config": {"task": "upscale"}},
            "response_format": {
                "type": "image",
                "image_size": target_size,
                "mime_type": "image/png",
            },
            "store": False,
        }
        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), retries=2, base_delay=2.0)
        raw, _ = _extract_image_from_interaction(interaction)
        return raw

    def generate_layered_svg(
        self,
        prompt: str,
        *,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
        aspect_ratio: str = "16:9",
        image_size: str = "2K",
        thinking_level: str = "medium",
        model: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[bytes]]:
        """Nano Banana 3 native layered SVG generation (returns editable SVG + PNG preview)."""
        client = self._get_client()
        target_model = model or self.settings.image_model
        tl = thinking_level if thinking_level in ("medium", "high") else "medium"
        input_payload = self._build_multimodal_input(prompt, labeled_images)
        kwargs: dict[str, Any] = {
            "model": target_model,
            "input": input_payload,
            "response_modalities": ["text", "image"],
            "generation_config": {
                "image_config": {"task": "svg_layering"},
                "thinking_level": tl,
            },
            "response_format": {
                "type": "image",
                "aspect_ratio": aspect_ratio,
                "image_size": image_size,
            },
            "store": False,
        }
        interaction = self._call_with_retry(lambda: client.interactions.create(**kwargs), retries=2, base_delay=2.0)
        return _extract_svg_and_png_from_interaction(interaction)
