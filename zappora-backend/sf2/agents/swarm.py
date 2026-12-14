"""SF2 Bedrock Agent swarm — supervisor-orchestrated production pipeline."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from services.bedrock_converse import bedrock_enabled, extract_html
from services.html_completeness import build_backend_security_summary, detect_saas_platform_marketing, html_review_excerpt, validate_production_html
from services.preview_proxy_service import fetch_clean_preview_html, fetch_preview_html
from services.web_deploy_service import post_process_production_html
from sf2.agents.base import run_agent
from sf2.agents.domain_experts import expert_for_project
from sf2.agents.prompts import (
    BACKEND_SYSTEM,
    DEVOPS_SYSTEM,
    FRONTEND_SYSTEM,
    QUALITY_SYSTEM,
    SECURITY_SYSTEM,
    SUPERVISOR_SYSTEM,
    backend_user_prompt,
    devops_user_prompt,
    frontend_user_prompt,
    quality_user_prompt,
    qa_director_user_prompt,
    security_user_prompt,
    supervisor_user_prompt,
)
from sf2.agents.registry import AGENTS, agents_enabled

logger = logging.getLogger(__name__)

_SECURITY_APPROVAL_MIN_SCORE = 70


def _is_mfa_finding(issue: Any) -> bool:
    text = issue.get("finding", "") if isinstance(issue, dict) else str(issue)
    return "mfa" in text.lower() or "multi-factor" in text.lower()


def _normalize_security_approval(
    data: Dict[str, Any],
    *,
    compliance_zone: str = "A",
    plan_tier: str = "launch",
) -> Dict[str, Any]:
    """Align Bedrock security verdict with validator + score policy."""
    passed = bool(data.get("passed", True))
    score = int(data.get("score") or 0)
    issues = [i for i in (data.get("issues") or []) if isinstance(i, dict)]
    blocking = [
        issue
        for issue in issues
        if str(issue.get("severity", "")).lower() in ("critical", "high")
    ]
    # Launch / Zone A: Cognito MFA is optional by plan architecture — warn, do not block.
    if (compliance_zone or "A").upper() == "A" or (plan_tier or "launch").lower() == "launch":
        mfa_blockers = [issue for issue in blocking if _is_mfa_finding(issue)]
        if mfa_blockers and len(mfa_blockers) == len(blocking):
            blocking = []
            for issue in mfa_blockers:
                if isinstance(issue, dict):
                    issue["severity"] = "medium"
            data.setdefault("warnings", []).append(
                "MFA optional on Launch/Zone A — enable for Growth/Scale tiers"
            )
    approved = data.get("approved")
    if approved is None:
        approved = passed
    if passed and not blocking and score >= _SECURITY_APPROVAL_MIN_SCORE:
        approved = True
    elif not blocking and passed:
        approved = True
    data["passed"] = passed
    data["approved"] = approved
    return data


def _session_id(project: Dict[str, Any]) -> str:
    return str(project.get("projectId") or project.get("project_id") or "sf2-session")


def run_supervisor_plan(
    project: Dict[str, Any],
    plan: Dict[str, Any],
    *,
    kiro_spec: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Supervisor agent creates the execution plan for the swarm."""
    expert = expert_for_project(project)
    if not agents_enabled() or not bedrock_enabled():
        return {
            "source": "fallback",
            "plan": {"mode": "sequential"},
            "frontendBrief": project.get("prompt", ""),
            "backendBrief": f"Seed data for {expert['vertical']}",
            "securityBrief": "Standard OWASP review",
            "qualityChecklist": ["runtime hooks", "unique design", "no placeholders"],
            "devopsChecklist": ["CloudFront deploy", "tenant API health"],
            "domainExpertRole": expert.get("expert_title"),
            "expert": expert,
        }

    result = run_agent(
        AGENTS["supervisor"],
        session_id=_session_id(project),
        system=SUPERVISOR_SYSTEM,
        prompt=supervisor_user_prompt(project, plan, expert),
        parse_json=True,
    )
    data = result.get("data") or {}
    data["source"] = result.get("source", "converse_opus_4_6")
    data["expert"] = expert
    if kiro_spec:
        data["kiroDesign"] = (kiro_spec.get("design") or "")[:500]
    return data


def _live_url_for_project(project: Dict[str, Any]) -> str:
    project_id = project.get("projectId") or project.get("project_id") or "app"
    return f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html"


def _finalize_preview_html(
    preview_html: str,
    project: Dict[str, Any],
    tenant_config: Optional[Dict[str, Any]],
) -> str:
    if not preview_html:
        return preview_html
    return post_process_production_html(
        preview_html,
        project=project,
        tenant_config=tenant_config or project.get("tenant_config") or {},
        live_url=_live_url_for_project(project),
    )


def _html_quality_score(html: str) -> int:
    issues, _ = validate_production_html(html)
    penalty = sum(30 if "Missing" in issue or "Duplicate" in issue else 15 for issue in issues)
    return max(0, 100 - penalty)


def run_frontend_agent(
    project: Dict[str, Any],
    *,
    supervisor_plan: Dict[str, Any],
    kiro_spec: Dict[str, Any],
    preview_url: str,
    api_url: str,
    tenant_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Frontend agent generates unique production HTML."""
    expert = supervisor_plan.get("expert") or expert_for_project(project)
    preview_html = ""
    if preview_url:
        try:
            preview_html = fetch_clean_preview_html(preview_url)
        except Exception as exc:
            logger.warning("Preview fetch failed: %s", exc)

    finalized_preview = _finalize_preview_html(preview_html, project, tenant_config)
    if not agents_enabled() or not bedrock_enabled():
        return {
            "html": finalized_preview or preview_html,
            "source": "preview_finalized",
            "enhanced": False,
        }

    brief = supervisor_plan.get("frontendBrief") or project.get("prompt", "")
    design_md = kiro_spec.get("design", "")

    result = run_agent(
        AGENTS["frontend"],
        session_id=_session_id(project),
        system=FRONTEND_SYSTEM,
        prompt=frontend_user_prompt(project, expert, brief, design_md, preview_html, api_url),
        parse_json=False,
    )
    raw = result.get("raw", "")
    try:
        candidate = extract_html(raw)
        if "<html" not in candidate.lower():
            raise ValueError("Invalid HTML from frontend agent")
        candidate = post_process_production_html(
            candidate,
            project=project,
            tenant_config=tenant_config or {},
            live_url=_live_url_for_project(project),
        )
        candidate_score = _html_quality_score(candidate)
        preview_score = _html_quality_score(finalized_preview) if finalized_preview else 0
        saas_on_preview = detect_saas_platform_marketing(finalized_preview or "")
        saas_on_agent = detect_saas_platform_marketing(candidate)
        if saas_on_agent and not saas_on_preview:
            logger.info("Rejecting agent HTML with SaaS platform marketing copy")
            candidate_score = min(candidate_score, 40)
        if saas_on_preview and not saas_on_agent:
            preview_score = min(preview_score, 40)
        if finalized_preview and (candidate_score < preview_score or candidate_score < 70):
            logger.info(
                "Using finalized preview over agent HTML (scores preview=%s agent=%s)",
                preview_score,
                candidate_score,
            )
            return {
                "html": finalized_preview,
                "source": "preview_finalized",
                "enhanced": False,
                "agentRole": "frontend",
                "warning": "Agent HTML failed quality gate; preview used",
            }
        return {
            "html": candidate,
            "source": result.get("source", "agent_frontend"),
            "enhanced": True,
            "agentRole": "frontend",
            "model": "claude-opus-4-6",
        }
    except Exception as exc:
        logger.warning("Frontend agent degraded: %s", exc)
        return {
            "html": finalized_preview or preview_html,
            "source": "preview_fallback",
            "enhanced": False,
            "warning": str(exc),
        }


def run_backend_agent(
    project: Dict[str, Any],
    *,
    supervisor_plan: Dict[str, Any],
    vertical: str,
    features: List[str],
    kiro_spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Backend agent generates tenant seed data and business rules."""
    expert = supervisor_plan.get("expert") or expert_for_project(project)
    if not agents_enabled() or not bedrock_enabled():
        return {"source": "vertical_seeds", "custom": False}

    brief = supervisor_plan.get("backendBrief") or ""
    result = run_agent(
        AGENTS["backend"],
        session_id=_session_id(project),
        system=BACKEND_SYSTEM,
        prompt=backend_user_prompt(project, expert, brief, features),
        parse_json=True,
    )
    data = result.get("data") or {}
    if data.get("services"):
        return {
            "source": result.get("source", "agent_backend"),
            "custom": True,
            "data": data,
            "agentRole": "backend",
            "model": "claude-opus-4-6",
        }
    return {"source": "vertical_seeds", "custom": False, "warning": "Backend agent returned no services"}


def run_security_agent(
    project: Dict[str, Any],
    *,
    html: str,
    backend_summary: str,
    tenant_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Security agent reviews production artifacts."""
    project_id = project.get("projectId") or project.get("project_id") or "app"
    html = post_process_production_html(
        html,
        project=project,
        tenant_config=tenant_config or project.get("tenant_config") or {},
        live_url=f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html",
    )
    validator_issues, validator_warnings = validate_production_html(html)
    if validator_issues:
        return {
            "passed": False,
            "approved": False,
            "score": 0,
            "issues": [
                {"severity": "critical", "finding": issue, "remediation": "Fix in html_completeness finalize pipeline"}
                for issue in validator_issues
            ],
            "warnings": validator_warnings,
            "source": "html_validator",
            "sanitizedHtml": html,
        }

    if not agents_enabled() or not bedrock_enabled():
        return {
            "passed": True,
            "score": 80,
            "issues": [],
            "warnings": validator_warnings,
            "approved": True,
            "source": "skipped",
            "sanitizedHtml": html,
        }

    result = run_agent(
        AGENTS["security"],
        session_id=_session_id(project),
        system=SECURITY_SYSTEM,
        prompt=security_user_prompt(
            project,
            html_review_excerpt(html),
            backend_summary,
            validator_issues="; ".join(validator_issues) or "none",
        ),
        parse_json=True,
    )
    data = result.get("data") or {}
    data["source"] = result.get("source", "agent_security")
    data.setdefault("passed", True)
    data.setdefault("approved", data.get("passed", True))
    plan_arch = (tenant_config or {}).get("planArchitecture") or project.get("planArchitecture") or {}
    data = _normalize_security_approval(
        data,
        compliance_zone=str(plan_arch.get("complianceZone") or project.get("complianceZone") or "A"),
        plan_tier=str(plan_arch.get("planId") or plan_arch.get("tier") or project.get("planId") or "launch"),
    )
    if validator_warnings:
        data.setdefault("warnings", validator_warnings)
    data["sanitizedHtml"] = html
    return data


def run_quality_agent(
    project: Dict[str, Any],
    *,
    html: str,
    supervisor_plan: Dict[str, Any],
) -> Dict[str, Any]:
    """Quality agent validates production readiness beyond automated gates."""
    expert = supervisor_plan.get("expert") or expert_for_project(project)
    if not agents_enabled() or not bedrock_enabled():
        return {"passed": True, "score": 85, "issues": [], "warnings": [], "source": "skipped"}

    result = run_agent(
        AGENTS["quality"],
        session_id=_session_id(project),
        system=QUALITY_SYSTEM,
        prompt=quality_user_prompt(project, html_review_excerpt(html), expert),
        parse_json=True,
    )
    data = result.get("data") or {}
    data["source"] = result.get("source", "agent_quality")
    data.setdefault("passed", True)
    return data


def run_qa_director_agent(
    project: Dict[str, Any],
    *,
    quality_gate: Dict[str, Any],
    categories: Dict[str, List[str]],
    supervisor_plan: Dict[str, Any],
    cycle: int = 1,
) -> Dict[str, Any]:
    """Senior QA director — triage gate failures and assign owner agents."""
    expert = supervisor_plan.get("expert") or expert_for_project(project)
    fallback = {
        "passed": quality_gate.get("passed", False),
        "score": 0 if quality_gate.get("issues") else 85,
        "issues": quality_gate.get("issues") or [],
        "warnings": quality_gate.get("warnings") or [],
        "agentAssignments": {
            "integrations": categories.get("integrations") or [],
            "backend": categories.get("modules") or categories.get("api") or [],
            "security": categories.get("html") or [],
            "devops": categories.get("mobile") or [],
        },
        "recommendation": "ship" if quality_gate.get("passed") else "hold",
        "source": "deterministic_qa",
    }
    if not agents_enabled() or not bedrock_enabled():
        return fallback

    result = run_agent(
        AGENTS["quality"],
        session_id=_session_id(project),
        system=QUALITY_SYSTEM,
        prompt=qa_director_user_prompt(
            project,
            quality_gate=quality_gate,
            categories=categories,
            expert=expert,
            cycle=cycle,
        ),
        parse_json=True,
    )
    data = result.get("data") or {}
    data["source"] = result.get("source", "agent_qa_director")
    data.setdefault("passed", not quality_gate.get("issues"))
    data.setdefault("agentAssignments", fallback["agentAssignments"])
    data.setdefault("recommendation", "ship" if data.get("passed") else "hold")
    return data


def run_devops_agent(
    project: Dict[str, Any],
    *,
    infra: Dict[str, Any],
    api_url: str,
    live_url: str = "",
) -> Dict[str, Any]:
    """DevOps agent validates deployment readiness."""
    if not agents_enabled() or not bedrock_enabled():
        return {"deploymentReady": True, "checklist": [], "source": "skipped"}

    result = run_agent(
        AGENTS["devops"],
        session_id=_session_id(project),
        system=DEVOPS_SYSTEM,
        prompt=devops_user_prompt(project, infra, api_url, live_url),
        parse_json=True,
    )
    data = result.get("data") or {}
    data["source"] = result.get("source", "agent_devops")
    data.setdefault("deploymentReady", True)
    return data


def run_production_swarm(
    project: Dict[str, Any],
    plan: Dict[str, Any],
    *,
    kiro_spec: Optional[Dict[str, Any]] = None,
    preview_url: str = "",
    api_url: str = "",
    vertical: str = "default",
    features: Optional[List[str]] = None,
    infra: Optional[Dict[str, Any]] = None,
    phase: str = "full",
    supervisor_plan: Optional[Dict[str, Any]] = None,
    tenant_config: Optional[Dict[str, Any]] = None,
    backend_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Execute the Bedrock Agent swarm for SF2 production.

    Phases:
    - plan: supervisor only
    - generate: supervisor + frontend + backend
    - review: security + quality (requires html in project)
    - devops: devops agent (post-deploy)
    - full: all agents in sequence
    """
    kiro_spec = kiro_spec or {}
    features = features or plan.get("features", [])
    outputs: Dict[str, Any] = {"phases": [], "model": "global.anthropic.claude-opus-4-6-v1"}

    supervisor_plan = supervisor_plan or run_supervisor_plan(project, plan, kiro_spec=kiro_spec)
    outputs["supervisor"] = supervisor_plan
    outputs["phases"].append("supervisor")

    if phase in ("full", "generate", "plan"):
        if phase != "plan":
            frontend = run_frontend_agent(
                project,
                supervisor_plan=supervisor_plan,
                kiro_spec=kiro_spec,
                preview_url=preview_url,
                api_url=api_url,
                tenant_config=tenant_config or project.get("tenant_config") or {},
            )
            outputs["frontend"] = frontend
            outputs["phases"].append("frontend")

            backend = run_backend_agent(
                project,
                supervisor_plan=supervisor_plan,
                vertical=vertical,
                features=features,
                kiro_spec=kiro_spec,
            )
            outputs["backend"] = backend
            outputs["phases"].append("backend")

    html = (outputs.get("frontend") or {}).get("html") or project.get("production_html", "")

    if phase in ("full", "review") and html:
        backend_summary = build_backend_security_summary(
            backend_data or outputs.get("backend"),
            tenant_config or project.get("tenant_config") or {},
        )
        security = run_security_agent(
            project,
            html=html,
            backend_summary=backend_summary,
            tenant_config=tenant_config,
        )
        html = security.pop("sanitizedHtml", html)
        outputs["sanitizedHtml"] = html
        outputs["security"] = security
        outputs["phases"].append("security")

        quality = run_quality_agent(project, html=html, supervisor_plan=supervisor_plan)
        outputs["quality"] = quality
        outputs["phases"].append("quality")

        if security.get("approved") is False:
            outputs["blocked"] = True
            top_issue = ""
            for issue in security.get("issues") or []:
                finding = issue.get("finding") if isinstance(issue, dict) else str(issue)
                if finding:
                    top_issue = finding
                    break
            outputs["blockReason"] = top_issue or "Security agent did not approve"

    if phase in ("full", "devops"):
        devops = run_devops_agent(
            project,
            infra=infra or {},
            api_url=api_url,
            live_url=project.get("liveUrl", ""),
        )
        outputs["devops"] = devops
        outputs["phases"].append("devops")

    outputs["success"] = not outputs.get("blocked", False)
    return outputs
