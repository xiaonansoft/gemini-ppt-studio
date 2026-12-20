"""Shared security, validation, upload hygiene, XML guard, and SSRF helpers."""

from __future__ import annotations

import io
import ipaddress
import os
import re
import socket
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from PIL import Image

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
STRICT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")

ALLOWED_IMAGE_FORMATS: dict[str, str] = {
    "PNG": "png",
    "JPEG": "jpg",
    "WEBP": "webp",
    "GIF": "gif",
}
ALLOWED_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
ALLOWED_MEDIA_SERVE_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf", ".pptx", ".md", ".zip"}
)
ALLOWED_PROJECT_MEDIA_DIRS: frozenset[str] = frozenset(
    {"slides", "assets", "erased", "exports", "qa", "trial", "pdf_pages", "source", "sources", "refs"}
)

MAX_IMAGE_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_DOC_UPLOAD_BYTES = 60 * 1024 * 1024
MAX_JSON_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_BUNDLE_UPLOAD_BYTES = 120 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
MAX_ZIP_SINGLE_BYTES = 50 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 250 * 1024 * 1024
MAX_REMOTE_IMAGE_BYTES = 40 * 1024 * 1024

_DANGEROUS_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_SVG_SCRIPT_BLOCK_RE = re.compile(r"<\s*(?:script|foreignObject)\b[\s\S]*?<\s*/\s*(?:script|foreignObject)\s*>", re.IGNORECASE)
_SVG_SELF_CLOSE_DANGER_RE = re.compile(r"<\s*(?:script|foreignObject|iframe|embed|object)\b[^>]*?/?>", re.IGNORECASE)
_SVG_EVENT_ATTR_RE = re.compile(r"\s+on[a-zA-Z0-9_-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_SVG_DANGEROUS_HREF_RE = re.compile(
    r"\s+(?:xlink:)?href\s*=\s*(?:\"\s*(?:javascript|vbscript|data\s*:\s*text/html)[^\"]*\"|'\s*(?:javascript|vbscript|data\s*:\s*text/html)[^']*')",
    re.IGNORECASE,
)


def validate_safe_id(value: str, label: str = "ID") -> str:
    """Reject empty strings, `.`, `..`, path separators, and unusual characters."""
    s = (value or "").strip()
    if not s or s in (".", "..") or not STRICT_ID_RE.match(s):
        raise ValueError(f"非法的 {label}: {value!r}")
    return s


def validate_safe_folder(folder: str) -> str:
    """Validate a single subdirectory segment name inside a project directory."""
    return validate_safe_id(folder, label="folder")


def is_within_dir(candidate: Path, base_dir: Path) -> bool:
    """True strictly when `candidate` resolves inside `base_dir`."""
    try:
        return candidate.resolve().is_relative_to(base_dir.resolve())
    except (OSError, ValueError):
        return False


def validate_raster_image_bytes(raw: bytes, *, max_bytes: int = MAX_IMAGE_UPLOAD_BYTES) -> str:
    """Verify bytes decode as a safe raster image (never SVG/HTML) and return safe ext without dot."""
    if not raw:
        raise ValueError("上传的图片内容为空。")
    if len(raw) > max_bytes:
        raise ValueError(f"图片文件过大（上限 {max_bytes // (1024 * 1024)} MB）。")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            fmt = (im.format or "").upper()
            im.verify()
    except Exception as exc:
        raise ValueError("无法识别为有效的 PNG/JPG/WebP/GIF 图片文件。") from exc
    ext = ALLOWED_IMAGE_FORMATS.get(fmt)
    if not ext:
        raise ValueError(f"不支持的图片格式: {fmt or 'unknown'}（仅允许 PNG/JPG/WebP/GIF）。")
    return ext


def reject_xml_dtd_and_entities(raw_xml: str | bytes) -> str:
    """Reject DTD and ENTITY declarations before passing XML/SVG text to ElementTree."""
    text = raw_xml.decode("utf-8", errors="replace") if isinstance(raw_xml, (bytes, bytearray)) else str(raw_xml)
    if _DANGEROUS_XML_RE.search(text):
        raise ValueError("XML/SVG 包含不安全的 DOCTYPE 或 ENTITY 声明，已拒绝解析。")
    return text


def parse_safe_xml(raw_xml: str | bytes) -> ET.Element:
    """Parse XML/SVG with stdlib ElementTree after blocking DTD/ENTITY declarations."""
    text = reject_xml_dtd_and_entities(raw_xml)
    return ET.fromstring(text)


def sanitize_svg(svg_text: str) -> str:
    """Strip active script/HTML/event handlers and reject DTD/ENTITY from SVG text."""
    cleaned = reject_xml_dtd_and_entities(svg_text)
    cleaned = _SVG_SCRIPT_BLOCK_RE.sub("", cleaned)
    cleaned = _SVG_SELF_CLOSE_DANGER_RE.sub("", cleaned)
    cleaned = _SVG_EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _SVG_DANGEROUS_HREF_RE.sub("", cleaned)
    return cleaned


def _allow_private_urls_env() -> bool:
    return os.getenv("ALLOW_PRIVATE_API_URLS", "").strip().lower() in ("1", "true", "yes")


_TUN_FAKE_IPV4_NET = ipaddress.ip_network("198.18.0.0/15")
_TUN_FAKE_IPV6_NET = ipaddress.ip_network("fdfe:dcba:9876::/48")
_LOCAL_DOMAIN_SUFFIXES = (".local", ".internal", ".lan", ".localhost", ".home.arpa")


def _is_tun_fake_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for Clash / Mihomo / Surge / Sing-box TUN Fake-IP virtual DNS addresses."""
    if isinstance(ip_obj, ipaddress.IPv4Address):
        return ip_obj in _TUN_FAKE_IPV4_NET
    return ip_obj in _TUN_FAKE_IPV6_NET


def _is_forbidden_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_tun_fake_ip: bool = False,
) -> bool:
    if allow_tun_fake_ip and _is_tun_fake_ip(ip_obj):
        return False
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_external_url(
    url: str,
    *,
    allow_private: Optional[bool] = None,
    allowed_schemes: tuple[str, ...] = ("https",),
) -> str:
    """Validate an outbound HTTP(S) URL to prevent SSRF / secret exfiltration."""
    s = (url or "").strip()
    if not s:
        return ""
    parsed = urlparse(s)
    scheme = (parsed.scheme or "").lower()
    use_allow_private = _allow_private_urls_env() if allow_private is None else allow_private
    eff_schemes = ("https", "http") if use_allow_private else allowed_schemes
    if scheme not in eff_schemes:
        raise ValueError(f"不安全的 URL 协议: {scheme or 'empty'}（仅允许 {', '.join(eff_schemes)}）。")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL 缺少有效主机名。")
    if not use_allow_private:
        if host in ("localhost", "ip6-localhost") or host.endswith(_LOCAL_DOMAIN_SUFFIXES):
            raise ValueError(f"禁止访问内网或本地地址: {host}")
        # Check literal IP first (never allow literal Fake-IP or private IP in URL)
        try:
            ip_lit = ipaddress.ip_address(host)
        except ValueError:
            ip_lit = None
        if ip_lit is not None:
            if _is_forbidden_ip(ip_lit, allow_tun_fake_ip=False):
                raise ValueError(f"禁止访问内网/保留 IP 地址: {host}")
        else:
            is_public_fqdn = "." in host
            try:
                infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            except socket.gaierror:
                # Fail closed only for suspicious IPs; DNS resolution failure will fail cleanly on request,
                # or reject to avoid blind bypasses on unresolvable hostnames.
                return s
            for info in infos:
                addr = info[4][0]
                try:
                    ip_res = ipaddress.ip_address(addr)
                except ValueError:
                    continue
                if _is_forbidden_ip(ip_res, allow_tun_fake_ip=is_public_fqdn):
                    raise ValueError(f"主机名 {host} 解析到受限内网 IP ({addr})，已拒绝请求。")
    return s
