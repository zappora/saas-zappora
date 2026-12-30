"""Per-feature production quality checks — tied to tenant plan entitlements."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Tuple

from tenant_runtime.extended_api import provider_status
from tenant_runtime.integrations import email_service, location_service, razorpay_client, whatsapp_service
from tenant_runtime.plan_gate import tenant_allowed_modules


def _strict_mode() -> bool:
    return os.environ.get("SF2_QUALITY_GATE_STRICT", "false").lower() in ("1", "true", "yes")


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str] | None = None) -> Tuple[int, Dict[str, Any]]:
    import urllib.error
    import urllib.request

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"error": str(exc)}
        return exc.code, body


def _get_json(url: str, headers: Dict[str, str] | None = None) -> Tuple[int, Dict[str, Any]]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"error": str(exc)}
        return exc.code, body


def _tenant_features(ir: Dict[str, Any], tenant_config: Dict[str, Any] | None = None) -> List[str]:
    """Prefer provisioned tenant features — avoids QA testing unpaid add-ons."""
    if tenant_config and tenant_config.get("features"):
        features = tenant_config.get("features") or []
    else:
        features = ir.get("features") or []
    return [str(f).lower() for f in features]


def _module_enabled(tenant: Dict[str, Any], module: str) -> bool:
    return module in tenant_allowed_modules(tenant)


def _admin_slug(app_name: str) -> str:
    return "".join(c for c in (app_name or "app").lower() if c.isalnum())[:16] or "app"


def _obtain_admin_bearer_token(api_url: str, *, app_name: str) -> str:
    """Sign in as the provisioned admin user for RBAC-protected smoke tests."""
    if not api_url or not api_url.startswith("http"):
        return ""
    import urllib.error
    import urllib.request

    slug = _admin_slug(app_name)
    payload = json.dumps({"email": f"admin@{slug}.in", "password": "Admin@123"}).encode("utf-8")
    req = urllib.request.Request(
        f"{api_url.rstrip('/')}/auth/signin",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return str(body.get("accessToken") or body.get("token") or "")
    except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError):
        return ""


def _request_headers(api_key: str, bearer_token: str = "") -> Dict[str, str]:
    headers = {"Accept": "application/json"}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    if api_key:
        headers["X-Tenant-Api-Key"] = api_key
    return headers


def validate_payments_feature(
    api_url: str,
    api_key: str,
    *,
    tenant: Dict[str, Any],
) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "payments"):
        return issues, warnings

    if not razorpay_client.is_configured() and not razorpay_client.is_test_mode():
        msg = "Payments feature enabled but Razorpay is not configured"
        (issues if _strict_mode() else warnings).append(msg)
        return issues, warnings

    if razorpay_client.is_test_mode() and not razorpay_client.is_configured():
        warnings.append(
            "Razorpay test mode using mock orders — set RAZORPAY_KEY_ID + RAZORPAY_KEY_SECRET on Lambda"
        )

    base = api_url.rstrip("/")
    status, body = _post_json(
        f"{base}/payments",
        {"amount": 100, "currency": "INR", "notes": {"qualityGate": "true"}},
        headers={"X-Tenant-Api-Key": api_key} if api_key else {},
    )
    if status not in (200, 201):
        issues.append(f"Payments order creation failed: HTTP {status} — {body.get('error', body)}")
        return issues, warnings

    order_id = body.get("orderId") or body.get("id") or ""
    if not re.match(r"^order_(test_)?[A-Za-z0-9]+$", str(order_id)):
        issues.append(f"Payments did not return a valid Razorpay order id (got {order_id!r})")
    key_id = body.get("keyId") or ""
    if key_id.startswith("rzp_live_"):
        issues.append("Live Razorpay key detected — dev environment requires test mode only")
    if body.get("mode") != "test" and razorpay_client.is_test_mode():
        warnings.append("Expected payments mode=test in dev environment")
    if body.get("mock"):
        msg = "Payments returned mock order — configure RAZORPAY_KEY_SECRET for real orders"
        if _strict_mode():
            issues.append(msg)
        else:
            warnings.append(msg)

    bad_status, bad_body = _post_json(
        f"{base}/payments/verify",
        {"orderId": order_id or "order_bad", "paymentId": "pay_bad", "signature": "invalid"},
        headers={"X-Tenant-Api-Key": api_key} if api_key else {},
    )
    if bad_status == 200 and bad_body.get("verified"):
        issues.append("Payments verify accepts invalid signatures")
    elif bad_status not in (400, 401, 403):
        warnings.append(f"Payments verify unexpected status for bad signature: HTTP {bad_status}")

    return issues, warnings


def validate_email_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "email"):
        return issues, warnings
    if not email_service.is_configured():
        (issues if _strict_mode() else warnings).append("Email feature enabled but SES_FROM_EMAIL is not configured")
        return issues, warnings

    # SES mailbox simulator: accepted in sandbox, no real inbox, no reputation impact.
    qa_recipient = os.environ.get("SF2_QA_EMAIL_TO", "success@simulator.amazonses.com")
    status, body = _post_json(
        f"{api_url.rstrip('/')}/email",
        {"to": qa_recipient, "subject": "SF2 quality gate", "body": "Provider smoke test"},
        headers={"X-Tenant-Api-Key": api_key} if api_key else {},
    )
    if status not in (200, 202):
        issues.append(f"Email send failed: HTTP {status} — {body.get('error', body)}")
    elif body.get("status") not in ("sent", "queued"):
        warnings.append(f"Email returned unexpected status: {body.get('status')}")
    return issues, warnings


def validate_whatsapp_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "whatsapp"):
        return issues, warnings
    if not whatsapp_service.is_configured():
        bypass = os.environ.get("SF2_BYPASS_WHATSAPP_GATE", "false").lower() in ("1", "true", "yes")
        msg = "WhatsApp feature enabled but WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID not configured"
        if bypass:
            warnings.append(f"[deferred bypass] {msg}")
            return issues, warnings
        (issues if _strict_mode() else warnings).append(msg)
        return issues, warnings
    if _strict_mode():
        test_phone = os.environ.get("WHATSAPP_QUALITY_GATE_PHONE", "")
        if test_phone:
            status, body = _post_json(
                f"{api_url.rstrip('/')}/whatsapp",
                {"to": test_phone, "message": "Zappora SF2 quality gate smoke test"},
                headers={"X-Tenant-Api-Key": api_key} if api_key else {},
            )
            if status not in (200, 202):
                issues.append(f"WhatsApp send failed: HTTP {status} — {body.get('error', body)}")
            elif body.get("status") not in ("sent", "queued", "accepted"):
                issues.append(f"WhatsApp returned unexpected status: {body.get('status')}")
        else:
            warnings.append("WhatsApp configured — set WHATSAPP_QUALITY_GATE_PHONE for live send proof in strict mode")
    else:
        warnings.append("WhatsApp provider configured — live send skipped (non-strict mode)")
    return issues, warnings


def validate_maps_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "maps"):
        return issues, warnings
    if not location_service.is_configured():
        (issues if _strict_mode() else warnings).append(
            "Maps feature enabled but AMAZON_LOCATION_PLACE_INDEX is not configured"
        )
        return issues, warnings

    status, body = _post_json(
        f"{api_url.rstrip('/')}/maps",
        {"address": "Indiranagar, Bengaluru, India"},
        headers={"X-Tenant-Api-Key": api_key} if api_key else {},
    )
    if status != 200:
        issues.append(f"Maps geocode failed: HTTP {status} — {body.get('error', body)}")
    elif not body.get("resolved") and body.get("lat") is None:
        warnings.append("Maps geocode returned no coordinates for test address")
    return issues, warnings


def validate_crm_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "crm"):
        return issues, warnings

    headers = {"X-Tenant-Api-Key": api_key} if api_key else {}
    create_status, create_body = _post_json(
        f"{api_url.rstrip('/')}/crm/leads",
        {"name": "Quality Gate Lead", "email": "lead@quality.test", "phone": "+919999999999"},
        headers=headers,
    )
    if create_status not in (200, 201):
        issues.append(f"CRM lead create failed: HTTP {create_status}")
        return issues, warnings

    list_status, list_body = _get_json(f"{api_url.rstrip('/')}/crm/leads", headers=headers)
    if list_status != 200:
        issues.append(f"CRM lead list failed: HTTP {list_status}")
    elif not list_body.get("leads"):
        warnings.append("CRM list returned empty leads after create")
    return issues, warnings


def validate_inventory_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "inventory"):
        return issues, warnings
    headers = {"X-Tenant-Api-Key": api_key} if api_key else {}
    status, body = _post_json(
        f"{api_url.rstrip('/')}/inventory",
        {"sku": "qg-sku", "name": "Quality Gate Item", "quantity": 5},
        headers=headers,
    )
    if status not in (200, 201):
        detail = body.get("error") or body.get("message") or body
        issues.append(f"Inventory upsert failed: HTTP {status} — {detail}")
        return issues, warnings
    list_status, list_body = _get_json(f"{api_url.rstrip('/')}/inventory", headers=headers)
    if list_status != 200 or not list_body.get("inventory"):
        issues.append("Inventory list empty after upsert")
    return issues, warnings


def validate_push_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "push"):
        return issues, warnings
    headers = {"X-Tenant-Api-Key": api_key} if api_key else {}
    status, body = _post_json(
        f"{api_url.rstrip('/')}/push/register",
        {"deviceToken": "qg-device-token", "platform": "android"},
        headers=headers,
    )
    if status not in (200, 201):
        issues.append(f"Push device register failed: HTTP {status} — {body.get('error', body)}")
        return issues, warnings
    send_status, send_body = _post_json(
        f"{api_url.rstrip('/')}/push/send",
        {"title": "Quality Gate", "body": "Push smoke test", "target": "registered"},
        headers=headers,
    )
    if send_status not in (200, 202):
        issues.append(f"Push send failed: HTTP {send_status}")
    elif _strict_mode() and send_body.get("status") not in ("sent", "queued"):
        if send_body.get("status") == "failed":
            issues.append("Push send failed in strict mode")
        elif send_body.get("status") == "skipped":
            warnings.append("Push send skipped — configure SNS_PUSH_TOPIC_ARN for Scale push")
    return issues, warnings


def validate_ai_feature(
    api_url: str,
    api_key: str,
    *,
    tenant: Dict[str, Any],
    bearer_token: str = "",
    app_name: str = "App",
) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "ai_assistant"):
        return issues, warnings
    token = bearer_token or _obtain_admin_bearer_token(api_url, app_name=app_name)
    headers = _request_headers(api_key, token)
    status, body = _post_json(
        f"{api_url.rstrip('/')}/ai",
        {"message": "What services do you offer?"},
        headers=headers,
    )
    if status != 200 or not body.get("answer"):
        issues.append(f"AI assistant failed: HTTP {status}")
    return issues, warnings


def validate_roles_feature(
    api_url: str,
    api_key: str,
    *,
    tenant: Dict[str, Any],
    bearer_token: str = "",
    app_name: str = "App",
) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "role_management"):
        return issues, warnings
    token = bearer_token or _obtain_admin_bearer_token(api_url, app_name=app_name)
    headers = _request_headers(api_key, token)
    status, body = _get_json(f"{api_url.rstrip('/')}/roles", headers=headers)
    if status != 200 or not isinstance(body.get("team"), list):
        issues.append(f"Role management list failed: HTTP {status}")
    return issues, warnings


def validate_booking_feature(api_url: str, api_key: str, *, tenant: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not _module_enabled(tenant, "booking"):
        return issues, warnings

    base = api_url.rstrip("/")
    svc_status, svc_body = _get_json(f"{base}/services")
    if svc_status != 200:
        issues.append(f"Booking prerequisite /services failed: HTTP {svc_status}")
        return issues, warnings
    if not svc_body.get("services"):
        warnings.append("Booking enabled but no services seeded")

    book_status, book_body = _post_json(
        f"{base}/bookings",
        {"serviceName": "Quality Gate Service", "customer": "Gate Test", "amount": 100, "status": "pending"},
    )
    if book_status not in (200, 201):
        issues.append(f"Public booking create failed: HTTP {book_status} — {book_body.get('error', book_body)}")
    return issues, warnings


def _plan_id(tenant: Dict[str, Any]) -> str:
    return str(tenant.get("plan_id") or tenant.get("planId") or "launch").lower()


def validate_plan_tier_production_defaults(
    *,
    tenant: Dict[str, Any],
    features: List[str],
) -> Tuple[List[str], List[str]]:
    """Phase C — Growth/Scale deploys must not ship with stub integrations when features are entitled."""
    issues: List[str] = []
    warnings: List[str] = []
    plan = _plan_id(tenant)
    if plan not in ("growth", "scale", "growth_monthly", "scale_monthly"):
        return issues, warnings

    if "email" in features and not email_service.is_configured():
        msg = f"Plan {plan}: email feature requires SES_FROM_EMAIL on platform Lambda"
        (issues if _strict_mode() else warnings).append(msg)

    if "whatsapp" in features and not whatsapp_service.is_configured():
        msg = f"Plan {plan}: WhatsApp feature requires WHATSAPP_ACCESS_TOKEN + WHATSAPP_PHONE_NUMBER_ID"
        bypass = os.environ.get("SF2_BYPASS_WHATSAPP_GATE", "false").lower() in ("1", "true", "yes")
        if bypass:
            warnings.append(f"[deferred bypass] {msg}")
        elif _strict_mode():
            issues.append(msg)
        else:
            warnings.append(msg)

    if "payments" in features and razorpay_client.is_test_mode():
        require_live = os.environ.get("SF2_REQUIRE_LIVE_RAZORPAY", "").lower() in ("1", "true", "yes")
        msg = f"Plan {plan}: payments on Growth/Scale should use RAZORPAY_MODE=live for production tenants"
        if require_live and _strict_mode():
            issues.append(msg)
        else:
            warnings.append(msg)

    return issues, warnings


def validate_tenant_features(
    api_url: str,
    api_key: str,
    *,
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any] | None = None,
) -> Tuple[List[str], List[str], Dict[str, Any]]:
    """Run smoke tests for every entitled tenant feature."""
    issues: List[str] = []
    warnings: List[str] = []
    features = _tenant_features(ir, tenant_config)

    tenant: Dict[str, Any] = {
        "features": features,
        "api_modules": ir.get("apiModules") or (tenant_config or {}).get("apiModules") or [],
        "modules": (tenant_config or {}).get("modules") or {},
        "plan_id": ir.get("planId") or (tenant_config or {}).get("planId") or "launch",
    }

    checks: Dict[str, Any] = {"providers": provider_status(), "features": features, "modules": {}}
    app_name = str(ir.get("appName") or (tenant_config or {}).get("appName") or "App")
    from contextlib import ExitStack

    from tenant_runtime import app_auth

    stack = ExitStack()  # closed before returning so the in-process QA session is removed
    tenant_id = (tenant_config or {}).get("tenantId") or ""
    if not app_auth.cognito_enabled() and tenant_id:
        bearer_token = stack.enter_context(app_auth.qa_session(tenant_id, "admin"))
    else:
        bearer_token = _obtain_admin_bearer_token(api_url, app_name=app_name)

    tier_issues, tier_warnings = validate_plan_tier_production_defaults(tenant=tenant, features=features)
    issues.extend(tier_issues)
    warnings.extend(tier_warnings)
    checks["planTier"] = "passed" if not tier_issues else "failed"

    validators = [
        ("payments", validate_payments_feature),
        ("email", validate_email_feature),
        ("whatsapp", validate_whatsapp_feature),
        ("maps", validate_maps_feature),
        ("crm", validate_crm_feature),
        ("booking", validate_booking_feature),
        ("inventory", validate_inventory_feature),
        ("push", validate_push_feature),
        ("ai_assistant", validate_ai_feature),
        ("role_management", validate_roles_feature),
    ]
    for name, validator in validators:
        if name not in features and not _module_enabled(tenant, name):
            checks["modules"][name] = "skipped"
            continue
        extra_kwargs: Dict[str, Any] = {}
        if name in ("ai_assistant", "role_management"):
            extra_kwargs = {"bearer_token": bearer_token, "app_name": app_name}
        feat_issues, feat_warnings = validator(api_url, api_key, tenant=tenant, **extra_kwargs)
        checks["modules"][name] = "passed" if not feat_issues else "failed"
        issues.extend(feat_issues)
        warnings.extend(feat_warnings)

    stack.close()
    return issues, warnings, checks
