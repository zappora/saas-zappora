"""Fetch generated preview HTML and inject Zappora preview runtime scripts."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from botocore.exceptions import ClientError

from services.artifact_service import PREVIEW_BUCKET, canonical_preview_url, resolve_preview_key_from_url, _s3

ALLOWED_HOST_SUFFIXES = (
    ".cloudfront.net",
    ".amazonaws.com",
    ".zappora.app",
    ".zappora.co",
)

INJECTION_MARKER = "<!-- zappora-preview-runtime -->"
ASSET_VERSION = "v=8"
V4_REQUIRED = ("preview-domain-packs.js", "preview-app-shell.js", "preview-shell.css")


def _is_allowed_preview_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host.endswith(suffix) or host == suffix.lstrip(".") for suffix in ALLOWED_HOST_SUFFIXES)


DEFAULT_PREVIEW_ASSETS_URL = "https://d1a9ighcp3dlyg.cloudfront.net/runtime"


def _assets_base() -> str:
    explicit = os.environ.get("ZAPPORA_PREVIEW_ASSETS_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    return DEFAULT_PREVIEW_ASSETS_URL


def _asset_url(filename: str) -> str:
    return f"{_assets_base()}/{filename}"


def fetch_preview_html(url: str, timeout: int = 20) -> str:
    """Load preview HTML from S3 when possible, otherwise HTTP."""
    source_key = resolve_preview_key_from_url(url)
    if source_key:
        try:
            obj = _s3().get_object(Bucket=PREVIEW_BUCKET, Key=source_key)
            content_type = obj.get("ContentType") or ""
            body = obj["Body"].read()
            encoding = "utf-8"
            if "charset=" in content_type:
                encoding = content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
            return body.decode(encoding, errors="replace")
        except ClientError:
            pass

    request = Request(url, headers={"User-Agent": "ZapporaPreviewProxy/1.0"})
    with urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def fetch_clean_preview_html(url: str, timeout: int = 20) -> str:
    """Load preview HTML stripped of runtime injections — safe SF2 production input."""
    from services.html_completeness import close_open_html, sanitize_production_html

    raw = fetch_preview_html(url, timeout=timeout)
    if not raw:
        return raw
    cleaned = _strip_zappora_injection(raw)
    cleaned = sanitize_production_html(cleaned)
    return close_open_html(cleaned)


def _has_v4_injection(page_html: str) -> bool:
    """Already injected with the current asset base. Older injections (other host) are re-injected."""
    return (
        INJECTION_MARKER in page_html
        and all(marker in page_html for marker in V4_REQUIRED)
        and f'{_assets_base()}/preview-site-bridge.js' in page_html
    )


def _strip_zappora_injection(page_html: str) -> str:
    """Remove prior Layer 2 injections (v3 loader, proxy head bundle, inline config)."""
    cleaned = page_html

    if INJECTION_MARKER in cleaned:
        cleaned = re.sub(
            r"<!-- zappora-preview-runtime -->[\s\S]*?"
            r"(?=(?:</head>|<body|<!--|\Z))",
            "",
            cleaned,
            count=1,
            flags=re.IGNORECASE,
        )

    cleaned = re.sub(
        r'<script[^>]*preview-runtime-loader\.js[^>]*>\s*</script>\s*',
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r'<script>\s*window\.__ZAPPORA_PREVIEW_CONFIG__\s*=[\s\S]*?</script>\s*',
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Match by file name, not path: assets moved from zappora.co/preview/ to the CDN /runtime/.
    cleaned = re.sub(
        r'<link[^>]*href="[^"]*/preview-shell\.css[^"]*"[^>]*>\s*',
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r'<script[^>]*src="[^"]*/(?:preview/[^"]*|preview-[a-z\-]+\.js[^"]*)"[^>]*>\s*</script>\s*',
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def inject_preview_runtime(
    page_html: str,
    *,
    preview_url: str,
    config: Dict[str, Any],
) -> str:
    if _has_v4_injection(page_html):
        return page_html

    page_html = _strip_zappora_injection(page_html)

    config_payload = json.dumps({**config, "previewUrl": preview_url}, ensure_ascii=True)
    v = ASSET_VERSION

    injection = (
        f"{INJECTION_MARKER}\n"
        f"<script>window.__ZAPPORA_PREVIEW_CONFIG__ = {config_payload};</script>\n"
        f'<link rel="stylesheet" href="{_asset_url("preview-shell.css")}?{v}" />\n'
        f'<script src="{_asset_url("preview-domain-packs.js")}?{v}"></script>\n'
        f'<script src="{_asset_url("preview-mock-data.js")}?{v}"></script>\n'
        f'<script src="{_asset_url("preview-runtime.js")}?{v}"></script>\n'
        f'<script src="{_asset_url("preview-app-shell.js")}?{v}"></script>\n'
        f'<script src="{_asset_url("preview-site-bridge.js")}?{v}"></script>\n'
    )

    if re.search(r"</head>", page_html, flags=re.IGNORECASE):
        return re.sub(r"</head>", injection + "</head>", page_html, count=1, flags=re.IGNORECASE)

    if re.search(r"<head[^>]*>", page_html, flags=re.IGNORECASE):
        return re.sub(r"(<head[^>]*>)", r"\1" + injection, page_html, count=1, flags=re.IGNORECASE)

    return injection + page_html


def build_proxied_preview(preview_url: str, config: Dict[str, Any]) -> str:
    if not _is_allowed_preview_url(preview_url):
        raise ValueError("Preview URL host is not allowed.")
    canonical_url = canonical_preview_url(preview_url)
    raw_html = fetch_preview_html(canonical_url)
    from services.preview_html_service import finalize_preview_html

    project = {
        "appName": config.get("appName") or (config.get("businessConfiguration") or {}).get("businessName"),
        "color": config.get("color") or "#7c3aed",
        "businessCategory": (config.get("businessConfiguration") or {}).get("businessCategory"),
        "prompt": config.get("prompt") or "",
    }
    if _has_v4_injection(raw_html) and not preview_quality_issues_raw(raw_html):
        return raw_html
    return finalize_preview_html(
        _strip_zappora_injection(raw_html),
        project=project,
        preview_url=canonical_url,
        runtime_config={**config, "previewUrl": canonical_url},
    )


def preview_quality_issues_raw(html: str) -> list:
    from services.preview_html_service import preview_quality_issues

    return preview_quality_issues(_strip_zappora_injection(html or ""))
