"""Volcengine Ark (火山方舟) multi-model client adapter:
- Text / Blueprint / SVG: DeepSeek-V4.1-Flash (`deepseek-v4-1-flash-261017`)
- Vision / OCR / Grounding: Doubao-Seed-2.1-pro (`doubao-seed-2-1-pro-260915`)
- Image / Transparent RGBA / Inpainting: Doubao-Seedream-5.5 / 5.0-flash / 4.0

Implements the exact same public interface as `GeminiService` so `PPTWorkflowEngine`
and `server.py` can switch providers seamlessly.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import time
from typing import Any, Optional, Sequence, Type, TypeVar

import httpx
from PIL import Image
from pydantic import BaseModel

from .config import EngineSettings
from .gemini_client import GeminiClientError, GeminiService, _detect_mime, _strip_json_fences

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


def _to_data_uri(raw_bytes: bytes) -> str:
    mime = _detect_mime(raw_bytes)
    b64 = base64.b64encode(raw_bytes).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def _seedream_size(aspect_ratio: str, image_size: str) -> str:
    """Map (aspect_ratio, image_size) to explicit Seedream WxH pixel dimensions (>= 1024px)."""
    tier = (image_size or "2K").upper()
    table = {
        "16:9": {"1K": "1920x1080", "2K": "2560x1440", "4K": "3840x2160"},
        "4:3": {"1K": "1600x1200", "2K": "2304x1728", "4K": "3200x2400"},
        "1:1": {"1K": "1440x1440", "2K": "2048x2048", "4K": "3072x3072"},
        "9:16": {"1K": "1080x1920", "2K": "1440x2560", "4K": "2160x3840"},
        "3:4": {"1K": "1200x1600", "2K": "1728x2304", "4K": "2400x3200"},
        "21:9": {"1K": "2100x900", "2K": "2940x1260", "4K": "3780x1620"},
    }
    row = table.get(aspect_ratio, table["16:9"])
    return row.get(tier, row["2K"])


class VolcengineArkService:
    """Volcengine Ark (火山方舟) API adapter matching `GeminiService`."""

    def __init__(self, settings: EngineSettings) -> None:
        self.settings = settings
        self._gemini_ocr_fallback: Optional[GeminiService] = (
            GeminiService(settings) if settings.gemini_api_key else None
        )

    def _headers(self) -> dict[str, str]:
        if not self.settings.ark_api_key:
            raise GeminiClientError(
                "未配置火山方舟 ARK_API_KEY。请在右上角「模型配置」中填写，或设置环境变量 ARK_API_KEY。"
            )
        return {
            "Authorization": f"Bearer {self.settings.ark_api_key}",
            "Content-Type": "application/json",
        }

    def _base_url(self) -> str:
        return (self.settings.ark_base_url or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")

    def _post_json(self, path: str, payload: dict[str, Any], *, retries: int = 3) -> dict[str, Any]:
        url = f"{self._base_url()}/{path.lstrip('/')}"
        timeout_s = max(30.0, self.settings.timeout_ms / 1000.0)
        last_err: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                with httpx.Client(timeout=timeout_s) as client:
                    resp = client.post(url, headers=self._headers(), json=payload)
                if resp.status_code in (400, 401, 402, 403):
                    raise GeminiClientError(f"火山方舟 API 调用失败 ({resp.status_code}): {resp.text[:400]}")
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                return resp.json()
            except GeminiClientError:
                raise
            except Exception as exc:
                last_err = exc
                if attempt >= retries:
                    raise GeminiClientError(f"火山方舟 API 调用失败: {exc}") from exc
                delay = 1.5 * (2 ** (attempt - 1))
                logger.warning("Ark transient error (attempt %d/%d): %s; retrying in %.1fs", attempt, retries, exc, delay)
                time.sleep(delay)
        raise GeminiClientError(f"火山方舟 API 调用失败: {last_err}")

    def _resolve_chat_model(self, requested_model: Optional[str], has_images: bool) -> str:
        # If caller passed a Gemini-specific model name (e.g. from workflow.py), map it to Ark's configured models!
        if requested_model and not requested_model.startswith("gemini-"):
            return requested_model
        if has_images:
            return self.settings.ark_vision_model or "doubao-seed-2-1-pro-260915"
        return self.settings.ark_text_model or "deepseek-v4-1-flash-261017"

    @staticmethod
    def _build_openai_content(
        prompt: str,
        labeled_images: Optional[Sequence[tuple[str, bytes]]] = None,
    ) -> Any:
        if not labeled_images:
            return prompt
        parts: list[dict[str, Any]] = []
        for label, img_bytes in labeled_images:
            if label:
                parts.append({"type": "text", "text": label})
            parts.append({"type": "image_url", "image_url": {"url": _to_data_uri(img_bytes)}})
        parts.append({"type": "text", "text": prompt})
        return parts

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
        target_model = self._resolve_chat_model(model, bool(labeled_images))
        messages: list[dict[str, Any]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": self._build_openai_content(prompt, labeled_images)})
        data = self._post_json(
            "chat/completions",
            {
                "model": target_model,
                "messages": messages,
                "temperature": temperature,
            },
        )
        return (data["choices"][0]["message"]["content"] or "").strip()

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
        # Hybrid best-of-both-worlds routing: Doubao-Seed bounding boxes drift on dense 3D/table slides,
        # whereas Gemini 3.5 Flash-Lite (<$0.01 per deck) produces pixel-tight [ymin,xmin,ymax,xmax] + artistic flags!
        if (
            schema_cls.__name__ == "OCRStructuredResponseSchema"
            and labeled_images
            and self._gemini_ocr_fallback is not None
        ):
            try:
                return self._gemini_ocr_fallback.generate_structured(
                    prompt,
                    schema_cls,
                    labeled_images=labeled_images,
                    model=self.settings.vision_model or "gemini-3.5-flash-lite",
                    temperature=temperature,
                    thinking_level=thinking_level or "medium",
                )
            except Exception as exc:
                logger.warning("Gemini precision OCR fallback failed (%s); falling back to Ark vision", exc)

        target_model = self._resolve_chat_model(model, bool(labeled_images))
        schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
        sys_msg = (
            f"{system_instruction.strip()}\n\n" if system_instruction else ""
        ) + (
            "You MUST respond with a single valid JSON object (no markdown fences, no extra prose) "
            f"strictly conforming to this JSON Schema:\n{schema_json}"
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": self._build_openai_content(prompt, labeled_images)},
        ]
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
        }
        # Doubao-Seed-2.1 defaults to deep reasoning which can exceed 300s on dense 1920px OCR slides;
        # disable thinking for vision/OCR/fast structured calls unless explicitly requested as "high".
        if "doubao-seed" in target_model and thinking_level != "high":
            payload["thinking"] = {"type": "disabled"}
        data = self._post_json("chat/completions", payload)
        raw_text = _strip_json_fences(data["choices"][0]["message"]["content"] or "")
        if not raw_text:
            raise GeminiClientError(f"火山方舟模型 {target_model} 未返回结构化 JSON 内容。")
        try:
            return schema_cls.model_validate_json(raw_text)
        except Exception:
            start_obj, start_arr = raw_text.find("{"), raw_text.find("[")
            if start_obj != -1 and (start_arr == -1 or start_obj < start_arr):
                sliced = raw_text[start_obj : raw_text.rfind("}") + 1]
            elif start_arr != -1:
                sliced = raw_text[start_arr : raw_text.rfind("]") + 1]
            else:
                sliced = raw_text
            return schema_cls.model_validate(json.loads(sliced))

    def _download_or_decode_image(self, data: dict[str, Any]) -> bytes:
        items = data.get("data") or []
        if not items:
            raise GeminiClientError("火山方舟 Seedream 未返回图像内容。")
        first = items[0]
        if first.get("b64_json"):
            return base64.b64decode(first["b64_json"])
        if first.get("url"):
            with httpx.Client(timeout=120.0) as client:
                r = client.get(first["url"])
                r.raise_for_status()
                return r.content
        raise GeminiClientError("火山方舟 Seedream 返回格式不含图片数据。")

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
        target_model = (
            model if (model and not model.startswith("gemini-")) else (self.settings.ark_image_model or "doubao-seedream-5-5-261028")
        )
        # Seedream prompt limit safety + reference image annotation
        ref_uris: list[str] = []
        ref_notes: list[str] = []
        for idx, (label, img_bytes) in enumerate(labeled_images or [], start=1):
            if idx > 4:
                break
            ref_uris.append(_to_data_uri(img_bytes))
            if label:
                ref_notes.append(f"参考图{idx}: {label[:120]}")
        full_prompt = (f"{'；'.join(ref_notes)}\n" if ref_notes else "") + prompt

        payload: dict[str, Any] = {
            "model": target_model,
            "prompt": full_prompt[:3800],
            "size": _seedream_size(aspect_ratio, image_size),
            "response_format": "b64_json",
            "watermark": False,
        }
        if ref_uris:
            payload["image"] = ref_uris if len(ref_uris) > 1 else ref_uris[0]
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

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
        # Seedream 5.5 natively supports `background="transparent"` + `output_format="png"`
        target_model = (
            model
            if (model and not model.startswith("gemini-"))
            else (self.settings.ark_image_model or "doubao-seedream-5-5-261028")
        )
        if "5-0-flash" in target_model or "4-0" in target_model:
            target_model = "doubao-seedream-5-5-261028"
        ref_uris = [_to_data_uri(b) for _, b in (labeled_images or [])[:2]]
        payload: dict[str, Any] = {
            "model": target_model,
            "prompt": prompt[:3800],
            "size": _seedream_size(aspect_ratio, image_size),
            "background": "transparent",
            "output_format": "png",
            "response_format": "b64_json",
            "watermark": False,
        }
        if ref_uris:
            payload["image"] = ref_uris[0]
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

    def edit_image_with_hard_mask(
        self,
        base_image_bytes: bytes,
        mask_image_bytes: bytes,
        prompt: str,
        *,
        extra_images: Optional[Sequence[tuple[str, bytes]]] = None,
        aspect_ratio: str = "16:9",
        image_size: str = "2K",
        thinking_level: str = "medium",
    ) -> bytes:
        imgs = [_to_data_uri(base_image_bytes), _to_data_uri(mask_image_bytes)]
        for _, eb in (extra_images or [])[:2]:
            imgs.append(_to_data_uri(eb))
        payload: dict[str, Any] = {
            "model": self.settings.ark_image_model or "doubao-seedream-5-5-261028",
            "prompt": f"图1为原图，图2为黑白硬蒙版（仅修改白色遮罩区域，黑色区域保持100%像素不变）：{prompt}"[:3800],
            "image": imgs,
            "size": _seedream_size(aspect_ratio, image_size),
            "response_format": "b64_json",
            "watermark": False,
        }
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

    def upscale_image(self, image_bytes: bytes, *, target_size: str = "4K") -> bytes:
        payload = {
            "model": self.settings.ark_image_model or "doubao-seedream-5-5-261028",
            "prompt": "保持原图所有构图、文字与细节100%不变，无损超分放大至4K超高清锐利画质。",
            "image": _to_data_uri(image_bytes),
            "size": _seedream_size("16:9", target_size),
            "response_format": "b64_json",
            "watermark": False,
        }
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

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
        """Use DeepSeek-V4.1-Flash to synthesize clean semantic 1920x1080 SVG + Seedream/preview PNG."""
        svg_prompt = (
            "你是一位资深 SVG 信息图设计师。请根据下方幻灯片要求，直接输出一个干净、结构化的 1920x1080 SVG 代码"
            "（只输出 <svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1920 1080\">...</svg>，不要任何 Markdown 围栏或解释）。\n"
            "要求：\n"
            "1. 全画布底色用 <rect x=\"0\" y=\"0\" width=\"1920\" height=\"1080\" fill=\"...\"/>；\n"
            "2. 所有卡片、表格单元格、徽章使用 <rect rx=\"...\"/> 和 <line/> 规整排布，严禁文字与边框重叠；\n"
            "3. 多行文字使用 <text><tspan x=\"...\" dy=\"...\">...</tspan></text>；居中胶囊徽章使用 text-anchor=\"middle\"；\n"
            "4. 保持充足留白与企业级对齐精度。\n\n"
            f"幻灯片内容与排版要求：\n{prompt}"
        )
        raw_svg = self.generate_text(svg_prompt, labeled_images=labeled_images, temperature=0.25)
        m = re.search(r"<svg[\s\S]*?</svg>", raw_svg, re.IGNORECASE)
        svg_text = m.group(0) if m else None
        preview_png: Optional[bytes] = None
        if svg_text:
            try:
                import pymupdf as fitz

                doc = fitz.open(stream=svg_text.encode("utf-8"), filetype="svg")
                pix = doc[0].get_pixmap(dpi=150)
                preview_png = pix.tobytes("png")
                doc.close()
            except Exception as exc:
                logger.warning("SVG raster preview failed: %s", exc)
        return svg_text, preview_png
