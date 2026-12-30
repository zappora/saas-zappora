"""Provision tenant runtime after payment — DynamoDB, API credentials, seed data."""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
from typing import Any, Dict, List, Optional

from sf2.plan_architecture import build_architecture_context, get_plan_architecture, plan_features
from services.plan_entitlements import merge_project_features, resolve_entitlements
from tenant_runtime.cognito_provisioner import (
    ensure_cognito_users_for_app,
    provision_cognito_users,
    users_from_seeds,
)
from tenant_runtime.repository import get_tenant, put_tenant, seed_entities
from services.provisioned_access import (
    build_provisioned_access,
    persist_provisioned_access,
    _owner_email_from_project,
)
from tenant_runtime.seed_data import seeds_for_vertical

logger = logging.getLogger(__name__)


def _api_base_url(plan_id: str = "launch") -> str:
    plan_arch = get_plan_architecture(plan_id)
    base = plan_arch.get("tenantApiBaseUrl", "").rstrip("/")
    if base:
        return base
    explicit = os.environ.get("TENANT_API_BASE_URL", "").rstrip("/")
    if explicit:
        return explicit
    return "https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps"


def _tenant_id_from_project(project: Dict[str, Any], ir: Dict[str, Any]) -> str:
    workspace = project.get("workspace") or {}
    return (
        project.get("user_id")
        or workspace.get("tenantId")
        or workspace.get("workspaceId")
        or ir.get("userId")
        or ir.get("projectId")
        or "tenant_default"
    )


def _unique_tenant_id(tenant_id: str, project_id: str) -> str:
    """Two apps must never share a tenant: the id can come from a business name, so a clash gets a suffix.

    Same id + same project is a redeploy (idempotent). Same id + different project is another app,
    which would otherwise overwrite the first app's owner, API key and data partition.
    """
    try:
        existing = get_tenant(tenant_id)
    except Exception:
        return tenant_id
    owner_project = (existing or {}).get("project_id")
    if not existing or not owner_project or owner_project == project_id:
        return tenant_id
    return f"{tenant_id}-{hashlib.sha256(project_id.encode()).hexdigest()[:8]}"


def _generate_api_key(tenant_id: str, project_id: str) -> str:
    seed = f"{tenant_id}:{project_id}:{secrets.token_hex(8)}"
    return f"zpk_{hashlib.sha256(seed.encode()).hexdigest()[:40]}"


def provision_tenant_runtime(
    project: Dict[str, Any],
    ir: Dict[str, Any],
    *,
    features: List[str],
    compliance_zone: str = "A",
    scale_profile: str = "SP-100K",
    bedrock_backend: Optional[Dict[str, Any]] = None,
    plan_architecture: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Create or update tenant record, seed business data, return live API config.
    Idempotent per tenant_id + project_id.
    """
    project_id = ir.get("projectId", "")
    tenant_id = _unique_tenant_id(_tenant_id_from_project(project, ir), project_id)
    identity = ir.get("identity") or {}
    vertical = ir.get("vertical", "default")
    app_name = ir.get("appName", "App")

    existing = None
    try:
        existing = get_tenant(tenant_id)
    except Exception:
        existing = None
    plan_id = ir.get("planId", "launch")
    plan_arch = plan_architecture or get_plan_architecture(plan_id)
    ui_features = merge_project_features(project, ir.get("features") or features or [])
    entitlements = resolve_entitlements(plan_id, ui_features)
    entitled_features = entitlements["enabledFeatures"]
    modules = _modules_for_features(entitled_features, compliance_zone)

    if existing and existing.get("project_id") == project_id and existing.get("status") == "live":
        merged_modules = {**(existing.get("modules") or {}), **modules}
        merged_features = sorted(set((existing.get("features") or []) + entitled_features))
        if merged_modules != existing.get("modules") or merged_features != existing.get("features"):
            try:
                put_tenant({
                    **existing,
                    "modules": merged_modules,
                    "features": merged_features,
                    "api_modules": entitlements.get("apiModules") or plan_arch.get("apiModules", existing.get("api_modules") or []),
                    "plan_id": plan_id,
                })
            except Exception as exc:
                logger.warning("Could not refresh duplicate tenant modules: %s", exc)
        cognito_result = ensure_cognito_users_for_app(tenant_id, vertical, app_name)
        from services.provisioned_access import get_provisioned_access

        return {
            "tenantId": tenant_id,
            "projectId": project_id,
            "apiUrl": existing.get("api_url", ""),
            "apiKey": existing.get("api_key", ""),
            "status": "live",
            "duplicate": True,
            "cognitoUsers": cognito_result,
            "modules": merged_modules,
            "features": merged_features,
            "planId": plan_id,
            "vertical": vertical,
            "apiModules": list(entitlements.get("apiModules") or plan_arch.get("apiModules", [])),
            "provisionedAccess": get_provisioned_access(tenant_id),
        }
    api_key = _generate_api_key(tenant_id, project_id)
    api_url = f"{_api_base_url(plan_id)}/{tenant_id}"

    owner_email = _owner_email_from_project(project)
    tenant_record = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "app_name": app_name,
        "vertical": vertical,
        "plan_id": plan_id,
        "owner_email": owner_email or "",
        "features": entitled_features,
        "api_modules": list(entitlements.get("apiModules") or plan_arch.get("apiModules", [])),
        "compliance_zone": compliance_zone,
        "scale_profile": scale_profile,
        "identity": identity,
        "api_url": api_url,
        "api_key": api_key,
        "api_gateway_name": (plan_arch.get("apiGateway") or {}).get("name", ""),
        "api_gateway_base_url": plan_arch.get("tenantApiBaseUrl", ""),
        "hosting_provider": (plan_arch.get("hostingConfig") or {}).get("provider", "amplify"),
        "amplify_app_id": (plan_arch.get("hostingConfig") or {}).get("amplifyAppId", ""),
        "cognito_pool_id": os.environ.get("COGNITO_USER_POOL_ID", ""),
        "cognito_client_id": os.environ.get("COGNITO_APP_CLIENT_ID", ""),
        "modules": modules,
        "architecture": build_architecture_context(plan_id, ir.get("platforms") or []),
        "status": "live",
    }
    seeded = 0
    provisioned_access: Dict[str, Any] = {}
    cognito_result: Dict[str, Any] = {"provisioned": 0, "mode": "skipped"}
    try:
        put_tenant(tenant_record)
        seed_list = seeds_for_vertical(vertical, app_name, owner_email=owner_email)
        if bedrock_backend and bedrock_backend.get("custom") and bedrock_backend.get("data"):
            seed_list = _merge_bedrock_seeds(seed_list, bedrock_backend["data"])
        seeded = seed_entities(tenant_id, seed_list)
        cognito_result = provision_cognito_users(
            tenant_id,
            users_from_seeds(seed_list),
            plan_id=plan_id,
        )
        provisioned_access = build_provisioned_access(
            seed_list,
            app_name=app_name,
            vertical=vertical,
            owner_email=owner_email,
            api_url=api_url,
        )
        persist_provisioned_access(tenant_id, provisioned_access)
    except Exception as exc:
        logger.warning("Tenant persistence degraded (continuing with API config): %s", exc)
        cognito_result = {"provisioned": 0, "errors": [str(exc)]}

    return {
        "tenantId": tenant_id,
        "projectId": project_id,
        "apiUrl": api_url,
        "apiKey": api_key,
        "status": "live",
        "seededEntities": seeded,
        "cognitoUsers": cognito_result,
        "modules": modules,
        "duplicate": False,
        "planId": plan_id,
        "vertical": vertical,
        "features": entitled_features,
        "apiModules": list(entitlements.get("apiModules") or plan_arch.get("apiModules", [])),
        "architecture": tenant_record.get("architecture", {}),
        "apiGatewayName": tenant_record.get("api_gateway_name", ""),
        "provisionedAccess": provisioned_access,
    }


def _modules_for_features(features: List[str], zone: str) -> Dict[str, Any]:
    feature_set = {f.lower() for f in features}
    modules: Dict[str, Any] = {"core": True}
    if "auth" in feature_set:
        modules["auth"] = {"provider": "cognito", "mfa": zone in ("B", "C")}
    if "booking" in feature_set:
        modules["booking"] = True
    if "payments" in feature_set:
        modules["payments"] = {"provider": "razorpay"}
    if "analytics" in feature_set:
        modules["analytics"] = True
    if "crm" in feature_set:
        modules["crm"] = True
    if "inventory" in feature_set:
        modules["inventory"] = True
    if "whatsapp" in feature_set:
        modules["whatsapp"] = True
    if "email" in feature_set:
        modules["email"] = True
    if "push" in feature_set:
        modules["push"] = True
    if "api_access" in feature_set:
        modules["api_access"] = True
    if "white_label" in feature_set:
        modules["white_label"] = True
    if "maps" in feature_set:
        modules["maps"] = True
    if "ai_assistant" in feature_set or "ai" in feature_set:
        modules["ai_assistant"] = True
    if "role_management" in feature_set:
        modules["role_management"] = True
    if "marketing" in feature_set:
        modules["crm"] = True
    return modules


def _merge_bedrock_seeds(base: List[Dict[str, Any]], bedrock_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Merge Kiro/Bedrock-generated services and customers into vertical seeds."""
    merged = list(base)
    for svc in bedrock_data.get("services") or []:
        entity_id = svc.get("id") or svc.get("entity_id") or f"svc-{len(merged)}"
        merged.append({
            "entity_type": "SERVICE",
            "entity_id": entity_id,
            "data": {k: v for k, v in svc.items() if k not in ("id", "entity_id")},
        })
    for cust in bedrock_data.get("customers") or []:
        merged.append({
            "entity_type": "CUSTOMER",
            "entity_id": cust.get("id", f"cust-{len(merged)}"),
            "data": cust,
        })
    return merged
