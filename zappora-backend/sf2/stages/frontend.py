"""SF2 stage: BedrockProductionFrontend → BedrockAgentReview."""

from __future__ import annotations

from typing import Any, Dict

from sf2.agents.swarm import run_production_swarm
from sf2.bedrock_production import generate_production_frontend, generate_web_brief


def run_frontend(state: Dict[str, Any]) -> Dict[str, Any]:
    project = state["project"]
    ir = state["ir"]
    backend = state["backend"]
    plan = state["plan"]
    plan_architecture = state["plan_architecture"]
    kiro_spec = state.get("kiro_spec") or {}
    supervisor_plan = state.get("supervisor_plan") or {}
    tenant_config = state.get("tenant_config") or backend.get("tenant") or {}

    preview_url = project.get("previewUrl") or (project.get("preview") or {}).get("previewUrl") or ""

    frontend_result = generate_production_frontend(
        project,
        kiro_spec=kiro_spec,
        preview_url=preview_url,
        api_url=backend.get("apiUrl", ""),
        supervisor_plan=supervisor_plan,
        tenant_config=tenant_config,
    )
    production_html = frontend_result.get("html", "")
    project["production_html"] = production_html
    ir["productionFrontend"] = frontend_result
    ir["webBrief"] = generate_web_brief(project)

    review_swarm = run_production_swarm(
        project,
        plan,
        kiro_spec=kiro_spec,
        preview_url=preview_url,
        api_url=backend.get("apiUrl", ""),
        vertical=ir.get("vertical", "default"),
        features=plan_architecture.get("features") or [],
        phase="review",
        supervisor_plan=supervisor_plan,
        tenant_config=tenant_config,
        backend_data=backend,
    )
    production_html = review_swarm.get("sanitizedHtml") or production_html
    project["production_html"] = production_html
    ir["productionFrontend"]["html"] = production_html
    ir["agentReview"] = review_swarm

    return {
        "production_html": production_html,
        "frontend_result": frontend_result,
        "agent_review": review_swarm,
        "blocked": review_swarm.get("blocked", False),
        "block_reason": review_swarm.get("blockReason", ""),
        "project": project,
        "ir": ir,
    }
