"""Provisioned sign-in credentials for tenant owners — surfaced at deploy and in admin shell."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from tenant_runtime.repository import list_entities, put_entity

ROLE_PASSWORDS: Dict[str, str] = {
    "admin": "Admin@123",
    "owner": "Admin@123",
    "trainer": "Trainer@123",
    "staff": "Trainer@123",
    "customer": "Member@123",
}

ROLE_LABELS: Dict[str, str] = {
    "admin": "App owner / admin",
    "trainer": "Staff / trainer",
    "customer": "Customer demo account",
}


def _owner_email_from_project(project: Dict[str, Any]) -> str:
    """Business owner's email — always becomes the provisioned admin account."""
    org = project.get("organization") or {}
    workspace = project.get("workspace") or {}
    preview = project.get("preview") or {}
    biz = (
        project.get("businessConfiguration")
        or preview.get("businessConfiguration")
        or workspace.get("businessConfiguration")
        or {}
    )
    candidates = [
        project.get("verifiedOwnerEmail"),  # from the signed-in platform user, set server-side at deploy
        org.get("email"),
        project.get("ownerEmail"),
        workspace.get("ownerEmail"),
        workspace.get("email"),
        biz.get("email"),
        project.get("userEmail"),
        (project.get("user") or {}).get("email"),
        (project.get("billing") or {}).get("email"),
        (project.get("payment") or {}).get("customerEmail"),
    ]
    for raw in candidates:
        email = str(raw or "").strip().lower()
        if email and "@" in email:
            return email
    return ""


def apply_owner_email_to_seeds(seed_list: List[Dict[str, Any]], owner_email: str) -> List[Dict[str, Any]]:
    email = (owner_email or "").strip().lower()
    if not email:
        return seed_list
    for item in seed_list:
        if item.get("entity_type") == "USER" and (item.get("data") or {}).get("role") in ("admin", "owner"):
            item["data"] = {**item["data"], "email": email}
    return seed_list


def build_provisioned_access(
    seed_list: List[Dict[str, Any]],
    *,
    app_name: str,
    vertical: str,
    owner_email: str = "",
    api_url: str = "",
) -> Dict[str, Any]:
    """Build owner-facing credential pack from seeded users."""
    accounts: List[Dict[str, Any]] = []
    admin_account: Optional[Dict[str, Any]] = None

    for item in seed_list:
        if item.get("entity_type") != "USER":
            continue
        data = item.get("data") or {}
        role = (data.get("role") or "customer").lower()
        if role == "owner":
            role = "admin"
        email = (data.get("email") or "").strip().lower()
        if not email:
            continue
        password = ROLE_PASSWORDS.get(role, "Member@123")
        account = {
            "role": role,
            "roleLabel": ROLE_LABELS.get(role, role.title()),
            "email": email,
            "username": email,
            "password": password,
            "name": data.get("name") or "",
        }
        accounts.append(account)
        if role == "admin" and not admin_account:
            admin_account = account

    owner_norm = (owner_email or "").strip().lower()
    if owner_norm and admin_account:
        admin_account = {**admin_account, "email": owner_norm, "username": owner_norm}
        for i, acct in enumerate(accounts):
            if (acct.get("role") or "").lower() in ("admin", "owner"):
                accounts[i] = {**acct, "email": owner_norm, "username": owner_norm}
                break

    pool = os.environ.get("COGNITO_USER_POOL_ID", "")
    region = os.environ.get("COGNITO_REGION") or os.environ.get("AWS_REGION", "us-east-1")
    sign_in_hint = f"https://{region}.console.aws.amazon.com/cognito" if pool else ""

    return {
        "appName": app_name,
        "vertical": vertical,
        "admin": admin_account or {},
        "accounts": accounts,
        "defaultAdminPassword": ROLE_PASSWORDS["admin"],
        "signInInstructions": (
            "Sign in from your live site using Staff Login. "
            "Use the admin email and default password below, then change your password in Account settings."
        ),
        "apiUrl": api_url,
        "cognitoUserPoolId": pool,
        "cognitoRegion": region,
        "cognitoSignInHint": sign_in_hint,
    }


def persist_provisioned_access(tenant_id: str, access: Dict[str, Any]) -> None:
    put_entity(
        tenant_id,
        "TENANT_META",
        {"provisionedAccess": access, "kind": "provisioned_access"},
        entity_id="provisioned_access",
    )


def get_provisioned_access(tenant_id: str) -> Dict[str, Any]:
    items = list_entities(tenant_id, "TENANT_META", limit=20)
    for item in items:
        if item.get("entity_id") == "provisioned_access" or item.get("kind") == "provisioned_access":
            pack = item.get("provisionedAccess") or {}
            if pack:
                return pack
    return {}
