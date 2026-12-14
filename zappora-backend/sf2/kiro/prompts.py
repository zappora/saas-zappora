"""Kiro + Bedrock prompts for SF2 production generation."""

from __future__ import annotations

from typing import Any, Dict, List

KIRO_VERSION = "1.0.0"


def organization_brief(project: Dict[str, Any]) -> str:
    org = project.get("organization") or {}
    workspace = project.get("workspace") or {}
    phone = (org.get("phone") or "").strip()
    address = (org.get("address") or "").strip().replace("\n", ", ")
    city = workspace.get("timezone") or workspace.get("country") or "India"
    lines = [
        f"Business name: {project.get('appName') or project.get('app_name', 'App')}",
        f"Category: {project.get('businessCategory') or workspace.get('businessCategory', 'Business')}",
        f"City/region: {city}",
    ]
    if address:
        lines.append(f"Address: {address}")
    if phone:
        lines.append(f"Phone (show only in #contact section or tel: links — NEVER inside <script>): {phone}")
    if org.get("website"):
        lines.append(f"Website: {org.get('website')}")
    return "\n".join(lines)


def requirements_prompt(project: Dict[str, Any], plan: Dict[str, Any], compliance: Dict[str, Any]) -> str:
    return f"""You are Kiro, a principal solutions architect for Zappora production deployments.

Produce a concise requirements specification (markdown) for a paid SMB app going live.

Business: {project.get('appName') or project.get('app_name', 'App')}
Category: {project.get('businessCategory') or project.get('business_category', 'Business')}
Vertical: {compliance.get('vertical', 'default')}
Plan: {plan.get('planId', 'launch')} ({plan.get('name', '')})
Platforms: {', '.join(project.get('platforms') or plan.get('platforms') or [])}
Features: {', '.join(project.get('features') or plan.get('features') or [])}
User prompt: {project.get('prompt', '')}

Include: personas, core user journeys, data entities, non-functional requirements (security, scale, accessibility), and acceptance criteria for web + Android + iOS.
Return markdown only."""


def design_prompt(requirements_md: str, project: Dict[str, Any]) -> str:
    return f"""You are Kiro. From the requirements below, produce a technical design (markdown) for production deployment.

Requirements:
{requirements_md}

App name: {project.get('appName') or project.get('app_name', 'App')}

Include: information architecture, screen map, API resource model, DynamoDB entities, mobile navigation, error handling, and production hardening checklist.

Architecture 2 client stack (MNC standard): TypeScript monorepo — Next.js App Router (static export) web, React Native (Expo) mobile, Kotlin Jetpack Compose Android shell, Swift SwiftUI iOS shell, shared @zappora/domain + @zappora/ui packages.
Return markdown only."""


def production_html_prompt(
    *,
    project: Dict[str, Any],
    design_md: str,
    preview_html: str,
    brand_color: str,
    api_url: str,
) -> str:
    app_name = project.get("appName") or project.get("app_name", "App")
    prompt = project.get("prompt", "")
    preview_snippet = (preview_html or "")[:12000]
    return f"""You are a principal frontend engineer shipping a production-grade Indian SMB web app.

DESIGN SPEC (Kiro):
{design_md[:8000]}

BUSINESS: {app_name}
Brand color: {brand_color}
User request: {prompt}
Production API base (runtime will inject): {api_url}

ORGANIZATION (use real values in #contact — never in <script> blocks):
{organization_brief(project)}

EXISTING PREVIEW HTML (enhance — do not discard unique design):
{preview_snippet}

OUTPUT RULES (strict):
- Return ONLY valid HTML. No markdown. Start with <!DOCTYPE html> and end with </html>.
- Complete document — never truncate mid-tag or mid-attribute. Close all tags.
- Tailwind CDN + vanilla JS only. Mobile-first, accessible, production polish.
- Indian market copy with ₹ pricing where relevant.
- Use the real business name from the prompt — never "testing123", "Your Gym", or placeholder brands.
- UNIQUE visual design at ~70% creative temperature — distinct layout, typography, color palette, imagery, and section structure per app. Never copy a generic template or reuse the same layout across deployments.
- Required sections with stable ids: hero, services, pricing (#pricing), reviews (#reviews), FAQ (#faq), contact (#contact), legal footer (#legal).
- Header buttons: data-zp-action="login", data-zp-action="dashboard", data-zp-action="book"
- Pricing cards: each CTA button must have data-zp-plan-id="starter|pro|enterprise" and data-zp-action="plan-select"
- Do NOT add admin dashboard widgets or fake KPI counters on the public marketing page.
- Do NOT implement auth/booking JS — Zappora production runtime handles Layer 2.
- Do NOT inject preview-runtime-loader.js or production API keys in HTML.
- Do NOT use {{template}} placeholders — use data-zp-bind attributes instead.
- MNC quality: semantic HTML, meta viewport, og:title, consistent spacing, no lorem ipsum.
- Minimum page weight: hero with nav, 6+ service cards in #services, #about story, 3-tier #pricing, reviews, FAQ, contact — never ship a page with only FAQ/reviews fragments.
- Use Fraunces or similar display font + DM Sans body; dark premium aesthetic with brand accent color."""


def production_backend_prompt(
    *,
    project: Dict[str, Any],
    design_md: str,
    vertical: str,
    features: List[str],
) -> str:
    return f"""You are Kiro backend architect. Return ONLY valid JSON (no markdown).

Design:
{design_md[:6000]}

Business: {project.get('appName') or project.get('app_name', 'App')}
Vertical: {vertical}
Features: {features}

JSON schema:
{{
  "services": [{{"id":"svc-1","name":"...","price":599,"durationMin":45,"category":"...","currency":"INR","active":true}}],
  "customers": [{{"name":"...","email":"...","phone":"...","tags":[]}}],
  "bookings": [],
  "customEndpoints": [{{"path":"/offers","method":"GET","description":"..."}}],
  "businessRules": ["..."]
}}

Generate 5-8 realistic services for the vertical, 2-3 sample customers, production-ready Indian SMB data."""


def production_mobile_prompt(
    *,
    project: Dict[str, Any],
    design_md: str,
    api_url: str,
    app_name: str,
) -> str:
    return f"""You are a senior React Native (Expo) engineer. Return ONLY valid TypeScript for App.tsx (no markdown).

Design:
{design_md[:5000]}

App: {app_name}
API: {api_url}

Requirements:
- SafeAreaView, professional UI matching business
- Fetch /services (public) and /bookings (with X-Tenant-Api-Key from Constants.expoConfig.extra.apiKey)
- Loading and error states
- Pull-to-refresh
- Production-grade structure, no placeholders
"""


def web_brief_prompt(
    *,
    project: Dict[str, Any],
    subvertical: str,
    labels: Dict[str, str],
    design_options: Dict[str, Any],
    sections: List[str],
) -> str:
    """JSON-only brief for the prebuilt tenant-web shell: copy plus design choices from fixed options."""
    options = "\n".join(f"- {k}: one of {list(v)}" for k, v in design_options.items())
    return f"""You write the website brief for ONE real local business. Output JSON only, no markdown.

{organization_brief(project)}
Sub-category: {subvertical}
Owner's own words: {(project.get('prompt') or '')[:600]}
Staff are called: {labels.get('staffPlural')}. A booking is called: {labels.get('bookingSingular')}.

Return exactly:
{{"copy": {{"heroTitle": str (<=80 chars), "heroSubtitle": str (<=220), "tagline": str (<=60), "about": str (<=900),
  "highlights": [3 short strs], "faq": [up to 5 {{"q": str, "a": str}}]}},
  "design": {{"layout": ..., "typography": ..., "shape": ..., "tone": ..., "density": ..., "cards": ...,
  "sectionOrder": [subset of {sections}]}}}}

Design options (pick what suits THIS business and its customers, not a default):
{options}

Copy rules:
- Plain, specific, local. Write like the owner talking to a regular customer. Mention the city if known.
- Only claim what is true from the details above: online booking, choosing a {labels.get('staffSingular', 'staff member').lower()}, UPI/card payment.
- Do not invent awards, years in business, customer counts, ratings, reviews, prices or certifications.
- Banned words: unlock, elevate, seamless, world-class, revolutionize, one-stop, cutting-edge, next level,
  transform your, unleash, embark, journey, look no further, state-of-the-art, best-in-class, game-changer.
- FAQ answers must be practical (booking, cancellation, payment, what to bring) and must not promise policies
  that are not stated; say "please call us" where the policy is unknown.
"""
