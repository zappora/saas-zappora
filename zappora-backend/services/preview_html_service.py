"""SF1 preview HTML — sanitize, template fallback, Layer 2 runtime injection (Well-Architected reliability)."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Tuple

from services.html_completeness import (
    _branding_context,
    close_open_html,
    inject_security_headers,
    sanitize_production_html,
)
from services.preview_proxy_service import inject_preview_runtime
from services.production_vertical_templates import build_vertical_marketing_page, needs_industry_template

logger = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}")
_DASHBOARD_LEAK_RE = re.compile(
    r"(your\s+dashboard|today['\u2019]?s\s+bookings|monthly\s+revenue|data-zp-bind\s*=\s*[\"']dashboard)",
    re.IGNORECASE,
)


_CTA_RE = re.compile(r"<(a|button)\b([^>]*)>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_CTA_ACTIONS = (
    ("signup", re.compile(r"\b(sign\s*up|register|create\s+account)\b", re.IGNORECASE)),
    ("login", re.compile(r"\b(log\s*in|login|sign\s*in|my\s+account)\b", re.IGNORECASE)),
    ("book", re.compile(r"\b(book|appointment|reserve|schedule\s+a)\b", re.IGNORECASE)),
)


def tag_action_ctas(html: str) -> str:
    """Add data-zp-action to obvious auth/booking CTAs the model left unhooked, so the runtime can wire them."""

    def repl(match: re.Match) -> str:
        tag, attrs, inner = match.group(1), match.group(2), match.group(3)
        if "data-zp-action" in attrs.lower():
            return match.group(0)
        text = re.sub(r"<[^>]+>", " ", inner)
        for action, pattern in _CTA_ACTIONS:
            if pattern.search(text):
                return f'<{tag}{attrs} data-zp-action="{action}">{inner}</{tag}>'
        return match.group(0)

    return _CTA_RE.sub(repl, html or "")


def preview_quality_issues(html: str) -> List[str]:
    issues: List[str] = []
    if not html or len(html) < 800:
        issues.append("html_too_short")
    if _PLACEHOLDER_RE.search(html or ""):
        issues.append("mustache_placeholders")
    if _DASHBOARD_LEAK_RE.search(html or ""):
        issues.append("dashboard_on_marketing_page")
    if re.search(r'data-zp-region\s*=\s*["\']dashboard["\']', html or "", re.IGNORECASE):
        issues.append("dashboard_region")
    need_template, reasons = needs_industry_template(html or "")
    if need_template:
        issues.extend(reasons)
    return issues


def finalize_preview_html(
    page_html: str,
    *,
    project: Dict[str, Any],
    preview_url: str,
    runtime_config: Dict[str, Any],
) -> str:
    """
    MNC-grade preview page: strip broken model output, optional vertical template, inject Layer 2.
    """
    branding = _branding_context(project, runtime_config.get("tenant_config") or {})
    biz_cfg = runtime_config.get("businessConfiguration") or {}
    branding["category"] = (
        runtime_config.get("category")
        or biz_cfg.get("businessCategory")
        or project.get("businessCategory")
        or project.get("category")
        or branding.get("vertical")
        or "Business Services"
    )
    html = page_html or ""
    issues = preview_quality_issues(html)
    if issues:
        logger.info("Preview HTML quality fallback for %s: %s", branding.get("appName"), issues)
        html = build_vertical_marketing_page(
            {
                **branding,
                "appName": project.get("appName") or branding.get("appName"),
                "brandColor": project.get("color") or branding.get("brandColor") or "#7c3aed",
            }
        )
    html = sanitize_production_html(html)
    html = close_open_html(html)
    html = tag_action_ctas(html)
    html = inject_security_headers(html)
    html = inject_preview_runtime(html, preview_url=preview_url, config=runtime_config)
    if preview_quality_issues(_strip_runtime_for_check(html)):
        logger.warning("Preview still has quality issues after finalize — forcing vertical template")
        html = build_vertical_marketing_page(
            {
                **branding,
                "appName": project.get("appName") or branding.get("appName"),
                "brandColor": project.get("color") or branding.get("brandColor") or "#7c3aed",
            }
        )
        html = sanitize_production_html(html)
        html = close_open_html(html)
        html = inject_security_headers(html)
        html = inject_preview_runtime(html, preview_url=preview_url, config=runtime_config)
    return html


def _strip_runtime_for_check(html: str) -> str:
    return re.sub(r"<!-- zappora-preview-runtime -->[\s\S]*?</head>", "</head>", html, count=1, flags=re.IGNORECASE)
