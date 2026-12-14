"""Senior QA director — automated gate, remediation, and agent coordination."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from services.html_completeness import validate_production_html
from services.web_deploy_service import post_process_production_html
from sf2.agents.swarm import run_qa_director_agent
from sf2.quality_gate import run_quality_gate
from tenant_runtime.cognito_provisioner import provision_cognito_users, users_from_seeds
from tenant_runtime.provisioner import provision_tenant_runtime
from tenant_runtime.repository import get_tenant, put_tenant
from tenant_runtime.seed_data import seeds_for_vertical

logger = logging.getLogger(__name__)

_MAX_QA_CYCLES = 2


def whatsapp_gate_bypass_enabled() -> bool:
    return os.environ.get("SF2_BYPASS_WHATSAPP_GATE", "false").lower() in ("1", "true", "yes")


def maps_gate_bypass_enabled() -> bool:
    return os.environ.get("SF2_BYPASS_MAPS_GATE", "false").lower() in ("1", "true", "yes")


def _filter_integration_blockers(
    issues: List[str],
    warnings: List[str],
    *,
    keyword: str,
    bypass_enabled: bool,
    label: str,
) -> Tuple[List[str], List[str], List[str]]:
    if not bypass_enabled:
        return issues, warnings, []
    kept: List[str] = []
    deferred: List[str] = []
    for issue in issues:
        if keyword in issue.lower():
            deferred.append(issue)
        else:
            kept.append(issue)
    for msg in deferred:
        warnings.append(f"[deferred {label} bypass] {msg}")
    return kept, warnings, deferred


def _filter_whatsapp_blockers(issues: List[str], warnings: List[str]) -> Tuple[List[str], List[str], List[str]]:
    """Move WhatsApp integration blockers to warnings when temporary bypass is enabled."""
    return _filter_integration_blockers(
        issues,
        warnings,
        keyword="whatsapp",
        bypass_enabled=whatsapp_gate_bypass_enabled(),
        label="WhatsApp",
    )


def _filter_maps_blockers(issues: List[str], warnings: List[str]) -> Tuple[List[str], List[str], List[str]]:
    return _filter_integration_blockers(
        issues,
        warnings,
        keyword="maps",
        bypass_enabled=maps_gate_bypass_enabled(),
        label="maps",
    )


def _categorize_issues(issues: List[str]) -> Dict[str, List[str]]:
    buckets: Dict[str, List[str]] = {
        "integrations": [],
        "auth": [],
        "html": [],
        "api": [],
        "modules": [],
        "mobile": [],
        "other": [],
    }
    for issue in issues:
        lower = issue.lower()
        if any(k in lower for k in ("whatsapp", "ses", "maps", "email feature", "razorpay")):
            buckets["integrations"].append(issue)
        elif "role management" in lower or "role_management" in lower:
            buckets["modules"].append(issue)
        elif any(k in lower for k in ("auth", "signin", "cognito")):
            buckets["auth"].append(issue)
        elif "ai assistant" in lower:
            buckets["modules"].append(issue)
        elif any(k in lower for k in ("html", "placeholder", "doctype", "section", "tailwind")):
            buckets["html"].append(issue)
        elif any(k in lower for k in ("api", "health", "booking", "payments", "crm", "ai assistant")):
            buckets["api"].append(issue)
        elif "apk" in lower or "mobile" in lower or "android" in lower:
            buckets["mobile"].append(issue)
        else:
            buckets["other"].append(issue)
    return buckets


def _refresh_tenant_entitlements(
    *,
    project: Dict[str, Any],
    ir: Dict[str, Any],
    features: List[str],
    compliance_zone: str,
    scale_profile: str,
    plan_architecture: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Re-merge plan + UI features into tenant modules (all verticals)."""
    try:
        return provision_tenant_runtime(
            project,
            ir,
            features=features,
            compliance_zone=compliance_zone,
            scale_profile=scale_profile,
            plan_architecture=plan_architecture,
        )
    except Exception as exc:
        logger.warning("Tenant entitlement refresh failed: %s", exc)
        return {}


def _ensure_cognito_users(*, tenant_id: str, app_name: str, vertical: str) -> Dict[str, Any]:
    try:
        from services.cognito_oauth_service import ensure_password_auth_flows

        ensure_password_auth_flows()
        seeds = seeds_for_vertical(vertical, app_name)
        users = users_from_seeds(seeds)
        return provision_cognito_users(tenant_id, users)
    except Exception as exc:
        logger.warning("Cognito reprovision failed: %s", exc)
        return {"errors": [str(exc)]}


def _patch_tenant_modules_from_entitlements(tenant_id: str, modules: Dict[str, Any], features: List[str]) -> None:
    try:
        existing = get_tenant(tenant_id)
        if not existing:
            return
        merged_modules = {**(existing.get("modules") or {}), **modules}
        merged_features = sorted(set((existing.get("features") or []) + list(features)))
        put_tenant(
            {
                **existing,
                "modules": merged_modules,
                "features": merged_features,
            }
        )
    except Exception as exc:
        logger.warning("Could not patch tenant modules: %s", exc)


def _remediate_html(html: str, project: Dict[str, Any], tenant_config: Dict[str, Any]) -> str:
    if not html:
        return html
    project_id = project.get("projectId") or project.get("project_id") or "app"
    live_url = project.get("liveUrl") or f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html"
    try:
        return post_process_production_html(
            html,
            project=project,
            tenant_config=tenant_config or {},
            live_url=live_url,
        )
    except Exception as exc:
        logger.warning("HTML remediation failed: %s", exc)
        return html


def _apply_remediations(
    *,
    issues: List[str],
    project: Dict[str, Any],
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any],
    html: str,
    features: List[str],
    compliance_zone: str,
    scale_profile: str,
    plan_architecture: Optional[Dict[str, Any]],
) -> Tuple[str, Dict[str, Any], List[str]]:
    """Run targeted fixes before re-checking the quality gate."""
    actions: List[str] = []
    categories = _categorize_issues(issues)
    updated_html = html
    updated_tenant = dict(tenant_config or {})

    if categories["modules"] or categories["auth"] or categories["api"]:
        tenant = _refresh_tenant_entitlements(
            project=project,
            ir=ir,
            features=features,
            compliance_zone=compliance_zone,
            scale_profile=scale_profile,
            plan_architecture=plan_architecture,
        )
        if tenant:
            updated_tenant.update(tenant)
            actions.append("tenant_entitlements_refreshed")
            tenant_id = tenant.get("tenantId") or tenant.get("tenant_id") or ""
            if tenant_id and tenant.get("modules"):
                _patch_tenant_modules_from_entitlements(tenant_id, tenant.get("modules") or {}, features)
                actions.append("tenant_modules_patched")

    if categories["auth"]:
        tenant_id = updated_tenant.get("tenantId") or updated_tenant.get("tenant_id") or ""
        if tenant_id:
            cognito = _ensure_cognito_users(
                tenant_id=tenant_id,
                app_name=ir.get("appName", "App"),
                vertical=ir.get("vertical", "default"),
            )
            if cognito.get("provisioned"):
                actions.append(f"cognito_users_provisioned:{cognito.get('provisioned')}")

    if categories["html"]:
        repaired = _remediate_html(html, project, updated_tenant)
        if repaired != html:
            updated_html = repaired
            actions.append("html_post_process_rerun")
        validator_issues, _ = validate_production_html(updated_html)
        if not validator_issues:
            actions.append("html_validator_clean")

    return updated_html, updated_tenant, actions


def _finalize_gate(gate: Dict[str, Any]) -> Dict[str, Any]:
    issues = list(gate.get("issues") or [])
    warnings = list(gate.get("warnings") or [])
    bypasses: List[str] = []
    filtered, warnings, deferred = _filter_whatsapp_blockers(issues, warnings)
    bypasses.extend(deferred)
    filtered, warnings, deferred = _filter_maps_blockers(filtered, warnings)
    bypasses.extend(deferred)
    gate = {**gate, "issues": filtered, "warnings": warnings}
    if bypasses:
        gate.setdefault("bypasses", []).extend(bypasses)
    gate["passed"] = len(filtered) == 0
    return gate


def run_production_qa_cycle(
    *,
    project: Dict[str, Any],
    plan: Dict[str, Any],
    supervisor_plan: Dict[str, Any],
    html: str,
    api_url: str,
    api_key: str,
    artifacts: Dict[str, Any],
    ir: Dict[str, Any],
    tenant_config: Optional[Dict[str, Any]] = None,
    backend_data: Optional[Dict[str, Any]] = None,
    plan_architecture: Optional[Dict[str, Any]] = None,
    live_url: str = "",
) -> Dict[str, Any]:
    """
    Senior QA workflow:
    1. Run automated production quality gate
    2. Apply domain-safe remediations (tenant modules, Cognito, HTML)
    3. QA director agent reviews failures + assigns owner agents
    4. Re-run gate (max 2 cycles)
    """
    features = ir.get("features") or plan.get("features") or project.get("features") or []
    compliance_zone = (ir.get("compliance") or {}).get("zone") or "A"
    scale_profile = ir.get("scaleProfile") or plan.get("scaleProfile") or "SP-100K"

    working_html = html
    working_tenant = dict(tenant_config or {})
    remediation_log: List[str] = []
    qa_reports: List[Dict[str, Any]] = []
    last_gate: Dict[str, Any] = {"passed": False, "issues": ["QA cycle did not run"]}

    for cycle in range(1, _MAX_QA_CYCLES + 1):
        gate = run_quality_gate(
            html=working_html,
            api_url=api_url,
            api_key=api_key,
            artifacts=artifacts,
            ir=ir,
            tenant_config=working_tenant,
            live_url=live_url,
        )
        gate = _finalize_gate(gate)
        gate["cycle"] = cycle
        last_gate = gate

        if gate["passed"]:
            gate["qaDirector"] = {
                "passed": True,
                "cycle": cycle,
                "remediations": remediation_log,
                "reports": qa_reports,
            }
            return gate

        categories = _categorize_issues(gate.get("issues") or [])
        qa_report = run_qa_director_agent(
            project,
            quality_gate=gate,
            categories=categories,
            supervisor_plan=supervisor_plan,
            cycle=cycle,
        )
        qa_reports.append(qa_report)

        working_html, working_tenant, actions = _apply_remediations(
            issues=gate.get("issues") or [],
            project=project,
            ir=ir,
            tenant_config=working_tenant,
            html=working_html,
            features=features,
            compliance_zone=compliance_zone,
            scale_profile=scale_profile,
            plan_architecture=plan_architecture,
        )
        remediation_log.extend(actions)

        if cycle == _MAX_QA_CYCLES:
            break

    last_gate["qaDirector"] = {
        "passed": last_gate.get("passed", False),
        "cycle": _MAX_QA_CYCLES,
        "remediations": remediation_log,
        "reports": qa_reports,
        "assignments": (qa_reports[-1] or {}).get("agentAssignments") if qa_reports else {},
    }
    return last_gate
