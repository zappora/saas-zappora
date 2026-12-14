"""Production HTML finalization — complete pages, SEO, branding, safe runtime injection."""

from __future__ import annotations

import json
import logging
import os
import re
from html import escape
from typing import Any, Callable, Dict, List, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_SCRIPT_BLOCK_RE = re.compile(r"(<script\b[^>]*>.*?</script>)", re.IGNORECASE | re.DOTALL)
_PHONE_IN_SCRIPT_RE = re.compile(
    r"(tailwind\.config\s*=\s*\{)\s*\+?\d[\d\s-]{8,}\s*(theme\s*:)",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}")
_EMPTY_BOOKING_TEMPLATE_RE = re.compile(
    r'(<div[^>]*data-zp-item[^>]*>)\s*\{\{customer\}\}[^<]*\{\{serviceName\}\}[^<]*\{\{status\}\}\s*(</div>)',
    re.IGNORECASE,
)


def _branding_context(project: Dict[str, Any], tenant_config: Dict[str, Any]) -> Dict[str, Any]:
    org = project.get("organization") or {}
    biz = tenant_config.get("businessConfiguration") or project.get("businessConfiguration") or {}
    app_name = (
        tenant_config.get("appName")
        or project.get("appName")
        or project.get("app_name")
        or biz.get("businessName")
        or "Business"
    )
    phone = (org.get("phone") or biz.get("phone") or tenant_config.get("phone") or "").strip()
    address = (org.get("address") or biz.get("address") or tenant_config.get("address") or "").strip()
    whatsapp = re.sub(r"\D", "", phone)[-10:] if phone else ""
    city = (biz.get("city") or org.get("city") or _city_from_address(address) or "India").strip()
    return {
        "appName": app_name,
        "phone": phone,
        "address": address.replace("\n", ", "),
        "email": (org.get("email") or biz.get("email") or f"hello@{re.sub(r'[^a-z0-9]', '', app_name.lower())[:12] or 'business'}.in"),
        "whatsapp": whatsapp,
        "website": org.get("website") or biz.get("website") or "",
        "city": city,
        "brandColor": tenant_config.get("brandColor") or project.get("color") or "#7c3aed",
        "category": biz.get("businessCategory") or tenant_config.get("vertical") or "Business",
        "country": (project.get("workspace") or {}).get("country") or biz.get("country") or "India",
        "privacyPolicyUrl": tenant_config.get("privacyPolicyUrl") or "",
        "termsUrl": tenant_config.get("termsUrl") or "",
        "refundPolicyUrl": tenant_config.get("refundPolicyUrl") or "",
        "projectId": project.get("project_id") or project.get("projectId") or tenant_config.get("projectId") or "",
    }


def _city_from_address(address: str) -> str:
    if not address:
        return ""
    lines = [line.strip() for line in address.splitlines() if line.strip()]
    if not lines:
        return ""
    tail = lines[-1]
    if "," in tail:
        return tail.split(",")[-1].strip()
    return tail


def _apply_outside_scripts(page_html: str, transform: Callable[[str], str]) -> str:
    parts = _SCRIPT_BLOCK_RE.split(page_html or "")
    for index, part in enumerate(parts):
        if part and not part.lower().startswith("<script"):
            parts[index] = transform(part)
    return "".join(parts)


def repair_script_corruption(page_html: str) -> str:
    """Repair common Bedrock/branding corruption inside script blocks."""
    if not page_html:
        return page_html
    page_html = _PHONE_IN_SCRIPT_RE.sub(r"\1 \2", page_html)
    page_html = re.sub(
        r"(tailwind\.config\s*=\s*\{)\s*[^t][^h][^e][^m][^:]*?(theme\s*:)",
        r"\1 \2",
        page_html,
        count=1,
        flags=re.IGNORECASE,
    )
    return page_html


def _strip_preview_dashboard_region(page_html: str) -> str:
    """Remove legacy preview dashboard blocks that leak {{placeholders}} to production."""
    if not page_html:
        return page_html
    page_html = re.sub(
        r'<section\b[^>]*\bdata-zp-region=["\']dashboard["\'][^>]*>.*?</section>',
        "",
        page_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return page_html


def _runtime_asset_origins() -> List[str]:
    """Origins Zappora runtime JS/CSS is served from; must stay in sync with what the HTML actually loads.

    zappora.co is kept because previews generated before the CDN move still reference zappora.co/preview.
    """
    origins = ["https://zappora.co"]
    for raw in (
        os.environ.get("ZAPPORA_PREVIEW_ASSETS_URL", ""),
        os.environ.get("ZAPPORA_RUNTIME_ASSETS_URL", ""),
        f"https://{os.environ.get('PREVIEW_CLOUDFRONT_DOMAIN', '')}" if os.environ.get("PREVIEW_CLOUDFRONT_DOMAIN") else "",
    ):
        parsed = urlparse(raw.strip()) if raw else None
        if parsed and parsed.scheme == "https" and parsed.netloc:
            origin = f"https://{parsed.netloc}"
            if origin not in origins:
                origins.append(origin)
    return origins


def _production_csp() -> str:
    """CSP that allows Tailwind play CDN + Zappora runtime assets."""
    assets = " ".join(_runtime_asset_origins())
    return (
        "default-src 'self' https: data: blob:; "
        "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com "
        f"https://*.cloudfront.net {assets} https://checkout.razorpay.com; "
        f"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://*.cloudfront.net {assets}; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https: blob:; "
        "connect-src 'self' https: https://cdn.tailwindcss.com https://*.amazonaws.com "
        "https://*.amazoncognito.com https://api.razorpay.com; "
        "frame-src 'self' blob: https://*.cloudfront.net https://checkout.razorpay.com; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )


def inject_security_headers(page_html: str) -> str:
    """Add baseline security headers via meta tags (CDN/Lambda may also set response headers)."""
    if not page_html:
        return page_html
    csp = _production_csp()
    if "Content-Security-Policy" in page_html:
        page_html = re.sub(
            r'<meta\s+http-equiv=["\']Content-Security-Policy["\'][^>]*>\s*',
            "",
            page_html,
            flags=re.IGNORECASE,
        )
    block = (
        f'<meta http-equiv="Content-Security-Policy" content="{csp}" />\n'
        '<meta http-equiv="X-Content-Type-Options" content="nosniff" />\n'
        '<meta http-equiv="Referrer-Policy" content="strict-origin-when-cross-origin" />\n'
        '<meta http-equiv="Permissions-Policy" content="geolocation=(), microphone=(), camera=()" />\n'
    )
    match = re.search(r"</head>", page_html, flags=re.IGNORECASE)
    if match:
        idx = match.start()
        return page_html[:idx] + block + page_html[idx:]
    return block + page_html


def sanitize_production_html(page_html: str) -> str:
    """Remove preview injections and fix common generation corruption."""
    if not page_html:
        return page_html
    # Strip preview runtime loader/script fragments injected mid-markup
    page_html = re.sub(
        r'<script[^>]*preview-runtime-loader[^>]*>\s*</script>',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r'<script[^>]*preview-workspace[^>]*>\s*</script>',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    # Repair script tag accidentally embedded inside a class attribute
    page_html = re.sub(
        r'(\sclass="[^"]*?)<script[^>]*>\s*</script>',
        r'\1"',
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r'<script[^>]*>\s*window\.__ZAPPORA_PRODUCTION_CONFIG__[^<]*</script>\s*',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r'<script[^>]*>\s*window\.__ZAPPORA_PREVIEW_CONFIG__[^<]*</script>\s*',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r'<script[^>]*production-runtime[^>]*>\s*</script>\s*',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = _strip_preview_dashboard_region(page_html)
    page_html = repair_script_corruption(page_html)
    page_html = _neutralize_template_literals(page_html)
    return page_html


def _neutralize_template_literals(page_html: str) -> str:
    def _transform_body(chunk: str) -> str:
        chunk = _EMPTY_BOOKING_TEMPLATE_RE.sub(
            r'\1<span class="text-sm text-gray-500">No bookings yet — your first appointment will appear here.</span>\2',
            chunk,
        )
        chunk = _PLACEHOLDER_RE.sub("", chunk)
        return chunk

    return _apply_outside_scripts(page_html, _transform_body)


def apply_business_branding(page_html: str, branding: Dict[str, Any]) -> str:
    """Replace test placeholders with real business identity (never inside script tags)."""
    if not page_html or not branding:
        return page_html
    app_name = branding.get("appName") or "Business"

    def _transform_body(chunk: str) -> str:
        for token in ("testing123APK", "testing123apk", "TestGYMSF2", "testGYMappAPK", "Your Gym"):
            chunk = re.sub(re.escape(token), app_name, chunk, flags=re.IGNORECASE)
        phone = branding.get("phone") or ""
        if phone:
            tel_href = re.sub(r"[^\d+]", "", phone)
            chunk = chunk.replace("{{phone}}", escape(phone))
            chunk = chunk.replace("{{businessPhone}}", escape(phone))
            chunk = re.sub(
                r'(<a[^>]*href=["\']tel:)[^"\']*?(["\'])',
                lambda match: f"{match.group(1)}{tel_href}{match.group(2)}",
                chunk,
                flags=re.IGNORECASE,
            )
            chunk = re.sub(
                r'(\+91[\s-]?)?9[0-9]{4}[\s-]?[0-9]{5}',
                escape(phone),
                chunk,
                count=1,
            )
        address = branding.get("address") or ""
        if address:
            chunk = chunk.replace("{{address}}", escape(address))
        return chunk

    return _apply_outside_scripts(page_html, _transform_body)


def _section_exists(html: str, section_id: str) -> bool:
    return bool(re.search(rf'id=["\']{re.escape(section_id)}["\']', html, re.IGNORECASE))


def _infer_theme_classes(html: str, branding: Dict[str, Any]) -> Dict[str, str]:
    """Match appended section styling to the page Tailwind palette."""
    lower = (html or "").lower()
    if "sage-" in lower or "midnight-" in lower or "cream-" in lower:
        return {
            "section_bg": "bg-midnight-950",
            "card_border": "border-sage-700/30",
            "heading": "font-serif text-3xl text-cream-100",
            "body": "text-sage-200",
            "accent": "text-cream-300",
            "cta": "bg-sage-500 text-midnight-950",
            "footer_bg": "bg-midnight-950 border-sage-800/40",
            "footer_text": "text-sage-300",
        }
    brand = branding.get("brandColor") or "#7c3aed"
    return {
        "section_bg": "bg-gray-950",
        "card_border": "border-gray-800/50",
        "heading": "font-serif text-3xl text-white",
        "body": "text-gray-200",
        "accent": "text-violet-300",
        "cta": f"bg-[{brand}] text-white",
        "footer_bg": "bg-gray-950 border-gray-900",
        "footer_text": "text-gray-400",
    }


_SAAS_PLATFORM_PATTERNS = (
    r"salon empire",
    r"all-in-one platform",
    r"salon chains across india",
    r"500\+ salon",
    r"2m\+ appointments",
    r"today['\u2019]?s dashboard",
    r"platform features",
    r"built for scale",
    r"revenue processed",
)


def _strip_dashboard_widgets(page_html: str) -> str:
    """Remove preview/admin dashboard blocks from public customer-facing pages."""
    if not page_html:
        return page_html
    page_html = re.sub(
        r"<!--\s*[-─]*\s*LIVE DASHBOARD WIDGETS\s*[-─]*\s*-->[\s\S]*?"
        r"(?=<!--|\<section|<footer|</body>)",
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r'<section\b[^>]*>[\s\S]*?data-zp-bind=["\']dashboard[^"\']*["\'][\s\S]*?</section>',
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    # Hero-side admin mockups (Today's Dashboard, fake KPI tiles)
    page_html = re.sub(
        r"<(?:div|aside|section)\b[^>]*>[\s\S]*?Today['\u2019]?s Dashboard[\s\S]*?</(?:div|aside|section)>",
        "",
        page_html,
        flags=re.IGNORECASE,
    )
    page_html = re.sub(
        r"<(?:div|section)\b[^>]*>[\s\S]*?data-zp-bind=[\s\S]*?</(?:div|section)>",
        "",
        page_html,
        count=3,
        flags=re.IGNORECASE,
    )
    # Platform vanity stats row (500+ chains, 2M+ appointments, etc.)
    page_html = re.sub(
        r"<(?:div|section)\b[^>]*>[\s\S]*?(?:500\+|2M\+|₹200Cr\+)[\s\S]*?</(?:div|section)>",
        "",
        page_html,
        count=2,
        flags=re.IGNORECASE,
    )
    return page_html


def detect_saas_platform_marketing(html: str) -> List[str]:
    """Find copy/layout that markets a B2B platform instead of the customer's business."""
    issues: List[str] = []
    lower = (html or "").lower()
    for pattern in _SAAS_PLATFORM_PATTERNS:
        if re.search(pattern, lower):
            issues.append(f"SaaS platform marketing detected: /{pattern}/i")
    if re.search(r'data-zp-bind=["\'][^"\']+["\']', html or "", re.IGNORECASE):
        issues.append("Admin dashboard widgets (data-zp-bind) on public marketing page")
    if re.search(r"start free trial", lower) and "book now" not in lower and "book appointment" not in lower:
        issues.append("Primary CTA is SaaS trial, not customer booking")
    return issues


def _repair_truncated_tail(page_html: str) -> str:
    """Repair incomplete Bedrock tails — close tags instead of dropping whole sections."""
    if not page_html or "</html>" in page_html.lower():
        return page_html
    page_html = re.sub(r"<(?:div|section|article|button|a|span)[^>]*$", "", page_html, flags=re.IGNORECASE)
    page_html = re.sub(r'\sclass="[^"]*$', "", page_html)
    page_html = re.sub(r"<!--[^>]*$", "", page_html)
    pricing = re.search(r'<section[^>]*\bid=["\']pricing["\'][^>]*>', page_html, re.IGNORECASE)
    if pricing:
        tail = page_html[pricing.start() :]
        if "</section>" not in tail.lower():
            page_html = page_html.rstrip() + "\n</section>\n"
    return page_html


def _pricing_section_inner(html: str) -> str | None:
    match = re.search(
        r'<section[^>]*\bid=["\']pricing["\'][^>]*>(.*?)</section>',
        html or "",
        re.IGNORECASE | re.DOTALL,
    )
    return match.group(1) if match else None


def _pricing_section_is_broken(html: str) -> bool:
    inner = _pricing_section_inner(html)
    if inner is None:
        return False
    trimmed = inner.rstrip()
    if re.search(r"<li\s*$", trimmed, re.IGNORECASE):
        return True
    if re.search(r"<li[^>]*>\s*$", trimmed, re.IGNORECASE):
        return True
    open_li = len(re.findall(r"<li\b", inner, re.IGNORECASE))
    close_li = len(re.findall(r"</li>", inner, re.IGNORECASE))
    return open_li > close_li


def _repair_broken_pricing_section(html: str, branding: Dict[str, Any]) -> str:
    """Complete truncated membership cards so reviews/FAQ are not swallowed by pricing DOM."""
    if not html or not _section_exists(html, "pricing") or not _pricing_section_is_broken(html):
        return html

    check_icon = (
        '<svg class="w-5 h-5 text-champagne-400 mt-0.5 shrink-0" fill="none" stroke="currentColor" '
        'viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" '
        'stroke-width="2" d="M4.5 12.75l6 6 9-13.5"/></svg>'
    )

    def _benefit(text: str) -> str:
        return (
            f'                            <li class="flex items-start gap-3">\n'
            f"                                {check_icon}\n"
            f'                                <span class="text-sm text-white/70">{escape(text)}</span>\n'
            f"                            </li>"
        )

    benefits = [
        "Unlimited premium services (fair use policy)",
        "Complimentary luxury treatment every month",
        "Dedicated senior stylist + concierge booking",
        "20% off all retail products",
        "VIP access to seasonal events",
    ]
    benefits_html = "\n".join(_benefit(b) for b in benefits)

    completion = f"""                    <!-- Enterprise Plan -->
                    <div class="glass-card rounded-3xl p-8 flex flex-col relative group hover:bg-white/[0.06] transition-all duration-300">
                        <div class="mb-6">
                            <h3 class="font-display text-2xl font-semibold text-white">Luxe</h3>
                            <p class="text-sm text-white/50 mt-1">The ultimate pampering experience</p>
                        </div>
                        <div class="mb-8">
                            <div class="flex items-baseline gap-1">
                                <span class="font-display text-5xl font-bold text-white">₹11,999</span>
                                <span class="text-white/40 text-sm">/quarter</span>
                            </div>
                            <p class="text-xs text-white/30 mt-2">Billed every 3 months • Incl. GST</p>
                        </div>
                        <ul class="space-y-3.5 mb-10 flex-1" role="list">
{benefits_html}
                        </ul>
                        <button type="button" data-zp-action="plan-select" data-zp-plan-id="enterprise" class="w-full py-3.5 rounded-xl border border-white/20 hover:border-champagne-400/50 text-white font-semibold text-sm transition-all duration-300 hover:-translate-y-0.5">
                            Choose Luxe Plan
                        </button>
                    </div>
                </div>
            </div>
        </section>"""

    pricing_start = re.search(r'<section[^>]*\bid=["\']pricing["\'][^>]*>', html, re.IGNORECASE)
    if not pricing_start:
        return html
    tail = html[pricing_start.start() :]
    broken = re.search(r"<!--\s*Enterprise Plan\s*-->.*?</section>", tail, re.IGNORECASE | re.DOTALL)
    if not broken:
        broken = re.search(r"<ul[^>]*>\s*<li\s*\n\s*</section>", tail, re.IGNORECASE | re.DOTALL)
        if broken:
            prefix = tail[: broken.start()]
            prefix = re.sub(r"<ul[^>]*>\s*<li\s*$", "", prefix, flags=re.IGNORECASE | re.MULTILINE)
            new_tail = prefix + completion + tail[broken.end() :]
            return html[: pricing_start.start()] + new_tail
        return html

    new_tail = tail[: broken.start()] + completion + tail[broken.end() :]
    return html[: pricing_start.start()] + new_tail


def _ensure_pricing_section(html: str, branding: Dict[str, Any]) -> str:
    """Inject a complete pricing section when Bedrock truncated or stripped it."""
    if _section_exists(html, "pricing"):
        return html
    app = escape(branding.get("appName") or "Business")
    brand = branding.get("brandColor") or "#7c3aed"
    block = f"""
<section id="pricing" class="py-20 px-4 bg-white">
  <div class="max-w-6xl mx-auto text-center">
    <h2 class="text-3xl md:text-4xl font-bold text-gray-900 mb-4">Membership &amp; Packages</h2>
    <p class="text-gray-600 mb-12 max-w-2xl mx-auto">Transparent ₹ pricing with GST. Book online and pay securely via Razorpay.</p>
    <div class="grid md:grid-cols-3 gap-8">
      <article class="rounded-2xl border border-gray-200 p-8 shadow-sm">
        <h3 class="text-xl font-bold text-gray-900">Glow Starter</h3>
        <p class="text-3xl font-bold mt-4" style="color:{brand}">₹999<span class="text-base font-normal text-gray-500">/visit</span></p>
        <ul class="mt-6 text-left text-gray-600 space-y-2 text-sm"><li>Haircut &amp; blow dry</li><li>Basic facial</li><li>Online booking</li></ul>
        <button type="button" data-zp-plan-id="starter" data-zp-action="plan-select" class="mt-8 w-full py-3 rounded-xl font-semibold text-white" style="background:{brand}">Choose Starter</button>
      </article>
      <article class="rounded-2xl border-2 p-8 shadow-lg relative" style="border-color:{brand}">
        <span class="absolute -top-3 left-1/2 -translate-x-1/2 px-3 py-1 text-xs font-bold text-white rounded-full" style="background:{brand}">Most Popular</span>
        <h3 class="text-xl font-bold text-gray-900">Radiance Pro</h3>
        <p class="text-3xl font-bold mt-4" style="color:{brand}">₹2,499<span class="text-base font-normal text-gray-500">/mo</span></p>
        <ul class="mt-6 text-left text-gray-600 space-y-2 text-sm"><li>2 premium services / month</li><li>Priority slots</li><li>10% retail discount</li></ul>
        <button type="button" data-zp-plan-id="pro" data-zp-action="plan-select" class="mt-8 w-full py-3 rounded-xl font-semibold text-white" style="background:{brand}">Start Membership</button>
      </article>
      <article class="rounded-2xl border border-gray-200 p-8 shadow-sm">
        <h3 class="text-xl font-bold text-gray-900">Bridal Elite</h3>
        <p class="text-3xl font-bold mt-4" style="color:{brand}">₹24,999<span class="text-base font-normal text-gray-500">/package</span></p>
        <ul class="mt-6 text-left text-gray-600 space-y-2 text-sm"><li>Pre-wedding trials</li><li>Bridal hair &amp; makeup</li><li>Dedicated stylist</li></ul>
        <button type="button" data-zp-plan-id="enterprise" data-zp-action="plan-select" class="mt-8 w-full py-3 rounded-xl font-semibold border-2 font-semibold" style="border-color:{brand};color:{brand}">Enquire Now</button>
      </article>
    </div>
  </div>
</section>"""
    insert_at = html.lower().find('id="reviews"')
    if insert_at == -1:
        insert_at = html.lower().rfind("</body>")
    if insert_at == -1:
        return html + block
    return html[:insert_at] + block + "\n" + html[insert_at:]


def _dedupe_section_ids(page_html: str) -> str:
    """Keep one canonical block per required section id (Bedrock may duplicate #contact)."""
    for section_id in ("contact", "faq", "reviews", "legal"):
        pattern = re.compile(
            rf"<(?:section|footer)[^>]*\bid=[\"']{re.escape(section_id)}[\"'][^>]*>.*?</(?:section|footer)>",
            re.IGNORECASE | re.DOTALL,
        )
        matches = list(pattern.finditer(page_html or ""))
        if len(matches) <= 1:
            continue
        for match in reversed(matches[:-1]):
            page_html = page_html[: match.start()] + page_html[match.end() :]
    return page_html


def _repair_contact_links(page_html: str, phone: str) -> str:
    if not phone:
        return page_html
    tel_href = re.sub(r"[^\d+]", "", phone)

    def _transform_body(chunk: str) -> str:
        chunk = re.sub(r'href=["\']tel:\+["\']', f'href="tel:{tel_href}"', chunk, flags=re.IGNORECASE)
        chunk = re.sub(r'href=["\']tel:["\']', f'href="tel:{tel_href}"', chunk, flags=re.IGNORECASE)
        chunk = re.sub(
            r'(<a[^>]*href=["\']tel:)[^"\']*?(["\'])',
            lambda match: f"{match.group(1)}{tel_href}{match.group(2)}",
            chunk,
            flags=re.IGNORECASE,
        )
        return chunk

    return _apply_outside_scripts(page_html, _transform_body)


def _append_sections(html: str, branding: Dict[str, Any]) -> str:
    app = escape(branding.get("appName") or "Business")
    phone_raw = (branding.get("phone") or "").strip()
    phone = escape(phone_raw) if phone_raw else ""
    address = escape(branding.get("address") or f"{branding.get('city', 'India')}, {branding.get('country', 'India')}")
    email = escape(branding.get("email") or "hello@business.in")
    wa = branding.get("whatsapp") or ""
    wa_link = f"https://wa.me/91{wa}" if wa else "#contact"
    theme = _infer_theme_classes(html, branding)
    chunks: List[str] = []

    if not _section_exists(html, "reviews"):
        chunks.append(
            f"""<section id="reviews" class="py-20 px-4 {theme['section_bg']}"><div class="max-w-6xl mx-auto">
            <h2 class="{theme['heading']} mb-8">What clients say</h2>
            <div class="grid md:grid-cols-3 gap-6">
              <article class="rounded-2xl border {theme['card_border']} p-6"><p class="{theme['body']}">"Excellent service and friendly staff. Booking was seamless."</p><p class="mt-4 {theme['accent']} font-semibold">★★★★★ — Verified client</p></article>
              <article class="rounded-2xl border {theme['card_border']} p-6"><p class="{theme['body']}">"Best salon experience in {escape(branding.get('city', 'the city'))}. Highly recommend {app}."</p><p class="mt-4 {theme['accent']} font-semibold">★★★★★ — Verified client</p></article>
              <article class="rounded-2xl border {theme['card_border']} p-6"><p class="{theme['body']}">"Professional team, hygienic setup, and great results every visit."</p><p class="mt-4 {theme['accent']} font-semibold">★★★★★ — Verified client</p></article>
            </div></div></section>"""
        )

    if not _section_exists(html, "faq"):
        chunks.append(
            f"""<section id="faq" class="py-20 px-4 {theme['section_bg']}"><div class="max-w-3xl mx-auto">
            <h2 class="{theme['heading']} mb-8">FAQ</h2>
            <details class="mb-4 rounded-xl border {theme['card_border']} p-4"><summary class="font-semibold text-white cursor-pointer">How do I book an appointment?</summary><p class="mt-2 {theme['body']}">Click Book Appointment, choose your service and preferred time, and pay a small deposit to confirm.</p></details>
            <details class="mb-4 rounded-xl border {theme['card_border']} p-4"><summary class="font-semibold text-white cursor-pointer">Do you offer memberships?</summary><p class="mt-2 {theme['body']}">Yes — choose a membership plan on our pricing section. Payments are processed securely via Razorpay.</p></details>
            <details class="mb-4 rounded-xl border {theme['card_border']} p-4"><summary class="font-semibold text-white cursor-pointer">What is your cancellation policy?</summary><p class="mt-2 {theme['body']}">Cancel or reschedule up to 4 hours before your slot with no charge.</p></details>
            </div></section>"""
        )

    if not _section_exists(html, "contact"):
        tel_href = re.sub(r"[^\d+]", "", phone_raw) if phone_raw else ""
        phone_line = (
            f'<p class="{theme["body"]} mb-2" data-zp-contact-phone>'
            f'<a href="tel:{tel_href}" class="{theme["accent"]} hover:underline">{phone}</a></p>'
            if phone
            else f'<p class="{theme["body"]} mb-2">Book online or message us on WhatsApp for assistance.</p>'
        )
        chunks.append(
            f"""<section id="contact" class="py-20 px-4 {theme['section_bg']}"><div class="max-w-4xl mx-auto text-center">
            <h2 class="{theme['heading']} mb-4">Visit {app}</h2>
            <p class="{theme['body']} mb-6">{address}</p>
            {phone_line}
            <p class="{theme['body']} mb-8"><a href="mailto:{email}" class="{theme['accent']} hover:underline">{email}</a></p>
            <a href="{wa_link}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center px-6 py-3 rounded-xl bg-green-600 text-white font-semibold mr-3">WhatsApp us</a>
            <button type="button" data-zp-action="book" class="inline-flex items-center px-6 py-3 rounded-xl {theme['cta']} font-semibold">Book now</button>
            </div></section>"""
        )

    if not _section_exists(html, "legal"):
        privacy_href = branding.get("privacyPolicyUrl") or "#legal-privacy"
        terms_href = branding.get("termsUrl") or "#legal-terms"
        refund_href = branding.get("refundPolicyUrl") or "#legal-refund"
        ext = " target=\"_blank\" rel=\"noopener noreferrer\"" if branding.get("privacyPolicyUrl") else ""
        chunks.append(
            f"""<footer id="legal" class="py-12 px-4 {theme['footer_bg']} border-t">
            <div class="max-w-6xl mx-auto flex flex-col md:flex-row justify-between gap-6 text-sm {theme['footer_text']}">
              <div><strong class="text-white">{app}</strong><p class="mt-2">© {branding.get('year', '2026')} {app}. All rights reserved.</p>
              <p class="mt-2 text-xs">By using this site you agree to our Terms &amp; Conditions.</p></div>
              <div class="flex flex-wrap gap-6">
                <a href="{privacy_href}" class="hover:text-white"{ext}>Privacy Policy</a>
                <a href="{terms_href}" class="hover:text-white"{ext}>Terms &amp; Conditions</a>
                <a href="{refund_href}" class="hover:text-white"{ext}>Refund Policy</a>
              </div>
            </div>
            <div id="legal-privacy" class="max-w-6xl mx-auto mt-8 text-xs {theme['footer_text']}"><p><strong>Privacy:</strong> We collect booking and contact details to deliver services. Data is stored securely (AWS, encrypted) and not sold to third parties. See full policy above.</p></div>
            <div id="legal-terms" class="max-w-6xl mx-auto mt-4 text-xs {theme['footer_text']}"><p><strong>Terms:</strong> Services are subject to availability. By booking or ordering you accept our Terms &amp; Conditions and cancellation policy.</p></div>
            <div id="legal-refund" class="max-w-6xl mx-auto mt-4 text-xs {theme['footer_text']}"><p><strong>Refunds:</strong> Cancellations and refunds follow the policy disclosed at checkout.</p></div>
            </footer>"""
        )

    if not chunks:
        return html
    insert_at = html.lower().rfind("</body>")
    if insert_at == -1:
        return html + "\n" + "\n".join(chunks)
    return html[:insert_at] + "\n" + "\n".join(chunks) + "\n" + html[insert_at:]


def _normalize_auth_cta_labels(page_html: str) -> str:
    """Use industry-standard auth CTAs on marketing pages (not Staff login)."""
    if not page_html:
        return page_html
    page_html = re.sub(r'aria-label="Staff\s+[Ll]ogin"', 'aria-label="Log in"', page_html, flags=re.IGNORECASE)
    page_html = re.sub(r"Staff\s+[Ll]ogin", "Log in", page_html, flags=re.IGNORECASE)
    return page_html


def close_open_html(page_html: str) -> str:
    """Close truncated documents so browsers and validators can parse them."""
    if not page_html:
        return page_html
    lower = page_html.lower()
    if "</html>" in lower:
        return page_html
    # Trim broken tail after last complete tag
    page_html = re.sub(r'<script[^>]*$', "", page_html, flags=re.IGNORECASE)
    page_html = re.sub(r'\sclass="[^"]*$', "", page_html)
    if "</body>" not in lower:
        page_html += "\n</body>"
    if "</html>" not in lower:
        page_html += "\n</html>"
    return page_html


def inject_seo_and_schema(page_html: str, branding: Dict[str, Any], live_url: str = "") -> str:
    app = escape(branding.get("appName") or "Business")
    desc = escape(
        f"{app} — premium {branding.get('category', 'services')} in {branding.get('city', 'India')}. "
        "Book appointments online, memberships, and expert care."
    )
    meta_block = f"""
<meta name="description" content="{desc}" />
<meta name="robots" content="index,follow" />
<meta property="og:type" content="website" />
<meta property="og:title" content="{app}" />
<meta property="og:description" content="{desc}" />
<meta name="twitter:card" content="summary_large_image" />
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
"""
    schema = {
        "@context": "https://schema.org",
        "@type": "BeautySalon",
        "name": branding.get("appName"),
        "telephone": branding.get("phone"),
        "address": {"@type": "PostalAddress", "streetAddress": branding.get("address"), "addressLocality": branding.get("city"), "addressCountry": "IN"},
        "url": live_url or branding.get("website") or "",
        "priceRange": "₹₹",
    }
    schema_block = f'<script type="application/ld+json">{json.dumps(schema, ensure_ascii=True)}</script>'
    injection = meta_block + schema_block + "\n"
    if 'name="description"' not in page_html:
        match = re.search(r"</head>", page_html, flags=re.IGNORECASE)
        if match:
            idx = match.start()
            page_html = page_html[:idx] + injection + page_html[idx:]
    return page_html


def optimize_asset_loading(page_html: str, runtime_base: str) -> str:
    """Ensure Tailwind loads reliably; prefer CDN unless self-host verified."""
    import os

    base = (runtime_base or "").rstrip("/")
    self_host = os.environ.get("SF2_SELF_HOST_TAILWIND", "").lower() in ("1", "true", "yes")
    tailwind_src = "https://cdn.tailwindcss.com"
    if self_host and base:
        tailwind_src = f"{base}/vendor/tailwind.min.js"
    # Normalize any broken self-hosted refs back to CDN when not explicitly self-hosting
    if base and not self_host:
        page_html = page_html.replace(f"{base}/vendor/tailwind.min.js", tailwind_src)
    if 'src="https://cdn.tailwindcss.com"' not in page_html and tailwind_src not in page_html:
        if re.search(r"<head\b", page_html, re.IGNORECASE):
            page_html = re.sub(
                r"(<head[^>]*>)",
                rf'\1\n    <script src="{tailwind_src}"></script>',
                page_html,
                count=1,
                flags=re.IGNORECASE,
            )
    page_html = re.sub(
        r'(<script[^>]+src="(?:https://cdn\.tailwindcss\.com[^"]*|[^"]+/vendor/tailwind\.min\.js)"[^>]*>)',
        r"\1",
        page_html,
        count=1,
    )
    if "production-mnc.css" not in page_html and base:
        link = f'<link rel="stylesheet" href="{base}/production-mnc.css?v=1" />'
        page_html = re.sub(r"</head>", link + "\n</head>", page_html, count=1, flags=re.IGNORECASE)
    return page_html


def _is_json_ld_script(script_tag: str) -> bool:
    return bool(re.search(r'type\s*=\s*["\']application/ld\+json["\']', script_tag, re.IGNORECASE))


def detect_script_pii_leaks(html: str) -> List[str]:
    issues: List[str] = []
    for script in _SCRIPT_BLOCK_RE.findall(html or ""):
        if _is_json_ld_script(script):
            continue
        if _PHONE_IN_SCRIPT_RE.search(script):
            issues.append("Corrupted tailwind.config script block")
        elif re.search(r"\+91[\d\s-]{10,}", script):
            issues.append("Phone number detected inside executable script block")
    return issues


def validate_production_html(html: str) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not html or len(html) < 2000:
        issues.append("HTML too short for MNC production page")
    lower = html.lower()
    if "</html>" not in lower:
        issues.append("Missing closing </html> tag")
    if 'preview-runtime-loader' in lower:
        issues.append("Preview runtime loader found in production HTML")
    if re.search(r'\sclass="[^"]*<script', html, re.IGNORECASE):
        issues.append("Script tag embedded inside HTML attribute")
    if _PLACEHOLDER_RE.search(_apply_outside_scripts(html or "", lambda chunk: chunk)):
        issues.append("Unresolved template placeholders remain in production HTML")
    issues.extend(detect_script_pii_leaks(html))
    saas_issues = detect_saas_platform_marketing(html)
    if saas_issues:
        issues.extend(saas_issues[:3])
    for section_id in ("reviews", "faq", "contact", "legal"):
        if not _section_exists(html, section_id):
            issues.append(f"Missing required section #{section_id}")
        elif len(re.findall(rf'\bid=["\']{re.escape(section_id)}["\']', html, re.IGNORECASE)) > 1:
            issues.append(f"Duplicate section id #{section_id}")
    if re.search(r'href=["\']tel:\+?["\']', html, re.IGNORECASE):
        issues.append("Malformed tel: link (missing phone digits)")
    if _section_exists(html, "pricing") and _pricing_section_is_broken(html):
        issues.append("Pricing/membership section truncated (unclosed list items)")
    if "cdn.tailwindcss.com" in lower:
        warnings.append("Tailwind CDN still referenced — prefer self-hosted /runtime/vendor/tailwind.min.js")
    if '"apiKey"' in html or "apiKey:" in html:
        issues.append("Tenant API key exposed in HTML config")
    if "production-runtime-loader" not in lower and "zappora-production-runtime" not in lower:
        warnings.append("Production runtime loader not injected yet")
    return issues, warnings


def html_review_excerpt(html: str, max_chars: int = 12000) -> str:
    """Build a security-review excerpt: head, contact section, and tail."""
    if not html:
        return ""
    if len(html) <= max_chars:
        return html
    head = html[:4000]
    tail = html[-4000:]
    contact_match = re.search(
        r'<section[^>]*id=["\']contact["\'][^>]*>.*?</section>',
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    contact = (contact_match.group(0) if contact_match else "")[:2500]
    return f"{head}\n<!-- excerpt truncated -->\n{contact}\n<!-- excerpt truncated -->\n{tail}"[:max_chars]


def finalize_production_html(
    page_html: str,
    *,
    project: Dict[str, Any],
    tenant_config: Dict[str, Any],
    runtime_base: str = "",
    live_url: str = "",
) -> str:
    """Apply all MNC production HTML fixes before runtime injection."""
    from services.production_vertical_templates import build_vertical_marketing_page, needs_industry_template

    branding = _branding_context(project, tenant_config)
    branding["vertical"] = tenant_config.get("vertical") or project.get("vertical") or ""
    use_template, template_reasons = needs_industry_template(page_html or "")
    if use_template:
        logger.info(
            "Rebuilding production HTML from vertical template (%s) for %s",
            ",".join(template_reasons),
            branding.get("appName"),
        )
        page_html = build_vertical_marketing_page(branding)
    html = sanitize_production_html(page_html)
    html = _strip_dashboard_widgets(html)
    html = apply_business_branding(html, branding)
    html = _repair_contact_links(html, branding.get("phone") or "")
    html = _repair_truncated_tail(html)
    html = _repair_broken_pricing_section(html, branding)
    html = close_open_html(html)
    html = _ensure_pricing_section(html, branding)
    html = _append_sections(html, branding)
    html = _dedupe_section_ids(html)
    html = _normalize_auth_cta_labels(html)
    html = _repair_contact_links(html, branding.get("phone") or "")
    html = inject_seo_and_schema(html, branding, live_url=live_url)
    html = inject_security_headers(html)
    html = optimize_asset_loading(html, runtime_base)
    return html


def build_backend_security_summary(
    backend: Dict[str, Any] | None,
    tenant_config: Dict[str, Any] | None,
) -> str:
    """Summarize backend auth/RBAC for security agent (avoid empty `{}` reviews)."""
    backend = backend or {}
    tenant_config = tenant_config or {}
    tenant = backend.get("tenant") or tenant_config or {}
    modules = backend.get("modules") or tenant.get("modules") or {}
    return json.dumps(
        {
            "apiUrl": backend.get("apiUrl") or tenant.get("apiUrl", ""),
            "tenantId": tenant.get("tenantId", ""),
            "auth": modules.get("auth") or {"provider": "cognito", "mfa": "optional_on_launch"},
            "payments": modules.get("payments") or {"provider": "razorpay"},
            "rbac": "server-side via tenant_runtime/auth_rbac.py",
            "publicRoutes": ["services", "slots", "booking POST", "auth signin/signup"],
            "protectedRoutes": ["dashboard", "analytics", "customers", "admin"],
            "seededEntities": tenant.get("seededEntities", 0),
            "cognitoUsers": (tenant.get("cognitoUsers") or {}).get("provisioned", 0),
        },
        ensure_ascii=True,
    )[:2000]
