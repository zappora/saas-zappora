"""Tenant website design + copy schema, shared by SF2 (deploy-time) and the tenant API (owner edits).

Everything here is browser-public. Values are validated against fixed options so AI output or owner input
can vary the site without breaking the prebuilt tenant-web shell.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

DESIGN_OPTIONS: Dict[str, tuple] = {
    "layout": ("split", "centered", "editorial", "banner"),
    "typography": ("modern", "elegant", "bold", "friendly"),
    "shape": ("sharp", "soft", "round"),
    "tone": ("light", "warm", "dark"),
    "density": ("airy", "compact"),
    "cards": ("outline", "elevated", "filled"),
}

HOME_SECTIONS = ("highlights", "services", "packages", "team", "reviews", "gallery", "about", "faq", "location")

_COPY_LIMITS = {"heroTitle": 80, "heroSubtitle": 220, "tagline": 60, "about": 900}

# Stock phrases that make generated copy read as template filler; such fields fall back to curated copy.
_SLOP_PATTERNS = re.compile(
    r"\b(unlock|elevate|seamless(ly)?|world[- ]class|revolutioni[sz]e|one[- ]stop|cutting[- ]edge|"
    r"next[- ]level|transform your|unleash|embark|journey to|look no further|in today's|state[- ]of[- ]the[- ]art|"
    r"best[- ]in[- ]class|game[- ]chang)",
    re.IGNORECASE,
)
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# https only, and no quotes/parens/whitespace so the value is safe inside CSS url("...") and src attributes.
_SAFE_URL = re.compile(r"^https://[^\s\"'()<>\\]+$")


def _safe_url(value: Any) -> str:
    return value if isinstance(value, str) and len(value) <= 1000 and _SAFE_URL.match(value) else ""


def _clean_text(value: Any, limit: int, filter_slop: bool = True) -> str:
    text = re.sub(r"[<>]", "", str(value or "")).strip()
    text = re.sub(r"\s+", " ", text)
    if not text or (filter_slop and _SLOP_PATTERNS.search(text)):
        return ""
    return text[:limit].rstrip()


def normalize_design(raw: Any, fallback: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Overlay valid values from raw onto fallback. Unknown keys and invalid values are dropped."""
    design: Dict[str, Any] = dict(fallback or {})
    if not isinstance(raw, dict):
        return design
    for key, options in DESIGN_OPTIONS.items():
        if raw.get(key) in options:
            design[key] = raw[key]
    order = raw.get("sectionOrder")
    if isinstance(order, list):
        cleaned = [s for i, s in enumerate(order) if s in HOME_SECTIONS and s not in order[:i]]
        if cleaned:
            design["sectionOrder"] = cleaned
    color = raw.get("primary")
    if isinstance(color, str) and _HEX.match(color):
        design["primary"] = color.lower()
    return design


def _clean_faq(raw: Any, filter_slop: bool) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        q, a = _clean_text(entry.get("q"), 140, filter_slop), _clean_text(entry.get("a"), 400, filter_slop)
        if q and a:
            items.append({"q": q, "a": a})
    return items[:6]


def normalize_copy(raw: Any, fallback: Optional[Dict[str, Any]] = None, *, owner: bool = False) -> Dict[str, Any]:
    """Overlay valid copy from raw onto fallback, field by field.

    AI copy (owner=False): stock phrasing is dropped and empty values keep the fallback.
    Owner copy (owner=True): saved as written, and a field sent empty is cleared.
    """
    copy: Dict[str, Any] = dict(fallback or {})
    if not isinstance(raw, dict):
        return copy
    slop = not owner
    for key, limit in _COPY_LIMITS.items():
        text = _clean_text(raw.get(key), limit, slop)
        if text or (owner and key in raw):
            copy[key] = text
    if isinstance(raw.get("highlights"), list):
        highlights = [h for h in (_clean_text(x, 80, slop) for x in raw["highlights"]) if h][:3]
        if highlights or owner:
            copy["highlights"] = highlights
    if isinstance(raw.get("faq"), list):
        faq = _clean_faq(raw["faq"], slop)
        if faq or owner:
            copy["faq"] = faq
    return copy


SITE_ENTITY = "SITE"
_MAX_GALLERY = 12


def _clean_images(raw: Any) -> List[str]:
    return [u for u in (_safe_url(x) for x in (raw if isinstance(raw, list) else [])) if u][:_MAX_GALLERY]


def public_site(site: Optional[Dict[str, Any]], branding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Owner-editable website fields that are safe to serve on the public /config route.

    Images fall back to the white-label BRANDING entity for tenants that set them before SITE existed.
    """
    s, b = site or {}, branding or {}
    return {
        "design": normalize_design(s.get("design")),
        "copy": normalize_copy(s.get("copy"), owner=True),
        "heroImageUrl": _safe_url(s.get("heroImageUrl") if "heroImageUrl" in s else b.get("heroImageUrl")),
        "logoUrl": _safe_url(s.get("logoUrl") if "logoUrl" in s else b.get("logoUrl")),
        "galleryImages": _clean_images(s.get("galleryImages") if "galleryImages" in s else b.get("galleryImages")),
    }


def get_site(tenant_id: str) -> Dict[str, Any]:
    from tenant_runtime.repository import get_entity, list_entities

    site = get_entity(tenant_id, f"{SITE_ENTITY}#site")
    branding = (list_entities(tenant_id, "BRANDING", limit=1) or [None])[0]
    return public_site(site, branding)


def update_site(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Owner/admin website edit (PATCH /site). Only keys present in body change; validated before saving."""
    from tenant_runtime.repository import get_entity, put_entity

    prior = get_entity(tenant_id, f"{SITE_ENTITY}#site") or {}
    data: Dict[str, Any] = {
        "design": normalize_design(body.get("design"), prior.get("design") or {}),
        "copy": normalize_copy(body.get("copy"), prior.get("copy") or {}, owner=True),
    }
    for key in ("heroImageUrl", "logoUrl"):
        if key in body:
            data[key] = _safe_url(body.get(key))
            if body.get(key) and not data[key]:
                raise ValueError(f"{key} must be an https image URL.")
        elif key in prior:
            data[key] = prior[key]
    if "galleryImages" in body:
        data["galleryImages"] = _clean_images(body.get("galleryImages"))
    elif "galleryImages" in prior:
        data["galleryImages"] = prior["galleryImages"]
    put_entity(tenant_id, SITE_ENTITY, data, entity_id="site")
    return get_site(tenant_id)
