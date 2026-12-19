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
from .security import MAX_REMOTE_IMAGE_BYTES, sanitize_svg, validate_external_url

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
        # Cross-provider OCR routing is opt-in so volcengine users never silently send slides to Google Gemini.
        self._gemini_ocr_fallback: Optional[GeminiService] = (
            GeminiService(settings)
            if (getattr(settings, "allow_cross_provider_ocr", False) and settings.gemini_api_key)
            else None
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
        raw = (self.settings.ark_base_url or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
        try:
            return validate_external_url(raw).rstrip("/")
        except ValueError as exc:
            raise GeminiClientError(f"非法的 ARK_BASE_URL: {exc}") from exc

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
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GeminiClientError(f"火山方舟响应结构异常: {exc}") from exc
        return (content or "").strip()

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
            "max_tokens": 8192,
        }
        # Doubao-Seed-2.1 defaults to deep reasoning which can exceed 300s on dense 1920px OCR slides;
        # disable thinking for vision/OCR/fast structured calls unless explicitly requested as "high".
        if "doubao-seed" in target_model and thinking_level != "high":
            payload["thinking"] = {"type": "disabled"}
        data = self._post_json("chat/completions", payload)
        try:
            raw_content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GeminiClientError(f"火山方舟响应结构异常: {exc}") from exc
        raw_text = _strip_json_fences(raw_content or "")
        if not raw_text:
            raise GeminiClientError(f"火山方舟模型 {target_model} 未返回结构化 JSON 内容。")
        try:
            return schema_cls.model_validate_json(raw_text)
        except Exception:
            # Truncated / malformed JSON salvage (dense OCR slides can exceed output budget)
            try:
                from .reconstruct import _salvage_truncated_json
                salvaged = _salvage_truncated_json(raw_text)
                if salvaged is not None:
                    return schema_cls.model_validate(salvaged)
            except Exception:
                pass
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
                err = GeminiClientError(f"火山方舟模型 {target_model} 返回了无效 JSON。")
                err.raw_text = raw_text  # type: ignore[attr-defined]
                raise err
            try:
                return schema_cls.model_validate(json.loads(sliced))
            except Exception as parse_exc:
                err = GeminiClientError(f"火山方舟模型 {target_model} 返回的结构化 JSON 校验失败: {parse_exc}")
                err.raw_text = raw_text  # type: ignore[attr-defined]
                raise err from parse_exc

    def _download_or_decode_image(self, data: dict[str, Any]) -> bytes:
        items = data.get("data") or []
        if not items:
            raise GeminiClientError("火山方舟 Seedream 未返回图像内容。")
        first = items[0]
        if first.get("b64_json"):
            return base64.b64decode(first["b64_json"])
        if first.get("url"):
            try:
                safe_url = validate_external_url(str(first["url"]), allow_private=False, allowed_schemes=("https",))
                with httpx.Client(timeout=120.0, follow_redirects=False) as client:
                    # Handle up to 3 redirects while validating each target against SSRF rules
                    cur_url = safe_url
                    for _ in range(4):
                        with client.stream("GET", cur_url) as r:
                            if r.is_redirect and r.headers.get("location"):
                                from urllib.parse import urljoin
                                cur_url = validate_external_url(
                                    urljoin(cur_url, r.headers["location"]),
                                    allow_private=False,
                                    allowed_schemes=("https",),
                                )
                                continue
                            r.raise_for_status()
                            chunks: list[bytes] = []
                            total = 0
                            for chunk in r.iter_bytes():
                                total += len(chunk)
                                if total > MAX_REMOTE_IMAGE_BYTES:
                                    raise GeminiClientError("下载远程生成图片超过大小上限。")
                                chunks.append(chunk)
                            return b"".join(chunks)
                    raise GeminiClientError("远程图片重定向次数过多。")
            except GeminiClientError:
                raise
            except Exception as exc:
                raise GeminiClientError(f"下载火山方舟生成图片失败: {exc}") from exc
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
            payload["image"] = ref_uris if len(ref_uris) > 1 else ref_uris[0]
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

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
        target_model = (
            model if (model and not model.startswith("gemini-")) else (self.settings.ark_image_model or "doubao-seedream-5-5-261028")
        )
        imgs = [_to_data_uri(base_image_bytes), _to_data_uri(mask_image_bytes)]
        for _, eb in (extra_images or [])[:2]:
            imgs.append(_to_data_uri(eb))
        payload: dict[str, Any] = {
            "model": target_model,
            "prompt": f"图1为原图，图2为黑白硬蒙版（仅修改白色遮罩区域，黑色区域保持100%像素不变）：{prompt}"[:3800],
            "image": imgs,
            "size": _seedream_size(aspect_ratio, image_size),
            "response_format": "b64_json",
            "watermark": False,
        }
        data = self._post_json("images/generations", payload, retries=2)
        return self._download_or_decode_image(data)

    def upscale_image(
        self,
        image_bytes: bytes,
        *,
        target_size: str = "4K",
        model: Optional[str] = None,
    ) -> bytes:
        # Infer aspect ratio from source image instead of distorting to hardcoded 16:9
        inferred_ratio = "16:9"
        try:
            with Image.open(io.BytesIO(image_bytes)) as im:
                w, h = im.size
            if w > 0 and h > 0:
                r = w / h
                candidates = {"16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "9:16": 9 / 16, "3:4": 3 / 4, "21:9": 21 / 9}
                inferred_ratio = min(candidates, key=lambda k: abs(candidates[k] - r))
        except Exception:
            pass
        target_model = (
            model if (model and not model.startswith("gemini-")) else (self.settings.ark_image_model or "doubao-seedream-5-5-261028")
        )
        payload = {
            "model": target_model,
            "prompt": "保持原图所有构图、文字与细节100%不变，无损超分放大至4K超高清锐利画质。",
            "image": _to_data_uri(image_bytes),
            "size": _seedream_size(inferred_ratio, target_size),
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
        """Synthesize clean semantic SVG matching deck aspect ratio + PNG preview."""
        w_str, h_str = _seedream_size(aspect_ratio, "1K").split("x")
        vw, vh = int(w_str), int(h_str)
        svg_prompt = (
            f"你是一位资深 SVG 信息图设计师。请根据下方幻灯片要求，直接输出一个干净、结构化的 {vw}x{vh} SVG 代码"
            f'（只输出 <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw} {vh}">...</svg>，不要任何 Markdown 围栏或解释）。\n'
            "要求：\n"
            f'1. 全画布底色用 <rect x="0" y="0" width="{vw}" height="{vh}" fill="..."/>；\n'
            "2. 所有卡片、表格单元格、徽章使用 <rect rx=\"...\"/> 和 <line/> 规整排布，严禁文字与边框重叠；\n"
            "3. 多行文字使用 <text><tspan x=\"...\" dy=\"...\">...</tspan></text>；居中胶囊徽章使用 text-anchor=\"middle\"；\n"
            "4. 保持充足留白与企业级对齐精度。\n\n"
            f"幻灯片内容与排版要求：\n{prompt}"
        )
        raw_svg = self.generate_text(svg_prompt, labeled_images=labeled_images, model=model, temperature=0.25)
        m = re.search(r"<svg[\s\S]*?</svg>", raw_svg, re.IGNORECASE)
        svg_text: Optional[str] = None
        if m:
            try:
                svg_text = sanitize_svg(m.group(0))
            except ValueError as exc:
                logger.warning("Rejected unsafe SVG output: %s", exc)
                svg_text = None
        preview_png: Optional[bytes] = None
        if svg_text:
            try:
                import pymupdf as fitz

                with fitz.open(stream=svg_text.encode("utf-8"), filetype="svg") as doc:
                    pix = doc[0].get_pixmap(dpi=150)
                    preview_png = pix.tobytes("png")
            except Exception as exc:
                logger.warning("SVG raster preview failed: %s", exc)
        return svg_text, preview_png
