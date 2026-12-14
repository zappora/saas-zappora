"""Bedrock-powered production generation for SF2 — frontend, backend, mobile."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from services.bedrock_converse import bedrock_enabled, converse_execution, converse_planning, extract_html, extract_json
from services.preview_proxy_service import fetch_clean_preview_html, fetch_preview_html
from services.web_deploy_service import post_process_production_html
from sf2.agents.registry import agents_enabled
from sf2.agents.swarm import (
    run_backend_agent,
    run_frontend_agent,
    run_production_swarm,
)
from sf2.kiro.prompts import (
    production_backend_prompt,
    production_html_prompt,
    production_mobile_prompt,
)

logger = logging.getLogger(__name__)


def generate_production_frontend(
    project: Dict[str, Any],
    *,
    kiro_spec: Dict[str, Any],
    preview_url: str,
    api_url: str,
    supervisor_plan: Optional[Dict[str, Any]] = None,
    tenant_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Bedrock Agent or Converse-enhance preview HTML for production deployment."""
    if agents_enabled() and supervisor_plan:
        return run_frontend_agent(
            project,
            supervisor_plan=supervisor_plan,
            kiro_spec=kiro_spec,
            preview_url=preview_url,
            api_url=api_url,
            tenant_config=tenant_config or project.get("tenant_config") or {},
        )

    preview_html = ""
    if preview_url:
        try:
            preview_html = fetch_clean_preview_html(preview_url)
        except Exception as exc:
            logger.warning("Could not fetch preview HTML: %s", exc)

    brand_color = (
        project.get("color")
        or (project.get("preview") or {}).get("color")
        or "#7c3aed"
    )
    design_md = kiro_spec.get("design", "")

    if not bedrock_enabled():
        html = preview_html
        if preview_html:
            project_id = project.get("projectId") or project.get("project_id") or "app"
            html = post_process_production_html(
                preview_html,
                project=project,
                tenant_config=tenant_config or project.get("tenant_config") or {},
                live_url=f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html",
            )
        return {
            "html": html,
            "source": "preview_finalized",
            "enhanced": False,
        }

    try:
        raw = converse_execution(
            production_html_prompt(
                project=project,
                design_md=design_md,
                preview_html=preview_html,
                brand_color=brand_color,
                api_url=api_url,
            ),
            system="Return production HTML only. MNC-grade quality.",
            max_tokens=16000,
            temperature=0.45,
        )
        html = extract_html(raw)
        if "<html" not in html.lower():
            raise ValueError("Bedrock did not return valid HTML")
        project_id = project.get("projectId") or project.get("project_id") or "app"
        html = post_process_production_html(
            html,
            project=project,
            tenant_config=tenant_config or project.get("tenant_config") or {},
            live_url=f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html",
        )
        return {
            "html": html,
            "source": "bedrock_kiro",
            "enhanced": True,
        }
    except Exception as exc:
        logger.warning("Bedrock frontend generation degraded: %s", exc)
        fallback_html = preview_html
        if preview_html:
            try:
                project_id = project.get("projectId") or project.get("project_id") or "app"
                fallback_html = post_process_production_html(
                    preview_html,
                    project=project,
                    tenant_config=tenant_config or project.get("tenant_config") or {},
                    live_url=f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html",
                )
            except Exception as post_exc:
                logger.warning("Preview fallback post-process failed: %s", post_exc)
        return {
            "html": fallback_html,
            "source": "preview_finalized",
            "enhanced": False,
            "warning": str(exc),
        }


def generate_web_brief(project: Dict[str, Any]) -> Dict[str, Any]:
    """Bedrock copy + design brief for the tenant-web shell. Returns {} on any failure (deterministic defaults apply).

    Output is untrusted: build_tenant_web_config() validates it with tenant_runtime.site_design normalizers.
    """
    if not bedrock_enabled():
        return {}
    from sf2.kiro.prompts import web_brief_prompt
    from sf2.monorepo_codegen import _vertical_key, business_text
    from sf2.web_modules import detect_subvertical, get_profile
    from tenant_runtime.site_design import DESIGN_OPTIONS, HOME_SECTIONS

    vertical_key = _vertical_key(project.get("businessCategory") or project.get("vertical") or "")
    subvertical = detect_subvertical(vertical_key, business_text(project))
    profile = get_profile(vertical_key, subvertical)
    try:
        raw = converse_execution(
            web_brief_prompt(
                project=project,
                subvertical=subvertical,
                labels=profile["labels"],
                design_options=DESIGN_OPTIONS,
                sections=list(HOME_SECTIONS),
            ),
            system="Return valid JSON only.",
            max_tokens=1800,
            temperature=0.7,
        )
        brief = json.loads(extract_json(raw))
        if not isinstance(brief, dict):
            raise ValueError("brief is not an object")
        return {"copy": brief.get("copy") or {}, "design": brief.get("design") or {}, "source": "bedrock"}
    except Exception as exc:
        logger.warning("Web brief generation degraded: %s", exc)
        return {}


def generate_production_backend_data(
    project: Dict[str, Any],
    *,
    kiro_spec: Dict[str, Any],
    vertical: str,
    features: List[str],
    supervisor_plan: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Bedrock Agent or Converse-generate tenant seed data and business rules."""
    if agents_enabled() and supervisor_plan:
        return run_backend_agent(
            project,
            supervisor_plan=supervisor_plan,
            vertical=vertical,
            features=features,
            kiro_spec=kiro_spec,
        )

    if not bedrock_enabled():
        return {"source": "vertical_seeds", "custom": False}

    try:
        raw = converse_execution(
            production_backend_prompt(
                project=project,
                design_md=kiro_spec.get("design", ""),
                vertical=vertical,
                features=features,
            ),
            system="Return valid JSON only.",
            max_tokens=4096,
            temperature=0.35,
        )
        data = extract_json(raw)
        return {"source": "bedrock_kiro", "custom": True, "data": data}
    except Exception as exc:
        logger.warning("Bedrock backend generation degraded: %s", exc)
        return {"source": "vertical_seeds", "custom": False, "warning": str(exc)}


def generate_production_mobile_source(
    project: Dict[str, Any],
    *,
    kiro_spec: Dict[str, Any],
    tenant_config: Dict[str, Any],
) -> Optional[str]:
    """Bedrock-generate Expo App.tsx for production mobile."""
    if not bedrock_enabled():
        return None

    app_name = project.get("appName") or project.get("app_name", "App")
    try:
        raw = converse(
            production_mobile_prompt(
                project=project,
                design_md=kiro_spec.get("design", ""),
                api_url=tenant_config.get("apiUrl", ""),
                app_name=app_name,
            ),
            system="Return TypeScript source for App.tsx only.",
            max_tokens=8000,
            temperature=0.45,
        )
        text = raw.strip()
        if "```" in text:
            import re

            match = re.search(r"```(?:tsx?|typescript)?\s*([\s\S]*?)```", text)
            if match:
                text = match.group(1).strip()
        if "export default" not in text:
            raise ValueError("Invalid App.tsx from Bedrock")
        return text
    except Exception as exc:
        logger.warning("Bedrock mobile generation degraded: %s", exc)
        return None
