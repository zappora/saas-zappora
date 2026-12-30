"""Provision seeded tenant users into Cognito for production sign-in."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List

import boto3
from botocore.exceptions import ClientError

from tenant_runtime import app_auth

logger = logging.getLogger(__name__)

COGNITO_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")


def _cognito_client():
    return boto3.client("cognito-idp", region_name=os.environ.get("AWS_REGION", "us-east-1"))


def _ensure_user_can_sign_in(client, email: str, password: str) -> None:
    """Idempotent: confirmed, verified email, permanent password, enabled."""
    try:
        client.admin_confirm_sign_up(UserPoolId=COGNITO_POOL_ID, Username=email)
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code not in ("NotAuthorizedException", "InvalidParameterException", "UserNotFoundException"):
            logger.debug("admin_confirm_sign_up %s: %s", email, code)
    try:
        client.admin_update_user_attributes(
            UserPoolId=COGNITO_POOL_ID,
            Username=email,
            UserAttributes=[{"Name": "email_verified", "Value": "true"}],
        )
    except ClientError:
        pass
    try:
        client.admin_enable_user(UserPoolId=COGNITO_POOL_ID, Username=email)
    except ClientError:
        pass
    try:
        client.admin_set_user_password(
            UserPoolId=COGNITO_POOL_ID,
            Username=email,
            Password=password,
            Permanent=True,
        )
    except ClientError:
        pass


def provision_cognito_users(
    tenant_id: str,
    users: List[Dict[str, Any]],
    *,
    default_passwords: Dict[str, str] | None = None,
    plan_id: str = "launch",
) -> Dict[str, Any]:
    """
    Create or update Cognito users for seeded tenant accounts.
    Idempotent — skips users that already exist in the pool.
    """
    if not COGNITO_POOL_ID:
        return {"provisioned": 0, "skipped": len(users), "mode": "local"}
    if not app_auth.cognito_enabled():  # app customers sign in with Google; Cognito is an opt-in option
        return {"provisioned": 0, "skipped": len(users), "mode": "skipped"}

    try:
        from services.cognito_oauth_service import ensure_password_auth_flows

        ensure_password_auth_flows(pool_id=COGNITO_POOL_ID)
    except Exception as exc:
        logger.warning("Cognito password auth flow check failed: %s", exc)

    passwords = default_passwords or {
        "admin": "Admin@123",
        "trainer": "Trainer@123",
        "customer": "Member@123",
    }
    client = _cognito_client()
    provisioned = 0
    skipped = 0
    errors: List[str] = []

    for user in users:
        email = (user.get("email") or "").strip().lower()
        if not email:
            continue
        role = user.get("role") or "customer"
        name = user.get("name") or email.split("@")[0]
        password = user.get("password") or passwords.get(role, passwords.get("customer", "Member@123"))

        try:
            client.admin_get_user(UserPoolId=COGNITO_POOL_ID, Username=email)
            try:
                _ensure_user_can_sign_in(client, email, password)
            except ClientError as pwd_exc:
                errors.append(
                    f"{email}: password sync failed — {pwd_exc.response['Error'].get('Message', 'unknown')}"
                )
            skipped += 1
            continue
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "UserNotFoundException":
                errors.append(f"{email}: {exc.response['Error'].get('Message', 'lookup failed')}")
                continue

        try:
            client.admin_create_user(
                UserPoolId=COGNITO_POOL_ID,
                Username=email,
                MessageAction="SUPPRESS",
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true"},
                    {"Name": "name", "Value": name},
                    {"Name": "custom:tenant_id", "Value": tenant_id},
                    {"Name": "custom:role", "Value": role},
                ],
            )
            _ensure_user_can_sign_in(client, email, password)
            user_plan = user.get("planId") or user.get("plan_id") or plan_id
            try:
                from services.cognito_oauth_service import assign_user_plan_group

                assign_user_plan_group(email, user_plan)
            except Exception:
                pass
            provisioned += 1
        except ClientError as exc:
            errors.append(f"{email}: {exc.response['Error'].get('Message', 'create failed')}")
            logger.warning("Cognito user provision failed for %s: %s", email, exc)

    try:
        from services.cognito_oauth_service import ensure_plan_groups

        ensure_plan_groups()
    except Exception:
        pass

    return {
        "provisioned": provisioned,
        "skipped": skipped,
        "errors": errors,
        "mode": "cognito",
        "poolId": COGNITO_POOL_ID,
        "planId": plan_id,
    }


def cognito_users_ready(cognito: Dict[str, Any] | None) -> bool:
    """True when Cognito seeding succeeded or users already exist in the pool."""
    if not cognito:
        return False
    if cognito.get("errors"):
        return False
    if cognito.get("mode") in ("local", "skipped"):
        return True
    return int(cognito.get("provisioned") or 0) + int(cognito.get("skipped") or 0) > 0


def ensure_cognito_users_for_app(
    tenant_id: str,
    vertical: str,
    app_name: str,
    *,
    owner_email: str = "",
    plan_id: str = "launch",
) -> Dict[str, Any]:
    """Idempotent Cognito sync for a tenant's seeded vertical users."""
    from tenant_runtime.seed_data import seeds_for_vertical

    seeds = seeds_for_vertical(vertical, app_name, owner_email=owner_email)
    return provision_cognito_users(
        tenant_id,
        users_from_seeds(seeds),
        plan_id=plan_id,
    )


def users_from_seeds(seeds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract USER seed records for Cognito provisioning."""
    users: List[Dict[str, Any]] = []
    role_passwords = {"admin": "Admin@123", "trainer": "Trainer@123", "customer": "Member@123"}
    for entity in seeds:
        if entity.get("entity_type") != "USER":
            continue
        data = entity.get("data") or {}
        role = data.get("role") or "customer"
        users.append(
            {
                "email": data.get("email", ""),
                "name": data.get("name", ""),
                "role": role,
                "password": role_passwords.get(role, "Member@123"),
            }
        )
    return users
