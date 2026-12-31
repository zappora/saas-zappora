"""Tenant business API — bookings, services, customers, auth, analytics."""

from __future__ import annotations

import hmac
import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import boto3
from botocore.exceptions import ClientError

from tenant_runtime import extended_api
from tenant_runtime import ai_assistant, app_auth, oauth_auth, role_management, vertical_modules
from tenant_runtime.auth_rbac import normalize_role, role_allows
from tenant_runtime.integrations.email_service import EmailProviderUnavailable
from tenant_runtime.plan_gate import check_route_access
from tenant_runtime.repository import get_entity, get_tenant, list_entities, put_entity
from tenant_runtime import reviews as reviews_api
from tenant_runtime.site_design import get_site, update_site

COGNITO_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
COGNITO_CLIENT_ID = os.environ.get("COGNITO_APP_CLIENT_ID", "")
COGNITO_OFF_MESSAGE = "Password sign-in is not enabled for this app. Please continue with Google."


def _production_auth_required() -> bool:
    """When true, Cognito is mandatory — no local SHA-256 auth fallback."""
    flag = os.environ.get("ZAPPORA_PRODUCTION_AUTH", "")
    if flag.lower() in ("1", "true", "yes"):
        return True
    return os.environ.get("SF2_QUALITY_GATE_STRICT", "").lower() in ("1", "true", "yes")


def _cognito_configured() -> bool:
    return bool(COGNITO_POOL_ID and COGNITO_CLIENT_ID)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_actor(tenant_id: str, headers: Dict[str, str]) -> str:
    """Resolve audit actor identity without logging bearer tokens."""
    auth = headers.get("authorization") or headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
        if token.startswith(app_auth.SESSION_PREFIX):
            return (app_auth.session_identity(tenant_id, token) or {}).get("email") or "anonymous"
        if token.startswith("local_"):
            session = _find_local_session(tenant_id, token)
            if session:
                return session.get("email") or session.get("userId") or session.get("role") or "local-user"
        if COGNITO_POOL_ID and app_auth.cognito_enabled():
            try:
                client = boto3.client("cognito-idp")
                response = client.get_user(AccessToken=token)
                attrs = {a["Name"]: a["Value"] for a in response.get("UserAttributes", [])}
                if attrs.get("custom:tenant_id", tenant_id) == tenant_id:
                    return attrs.get("email") or attrs.get("sub") or "cognito-user"
            except ClientError:
                pass
    api_key = headers.get("x-tenant-api-key") or headers.get("X-Tenant-Api-Key", "")
    if api_key:
        return "api-key-admin"
    return "anonymous"


def _validate_tenant_access(
    tenant_id: str,
    headers: Dict[str, str],
    *,
    method: str = "",
    sub_path: str = "",
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    """Validate caller; returns (tenant, error, role)."""
    tenant = get_tenant(tenant_id)
    if not tenant or tenant.get("status") != "live":
        return None, "Tenant not found or not active.", None
    compliance_zone = (tenant.get("compliance") or {}).get("zone") or tenant.get("complianceZone") or "A"
    vertical = tenant.get("vertical") or ""
    api_key = headers.get("x-tenant-api-key") or headers.get("X-Tenant-Api-Key", "")
    auth = headers.get("authorization") or headers.get("Authorization", "")
    if not api_key and not auth:
        if compliance_zone in ("B", "C"):
            from services.compliance_audit import log_event

            log_event(
                tenant_id=tenant_id,
                action=f"{method} /{sub_path}".strip(),
                resource=(sub_path.split("/")[0] if sub_path else "root"),
                actor="anonymous",
                zone=compliance_zone,
                vertical=vertical,
                metadata={"outcome": "denied", "reason": "missing_credentials"},
            )
        return None, "Unauthorized.", None
    if api_key and hmac.compare_digest(api_key, tenant.get("api_key", "")):
        if compliance_zone in ("B", "C"):
            from services.compliance_audit import log_event

            log_event(
                tenant_id=tenant_id,
                action=f"{method} /{sub_path}".strip(),
                resource=(sub_path.split("/")[0] if sub_path else "root"),
                actor="api-key-admin",
                zone=compliance_zone,
                vertical=vertical,
                metadata={"outcome": "allowed"},
            )
        return tenant, None, "admin"
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
        if token.startswith(app_auth.SESSION_PREFIX):
            identity = app_auth.session_identity(tenant_id, token)  # looked up in THIS app only
            if identity:
                if compliance_zone in ("B", "C"):
                    from services.compliance_audit import log_event

                    log_event(
                        tenant_id=tenant_id,
                        action=f"{method} /{sub_path}".strip(),
                        resource=(sub_path.split("/")[0] if sub_path else "root"),
                        actor=identity["email"],
                        zone=compliance_zone,
                        vertical=vertical,
                        metadata={"outcome": "allowed", "role": identity["role"]},
                    )
                return tenant, None, identity["role"]
        if token.startswith("local_"):
            session = _find_local_session(tenant_id, token)
            if session:
                actor = session.get("email") or session.get("userId") or "local-user"
                if compliance_zone in ("B", "C"):
                    from services.compliance_audit import log_event

                    log_event(
                        tenant_id=tenant_id,
                        action=f"{method} /{sub_path}".strip(),
                        resource=(sub_path.split("/")[0] if sub_path else "root"),
                        actor=actor,
                        zone=compliance_zone,
                        vertical=vertical,
                        metadata={"outcome": "allowed", "role": session.get("role", "customer")},
                    )
                return tenant, None, session.get("role", "customer")
            if compliance_zone in ("B", "C"):
                from services.compliance_audit import log_event

                log_event(
                    tenant_id=tenant_id,
                    action=f"{method} /{sub_path}".strip(),
                    resource=(sub_path.split("/")[0] if sub_path else "root"),
                    actor="invalid-session",
                    zone=compliance_zone,
                    vertical=vertical,
                    metadata={"outcome": "denied", "reason": "invalid_local_session"},
                )
            return None, "Unauthorized.", None
        if COGNITO_POOL_ID and app_auth.cognito_enabled() and not token.startswith(app_auth.SESSION_PREFIX):
            role = _cognito_role_from_token(token, tenant_id)
            if role:
                actor = _resolve_actor(tenant_id, headers)
                if compliance_zone in ("B", "C"):
                    from services.compliance_audit import log_event

                    log_event(
                        tenant_id=tenant_id,
                        action=f"{method} /{sub_path}".strip(),
                        resource=(sub_path.split("/")[0] if sub_path else "root"),
                        actor=actor,
                        zone=compliance_zone,
                        vertical=vertical,
                        metadata={"outcome": "allowed", "role": role},
                    )
                return tenant, None, role
    if compliance_zone in ("B", "C"):
        from services.compliance_audit import log_event

        log_event(
            tenant_id=tenant_id,
            action=f"{method} /{sub_path}".strip(),
            resource=(sub_path.split("/")[0] if sub_path else "root"),
            actor=_resolve_actor(tenant_id, headers),
            zone=compliance_zone,
            vertical=vertical,
            metadata={"outcome": "denied", "reason": "auth_failed"},
        )
    return None, "Unauthorized.", None


def _find_local_session(tenant_id: str, token: str) -> Optional[Dict[str, Any]]:
    session = get_entity(tenant_id, f"SESSION#{token}")
    if not session:
        return None
    expires = session.get("expiresAt") or session.get("expires_at")
    if expires:
        try:
            exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
            if exp < datetime.now(timezone.utc):
                return None
        except ValueError:
            pass
    return session


def _issue_local_session(tenant_id: str, user: Dict[str, Any]) -> Tuple[str, str]:
    token = f"local_{secrets.token_hex(24)}"
    role = user.get("role") or "customer"
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    put_entity(
        tenant_id,
        "SESSION",
        {
            "token": token,
            "userId": user.get("entity_id"),
            "email": user.get("email"),
            "role": role,
            "expiresAt": expires_at,
        },
        entity_id=token,
    )
    return token, role


def _cognito_role_from_token(token: str, tenant_id: str) -> Optional[str]:
    from tenant_runtime.cognito_tokens import decode_jwt_payload, fetch_oauth_userinfo, resolve_user_from_cognito_tokens
    from services.cognito_oauth_service import cognito_domain_prefix

    try:
        client = boto3.client("cognito-idp")
        response = client.get_user(AccessToken=token)
        attrs = {a["Name"]: a["Value"] for a in response.get("UserAttributes", [])}
        token_tenant = attrs.get("custom:tenant_id") or tenant_id
        if token_tenant and token_tenant != tenant_id:
            return None
        email = (attrs.get("email") or "").strip().lower()
        resolved = _resolve_role_for_email(tenant_id, email) if email else None
        if resolved:
            return resolved
        return normalize_role(attrs.get("custom:role") or "customer")
    except ClientError:
        pass

    claims = decode_jwt_payload(token)
    email = (claims.get("email") or "").lower()
    if not email:
        domain = cognito_domain_prefix()
        info = fetch_oauth_userinfo(token, domain) if domain else {}
        email = (info.get("email") or "").lower()
        claims = {**claims, **info}
    if email:
        resolved = _resolve_role_for_email(tenant_id, email)
        if resolved:
            return resolved
        custom_role = claims.get("custom:role")
        if custom_role:
            return normalize_role(custom_role)
        profile = resolve_user_from_cognito_tokens(
            access_token=token,
            region=os.environ.get("COGNITO_REGION") or os.environ.get("AWS_REGION", "us-east-1"),
            domain=cognito_domain_prefix(),
        )
        if profile.get("email"):
            return normalize_role(profile.get("role") or "customer")
        return "customer"
    return None


def _verify_cognito_token(token: str, tenant_id: str) -> bool:
    return _cognito_role_from_token(token, tenant_id) is not None


def _local_signin_response(tenant_id: str, email: str, password: str) -> Dict[str, Any]:
    user = _find_local_user(tenant_id, email)
    if not user or user.get("provider") in ("google", "qa"):
        raise ValueError("Invalid email or password.")
    stored_hash = user.get("passwordHash") or ""
    if stored_hash and not hmac.compare_digest(stored_hash, _hash_password(password)):
        raise ValueError("Invalid email or password.")
    token, role = _issue_local_session(tenant_id, user)
    return {
        "email": email,
        "name": user.get("name") or email.split("@")[0],
        "role": role,
        "userId": user.get("entity_id"),
        "token": token,
        "accessToken": token,
        "expiresIn": 28800,
        "mode": "local",
    }


def get_config(tenant_id: str) -> Dict[str, Any]:
    tenant = get_tenant(tenant_id)
    if not tenant:
        raise KeyError("Tenant not found.")
    return {
        "tenantId": tenant_id,
        "appName": tenant.get("app_name"),
        "vertical": tenant.get("vertical"),
        "planId": tenant.get("plan_id"),
        "features": tenant.get("features", []),
        "modules": tenant.get("modules", {}),
        "apiUrl": tenant.get("api_url"),
        "paymentsWebhookUrl": f"{tenant.get('api_url', '').rstrip('/')}/webhooks/razorpay",
        "status": tenant.get("status"),
        "site": get_site(tenant_id),
    }


def list_services(tenant_id: str, *, include_inactive: bool = False) -> List[Dict[str, Any]]:
    items = list_entities(tenant_id, "SERVICE")
    out: List[Dict[str, Any]] = []
    for item in items:
        if not include_inactive and item.get("active") is False:
            continue
        out.append(_public_entity(item))
    return out


def create_service(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Service name is required.")
    entity_id = str(body.get("id") or body.get("entity_id") or "").strip()
    if not entity_id:
        import secrets

        entity_id = f"svc-{secrets.token_hex(4)}"
    payload = {
        "name": name,
        "price": int(body.get("price") or 0),
        "durationMin": int(body.get("durationMin") or body.get("duration") or 30),
        "category": str(body.get("category") or "general"),
        "currency": str(body.get("currency") or "INR"),
        "active": body.get("active", True) is not False,
        "description": str(body.get("description") or ""),
        "imageUrl": str(body.get("imageUrl") or ""),
    }
    item = put_entity(tenant_id, "SERVICE", payload, entity_id=entity_id)
    return _public_entity(item)


def update_service(tenant_id: str, service_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    existing = get_entity(tenant_id, f"SERVICE#{service_id}")
    if not existing:
        raise ValueError(f"Service not found: {service_id}")
    allowed = ("name", "price", "durationMin", "category", "active", "imageUrl", "description")
    if not any(k in body for k in allowed):
        raise ValueError("No service fields to update.")
    payload = {
        k: v
        for k, v in existing.items()
        if k not in ("tenant_id", "entity_sk", "entity_type", "entity_id", "created_at", "updated_at")
    }
    for key in allowed:
        if key in body:
            payload[key] = body[key]
    item = put_entity(tenant_id, "SERVICE", payload, entity_id=service_id)
    return _public_entity(item)


def list_packages(tenant_id: str, *, include_inactive: bool = False) -> List[Dict[str, Any]]:
    items = list_entities(tenant_id, "PACKAGE")
    out: List[Dict[str, Any]] = []
    for item in items:
        if not include_inactive and item.get("active") is False:
            continue
        pub = _public_entity(item)
        entity_id = pub.get("id")
        plan_id = pub.get("planId") or entity_id
        out.append(
            {
                **pub,
                "id": entity_id,
                "planId": plan_id,
                "features": pub.get("features") or [],
                "popular": bool(pub.get("popular")),
            }
        )
    out.sort(key=lambda p: {"starter": 0, "pro": 1, "enterprise": 2}.get(str(p.get("planId") or p.get("id")), 9))
    return out


def update_package(tenant_id: str, package_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    existing = get_entity(tenant_id, f"PACKAGE#{package_id}")
    if not existing:
        for item in list_entities(tenant_id, "PACKAGE", limit=50):
            if item.get("entity_id") == package_id or item.get("planId") == package_id:
                existing = item
                package_id = item.get("entity_id") or package_id
                break
    if not existing:
        raise ValueError(f"Package not found: {package_id}")
    allowed = ("name", "price", "planId", "periodLabel", "features", "popular", "active", "description")
    payload = {
        k: v
        for k, v in existing.items()
        if k not in ("tenant_id", "entity_sk", "entity_type", "entity_id", "created_at", "updated_at")
    }
    for key in allowed:
        if key in body:
            payload[key] = body[key]
    item = put_entity(tenant_id, "PACKAGE", payload, entity_id=package_id)
    pub = _public_entity(item)
    return {**pub, "id": pub.get("planId") or pub.get("id"), "features": pub.get("features") or []}


def list_stylists(tenant_id: str) -> List[Dict[str, Any]]:
    items = list_entities(tenant_id, "STAFF")
    stylists = [_public_entity(item) for item in items if item.get("active", True)]
    if stylists:
        return stylists
    return [
        {
            "id": "staff-default",
            "name": "Any available stylist",
            "specialty": "general",
            "active": True,
        }
    ]


def get_available_slots(
    tenant_id: str,
    date: str,
    stylist_id: str = "",
    service_id: str = "",
) -> List[Dict[str, Any]]:
    """Return 30-minute appointment slots for a calendar day (9:00–19:30 IST)."""
    day_str = (date or _now_iso())[:10]
    try:
        day = datetime.strptime(day_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)

    duration_min = 30
    if service_id:
        for svc in list_entities(tenant_id, "SERVICE", limit=50):
            if svc.get("entity_id") == service_id:
                duration_min = int(svc.get("durationMin") or 30)
                break

    bookings = list_entities(tenant_id, "BOOKING", limit=500)
    booked: set[str] = set()
    for booking in bookings:
        if booking.get("status") == "cancelled":
            continue
        start = str(booking.get("start") or "")
        if not start.startswith(day_str):
            continue
        if stylist_id and booking.get("stylistId") and booking.get("stylistId") != stylist_id:
            continue
        booked.add(start)

    slots: List[Dict[str, Any]] = []
    for hour in range(9, 20):
        for minute in (0, 30):
            if hour == 19 and minute > 0:
                continue
            slot_dt = day.replace(hour=hour, minute=minute)
            iso = slot_dt.isoformat().replace("+00:00", "Z")
            if iso in booked:
                continue
            end_dt = slot_dt + timedelta(minutes=duration_min)
            slots.append(
                {
                    "start": iso,
                    "end": end_dt.isoformat().replace("+00:00", "Z"),
                    "stylistId": stylist_id or "",
                    "serviceId": service_id or "",
                    "available": True,
                }
            )
    return slots[:24]


def _booking_matches_actor(item: Dict[str, Any], actor: str) -> bool:
    """Scope bookings to the signed-in customer (email or display name)."""
    actor_key = (actor or "").strip().lower()
    if not actor_key:
        return False
    data = item if "customer" in item else item
    customer = str(data.get("customer") or "").strip().lower()
    email = str(data.get("email") or data.get("customerEmail") or "").strip().lower()
    if email and email == actor_key:
        return True
    if customer and customer == actor_key:
        return True
    if "@" in actor_key:
        local = actor_key.split("@", 1)[0]
        if local and (local in customer or local in email):
            return True
    return False


def list_bookings(tenant_id: str, *, actor: str = "", role: str = "") -> List[Dict[str, Any]]:
    items = list_entities(tenant_id, "BOOKING")
    entities = [_public_entity(item) for item in items]
    if role and normalize_role(role) == "customer" and actor:
        entities = [b for b in entities if _booking_matches_actor(b, actor)]
    return entities


def create_booking(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    service_name = body.get("serviceName") or body.get("service", "Service")
    customer = body.get("customer") or body.get("customerName", "Walk-in")
    start = body.get("start") or body.get("scheduledAt") or _now_iso()
    amount = int(body.get("amount") or body.get("price") or body.get("deposit") or 0)
    item = put_entity(
        tenant_id,
        "BOOKING",
        {
            "serviceName": service_name,
            "serviceId": body.get("serviceId", ""),
            "stylistId": body.get("stylistId", ""),
            "stylistName": body.get("stylistName", ""),
            "customer": customer,
            "customerEmail": (body.get("customerEmail") or body.get("email") or "").strip().lower(),
            "phone": body.get("phone", ""),
            "start": start,
            "status": body.get("status", "confirmed"),
            "amount": amount,
            "currency": body.get("currency", "INR"),
            "notes": body.get("notes", ""),
            "paymentId": body.get("paymentId", ""),
        },
    )
    return _public_entity(item)


def list_customers(tenant_id: str) -> List[Dict[str, Any]]:
    items = list_entities(tenant_id, "CUSTOMER")
    return [_public_entity(item) for item in items]


def create_customer(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    item = put_entity(
        tenant_id,
        "CUSTOMER",
        {
            "name": body.get("name", "Customer"),
            "email": body.get("email", ""),
            "phone": body.get("phone", ""),
            "tags": body.get("tags", []),
        },
    )
    return _public_entity(item)


def analytics_summary(tenant_id: str) -> Dict[str, Any]:
    bookings = list_entities(tenant_id, "BOOKING", limit=500)
    services = list_entities(tenant_id, "SERVICE", limit=100)
    customers = list_entities(tenant_id, "CUSTOMER", limit=500)
    active_bookings = [b for b in bookings if b.get("status") != "cancelled"]
    revenue = sum(int(b.get("amount") or 0) for b in active_bookings)
    booking_count = len(active_bookings)
    customer_count = len(customers)
    return {
        "bookings": booking_count,
        "services": len(services),
        "customers": customer_count,
        "revenue": revenue,
        "avgBookingValue": round(revenue / booking_count) if booking_count else 0,
        "conversionRate": round(min(100.0, (booking_count / max(customer_count, 1)) * 100), 1),
        "pendingBookings": len([b for b in bookings if b.get("status") == "pending"]),
        "currency": "INR",
        "biEnabled": True,
        "updatedAt": _now_iso(),
    }


def _caller_profile(tenant_id: str, headers: Dict[str, str]) -> Dict[str, Any]:
    auth = headers.get("authorization") or headers.get("Authorization", "")
    email = ""
    user_id = ""
    role = "customer"
    name = ""
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
        if token.startswith(app_auth.SESSION_PREFIX):
            identity = app_auth.session_identity(tenant_id, token)
            if identity:
                email, user_id = identity["email"].lower(), identity["sub"]
                name, role = identity["name"], identity["role"]
        elif token.startswith("local_"):
            session = _find_local_session(tenant_id, token)
            if session:
                email = (session.get("email") or "").lower()
                user_id = session.get("userId") or ""
                role = session.get("role") or role
        elif COGNITO_POOL_ID and app_auth.cognito_enabled():
            role = _cognito_role_from_token(token, tenant_id) or role
            try:
                client = boto3.client("cognito-idp")
                response = client.get_user(AccessToken=token)
                attrs = {a["Name"]: a["Value"] for a in response.get("UserAttributes", [])}
                email = (attrs.get("email") or "").lower()
                name = attrs.get("name") or ""
            except ClientError:
                pass
    if user_id:
        user = get_entity(tenant_id, f"USER#{user_id}")
        if user:
            return {
                "id": user.get("entity_id"),
                "email": user.get("email") or email,
                "name": user.get("name") or name or email.split("@")[0],
                "phone": user.get("phone", ""),
                "avatarUrl": user.get("avatarUrl", ""),
                "role": user.get("role") or role,
                "source": "user",
            }
    if email:
        overlay = get_entity(tenant_id, f"PROFILE#{email.replace('@', '_at_')}")
        if overlay:
            return {
                "id": overlay.get("entity_id"),
                "email": email,
                "name": overlay.get("name") or name or email.split("@")[0],
                "phone": overlay.get("phone", ""),
                "avatarUrl": overlay.get("avatarUrl", ""),
                "role": role,
                "source": "profile",
            }
        return {
            "id": email,
            "email": email,
            "name": name or email.split("@")[0],
            "phone": "",
            "avatarUrl": "",
            "role": role,
            "source": "session",
        }
    raise ValueError("Could not resolve signed-in user.")


def get_profile(tenant_id: str, headers: Dict[str, str]) -> Dict[str, Any]:
    profile = _caller_profile(tenant_id, headers)
    return {"profile": profile}


def update_profile(tenant_id: str, body: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
    current = _caller_profile(tenant_id, headers)
    updates: Dict[str, Any] = {}
    for field in ("name", "phone", "avatarUrl", "email"):
        if field in body and body[field] is not None:
            updates[field] = body[field]
    if "email" in updates:
        updates["email"] = str(updates["email"]).strip().lower()
        if "@" not in updates["email"]:
            raise ValueError("Invalid email address.")
    if not updates:
        raise ValueError("No profile fields to update.")

    if current.get("source") == "user" and current.get("id"):
        user = get_entity(tenant_id, f"USER#{current['id']}")
        if user:
            if user.get("provider") == "google":
                updates.pop("email", None)  # the verified Google address is the identity and the role key
            payload = {
                "email": updates.get("email", user.get("email") or current.get("email")),
                "name": updates.get("name", user.get("name")),
                "phone": updates.get("phone", user.get("phone", "")),
                "avatarUrl": updates.get("avatarUrl", user.get("avatarUrl", "")),
                "role": user.get("role") or current.get("role"),
                "passwordHash": user.get("passwordHash", ""),
            }
            payload.update({k: user[k] for k in ("provider", "status", "lastLoginAt") if k in user})
            item = put_entity(tenant_id, "USER", payload, entity_id=current["id"])
            return {"profile": _public_entity(item), "updated": True}

    email = (updates.get("email") or current.get("email") or body.get("email") or "").lower()
    if not email:
        raise ValueError("email is required to update profile.")
    profile_id = email.replace("@", "_at_")
    item = put_entity(
        tenant_id,
        "PROFILE",
        {
            "email": email,
            "name": updates.get("name", current.get("name")),
            "phone": updates.get("phone", current.get("phone", "")),
            "avatarUrl": updates.get("avatarUrl", current.get("avatarUrl", "")),
            "role": current.get("role", "customer"),
        },
        entity_id=profile_id,
    )
    return {"profile": _public_entity(item), "updated": True}


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def _find_local_user(tenant_id: str, email: str) -> Optional[Dict[str, Any]]:
    email = email.strip().lower()
    for item in list_entities(tenant_id, "USER", limit=50):
        if item.get("provider") in ("google", "qa"):
            continue  # Google members are not seeded accounts; their own row must never decide their role
        if (item.get("email") or "").lower() == email:
            return item
    return None


def _resolve_role_for_email(tenant_id: str, email: str) -> Optional[str]:
    """Map sign-in email to tenant role — owner email always admin."""
    email = (email or "").strip().lower()
    if not email:
        return None
    seeded = _find_local_user(tenant_id, email)
    if seeded and seeded.get("role"):
        return normalize_role(seeded.get("role"))
    try:
        from services.provisioned_access import get_provisioned_access

        access = get_provisioned_access(tenant_id) or {}
        admin = access.get("admin") or {}
        if (admin.get("email") or "").lower() == email:
            return "admin"
        for acct in access.get("accounts") or []:
            if (acct.get("email") or "").lower() == email:
                return normalize_role(acct.get("role") or "customer")
    except Exception:
        pass
    tenant = get_tenant(tenant_id) or {}
    owner = (tenant.get("owner_email") or tenant.get("ownerEmail") or "").strip().lower()
    if owner and owner == email:
        return "admin"
    return None


def _send_email_response(tenant_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """POST /email: provider-side SES refusals are 503, not an unhandled 500."""
    try:
        return 202, extended_api.send_email(tenant_id, body)
    except EmailProviderUnavailable:
        return 503, {"error": "Email provider is temporarily unavailable."}


def signup(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    if not app_auth.cognito_enabled():
        raise ValueError(COGNITO_OFF_MESSAGE)
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    name = body.get("name") or email.split("@")[0]
    role = normalize_role(body.get("role") or "customer")
    if role not in ("customer",):
        role = "customer"
    if not email or not password:
        raise ValueError("email and password are required.")
    if not _cognito_configured():
        if _production_auth_required():
            raise ValueError("Authentication service is not configured for production.")
        user_id = str(uuid.uuid4())
        put_entity(
            tenant_id,
            "USER",
            {"email": email, "name": name, "role": role, "passwordHash": _hash_password(password)},
            entity_id=user_id,
        )
        token = f"local_{secrets.token_hex(16)}"
        put_entity(
            tenant_id,
            "SESSION",
            {"token": token, "userId": user_id, "email": email, "role": role, "expiresAt": (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()},
            entity_id=token,
        )
        return {
            "userId": user_id,
            "email": email,
            "name": name,
            "role": role,
            "token": token,
            "accessToken": token,
            "mode": "local",
            "message": "Account created.",
        }

    client = boto3.client("cognito-idp")
    try:
        response = client.sign_up(
            ClientId=COGNITO_CLIENT_ID,
            Username=email,
            Password=password,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "name", "Value": name},
                {"Name": "custom:tenant_id", "Value": tenant_id},
                {"Name": "custom:role", "Value": role},
            ],
        )
        user_sub = response.get("UserSub")
        try:
            client.admin_confirm_sign_up(UserPoolId=COGNITO_POOL_ID, Username=email)
            client.admin_update_user_attributes(
                UserPoolId=COGNITO_POOL_ID,
                Username=email,
                UserAttributes=[{"Name": "email_verified", "Value": "true"}],
            )
        except ClientError:
            pass
        try:
            auth = client.initiate_auth(
                ClientId=COGNITO_CLIENT_ID,
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
            tokens = auth.get("AuthenticationResult") or {}
            if tokens.get("AccessToken"):
                return {
                    "userSub": user_sub,
                    "email": email,
                    "name": name,
                    "role": role,
                    "accessToken": tokens.get("AccessToken"),
                    "idToken": tokens.get("IdToken"),
                    "refreshToken": tokens.get("RefreshToken"),
                    "expiresIn": tokens.get("ExpiresIn", 3600),
                    "mode": "cognito",
                    "message": "Account created.",
                }
        except ClientError:
            pass
        return {"userSub": user_sub, "email": email, "name": name, "role": role, "mode": "cognito", "message": "Account created. Please sign in."}
    except ClientError as exc:
        raise ValueError(exc.response["Error"].get("Message", "Signup failed.")) from exc


def signin(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    if not app_auth.cognito_enabled():
        raise ValueError(COGNITO_OFF_MESSAGE)
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    if not email or not password:
        raise ValueError("email and password are required.")
    if not _cognito_configured():
        if _production_auth_required():
            raise ValueError("Authentication service is not configured for production.")
        return _local_signin_response(tenant_id, email, password)

    client = boto3.client("cognito-idp")
    try:
        response = client.initiate_auth(
            ClientId=COGNITO_CLIENT_ID,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
        result = response.get("AuthenticationResult", {})
        role = "customer"
        name = email.split("@")[0]
        from tenant_runtime.cognito_tokens import resolve_user_from_cognito_tokens

        profile = resolve_user_from_cognito_tokens(
            access_token=result.get("AccessToken", "") or "",
            id_token=result.get("IdToken", "") or "",
            region=os.environ.get("COGNITO_REGION") or os.environ.get("AWS_REGION", "us-east-1"),
        )
        if profile.get("email"):
            role = profile.get("role") or role
            name = profile.get("name") or name
        resolved = _resolve_role_for_email(tenant_id, email)
        if resolved:
            role = resolved
        seeded = _find_local_user(tenant_id, email)
        if seeded:
            name = seeded.get("name") or name
        return {
            "accessToken": result.get("AccessToken"),
            "idToken": result.get("IdToken"),
            "refreshToken": result.get("RefreshToken"),
            "expiresIn": result.get("ExpiresIn"),
            "email": email,
            "name": name,
            "role": normalize_role(role),
            "mode": "cognito",
        }
    except ClientError as exc:
        if _production_auth_required():
            message = exc.response.get("Error", {}).get("Message", "Invalid email or password.")
            raise ValueError(message) from exc
        try:
            return _local_signin_response(tenant_id, email, password)
        except ValueError:
            raise ValueError("Invalid email or password.") from None


def _public_entity(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item.get("entity_id"),
        "type": item.get("entity_type"),
        "createdAt": item.get("created_at"),
        "updatedAt": item.get("updated_at"),
        **{k: v for k, v in item.items() if k not in ("tenant_id", "entity_sk", "entity_type", "entity_id")},
    }


def _reviews_route(
    tenant_id: str,
    method: str,
    segments: List[str],
    body: Dict[str, Any],
    headers: Dict[str, str],
    caller_role: Optional[str],
    sub_path: str,
) -> Tuple[int, Dict[str, Any]]:
    """GET /reviews (public: published; owner token: all), GET /reviews/mine, POST /reviews, PATCH /reviews/{id}."""
    try:
        if method == "GET" and len(segments) == 1:
            role = caller_role
            if not role and (headers.get("Authorization") or headers.get("authorization")):
                _, _err, role = _validate_tenant_access(tenant_id, headers, method=method, sub_path=sub_path)
            return 200, reviews_api.list_reviews(tenant_id, owner_view=normalize_role(role or "") == "admin")
        if method == "GET" and segments[1:] == ["mine"]:
            return 200, {"bookingIds": reviews_api.booking_ids_reviewed(tenant_id, _resolve_actor(tenant_id, headers))}
        if method == "POST" and len(segments) == 1:
            if normalize_role(caller_role or "") != "customer":
                return 403, {"error": "Only customers can leave reviews."}
            return 201, {"review": reviews_api.create_review(tenant_id, body, _resolve_actor(tenant_id, headers))}
        if method in ("PATCH", "PUT") and len(segments) == 2:
            if normalize_role(caller_role or "") != "admin":
                return 403, {"error": "Owner access required to moderate reviews."}
            return 200, {"review": reviews_api.moderate_review(tenant_id, segments[1], body)}
    except PermissionError as exc:
        return 403, {"error": str(exc)}
    return 405, {"error": "Method not allowed."}


def dispatch_tenant_request(
    tenant_id: str,
    method: str,
    sub_path: str,
    body: Dict[str, Any],
    headers: Dict[str, str],
    query: Optional[Dict[str, str]] = None,
    raw_body: bytes = b"",
) -> Tuple[int, Dict[str, Any]]:
    path = sub_path.strip("/")
    segments = [s for s in path.split("/") if s]

    if segments and segments[0] == "health":
        return 200, {"status": "ok", "tenantId": tenant_id, "timestamp": _now_iso()}

    if not segments and method == "GET":
        return 200, get_config(tenant_id)

    query = query or {}
    public_read = bool(segments) and method == "GET" and (
        segments[0] in ("config", "feed", "services", "packages", "stylists", "slots", "health")
        or segments == ["reviews"]  # published reviews only; /reviews/mine needs a token
    )
    public_booking = segments and segments[0] == "bookings" and method == "POST"
    public_auth = (
        segments
        and segments[0] == "auth"
        and len(segments) > 1
        and segments[1] in ("signup", "signin", "oauth", "google")
        and method in ("GET", "POST")
    )
    public_webhook = (
        segments
        and segments[0] == "webhooks"
        and len(segments) > 1
        and segments[1] == "razorpay"
        and method == "POST"
    )
    if not public_read and not public_booking and not public_auth and not public_webhook:
        tenant, error, caller_role = _validate_tenant_access(tenant_id, headers, method=method, sub_path=sub_path)
        if error:
            return 401, {"error": error}
    else:
        tenant = get_tenant(tenant_id)
        caller_role = None
        if not tenant:
            return 404, {"error": "Tenant not found."}

    resource = segments[0] if segments else ""
    allowed, gate_error = check_route_access(tenant or {}, resource)
    if not allowed:
        return 403, {"error": gate_error, "upgradeRequired": True}

    if caller_role and resource not in ("health", "config", "auth"):
        rbac_ok, rbac_error = role_allows(resource, method, caller_role)
        if not rbac_ok:
            return 403, {"error": rbac_error or "Forbidden.", "requiredRole": "admin"}

    try:
        if resource == "config" and method == "GET":
            return 200, get_config(tenant_id)
        if resource == "feed" and method == "GET":
            from tenant_runtime.feed_service import build_activity_feed

            feed_role = caller_role
            feed_actor = ""
            auth_header = (headers.get("Authorization") or headers.get("authorization") or "").strip()
            if auth_header and not feed_role:
                _, _auth_err, feed_role = _validate_tenant_access(
                    tenant_id, headers, method=method, sub_path=sub_path
                )
            if feed_role:
                feed_actor = _resolve_actor(tenant_id, headers)
            vertical = (tenant or {}).get("vertical") or (tenant or {}).get("business_category") or ""
            return 200, build_activity_feed(
                tenant_id,
                role=feed_role or "",
                actor=feed_actor,
                vertical=str(vertical),
            )
        if resource == "services":
            if method == "GET":
                include_inactive = False
                auth_header = (headers.get("Authorization") or headers.get("authorization") or "").strip()
                if auth_header:
                    _, _auth_err, auth_role = _validate_tenant_access(
                        tenant_id, headers, method=method, sub_path=sub_path
                    )
                    if auth_role and normalize_role(auth_role) in ("admin", "owner", "trainer", "staff"):
                        include_inactive = True
                return 200, {"services": list_services(tenant_id, include_inactive=include_inactive)}
            if method == "POST" and len(segments) == 1:
                if normalize_role(caller_role or "") not in ("admin", "owner", "trainer", "staff"):
                    return 403, {"error": "Admin or staff access required to create services."}
                return 201, create_service(tenant_id, body)
            if method in ("PATCH", "PUT", "POST") and len(segments) > 1:
                if normalize_role(caller_role or "") not in ("admin", "owner", "trainer", "staff"):
                    return 403, {"error": "Admin or staff access required to update services."}
                return 200, update_service(tenant_id, segments[1], body)
        if resource == "packages":
            if method == "GET":
                include_inactive = False
                auth_header = (headers.get("Authorization") or headers.get("authorization") or "").strip()
                if auth_header:
                    _, _auth_err, auth_role = _validate_tenant_access(
                        tenant_id, headers, method=method, sub_path=sub_path
                    )
                    if auth_role and normalize_role(auth_role) in ("admin", "owner", "trainer", "staff"):
                        include_inactive = True
                return 200, {"packages": list_packages(tenant_id, include_inactive=include_inactive)}
            if method in ("PATCH", "PUT") and len(segments) > 1:
                if normalize_role(caller_role or "") not in ("admin", "owner"):
                    return 403, {"error": "Owner access required to update membership plans."}
                return 200, {"package": update_package(tenant_id, segments[1], body)}
        if resource == "stylists" and method == "GET":
            return 200, {"stylists": list_stylists(tenant_id)}
        if resource == "slots" and method == "GET":
            date = segments[1] if len(segments) > 1 else query.get("date") or _now_iso()[:10]
            stylist_id = query.get("stylistId") or (segments[2] if len(segments) > 2 else "")
            service_id = query.get("serviceId") or query.get("service") or ""
            return 200, {
                "date": date[:10],
                "slots": get_available_slots(tenant_id, date, stylist_id, service_id),
            }
        if resource == "bookings":
            if method == "GET":
                actor = ""
                if caller_role and normalize_role(caller_role) == "customer":
                    actor = _resolve_actor(tenant_id, headers)
                return 200, {
                    "bookings": list_bookings(
                        tenant_id,
                        actor=actor,
                        role=caller_role or "",
                    )
                }
            if method == "POST":
                return 201, create_booking(tenant_id, body)
        if resource == "customers":
            if method == "GET":
                return 200, {"customers": list_customers(tenant_id)}
            if method == "POST":
                return 201, create_customer(tenant_id, body)
        if resource == "analytics" and len(segments) > 1 and segments[1] == "summary" and method == "GET":
            return 200, analytics_summary(tenant_id)
        if resource == "profile":
            if method == "GET":
                return 200, get_profile(tenant_id, headers)
            if method in ("PUT", "PATCH", "POST"):
                return 200, update_profile(tenant_id, body, headers)
        if resource == "auth" and len(segments) > 1:
            if segments[1] == "google" and len(segments) == 3 and method == "POST":
                try:
                    if segments[2] == "start":
                        return 200, app_auth.start_google_login(tenant_id, body, headers)
                    if segments[2] == "complete":
                        return 200, app_auth.complete_google_login(tenant_id, body, _resolve_role_for_email)
                    if segments[2] == "redeem":
                        return 200, app_auth.redeem_ticket(tenant_id, body)
                except PermissionError as exc:
                    return 403, {"error": str(exc)}
            if segments[1] == "me" and method == "GET":
                bearer = (headers.get("authorization") or headers.get("Authorization") or "")[7:].strip()
                identity = app_auth.session_identity(tenant_id, bearer)
                if not identity:
                    return 401, {"error": "Unauthorized."}
                return 200, {k: identity[k] for k in ("email", "name", "role", "userRef", "provider")}
            if segments[1] == "logout" and method == "POST":
                bearer = (headers.get("authorization") or headers.get("Authorization") or "")[7:].strip()
                app_auth.logout(tenant_id, bearer)
                return 200, {"success": True}
            if segments[1] == "oauth" and not app_auth.cognito_enabled():
                raise ValueError("Cognito sign-in is not enabled for this app.")
            if segments[1] == "oauth" and len(segments) > 2 and segments[2] == "config" and method == "GET":
                redirect_uri = (query or {}).get("redirectUri") or body.get("redirectUri") or ""
                if not redirect_uri:
                    raise ValueError("redirectUri query parameter is required.")
                return 200, oauth_auth.oauth_public_config(tenant_id, redirect_uri)
            if segments[1] == "oauth" and len(segments) > 2 and segments[2] == "authorize" and method == "POST":
                redirect_uri = body.get("redirectUri") or ""
                provider = body.get("provider") or body.get("identityProvider")
                if not redirect_uri:
                    raise ValueError("redirectUri is required.")
                provider_map = {"google": "Google", "apple": "SignInWithApple"}
                idp = provider_map.get(str(provider or "").lower(), provider)
                state_extra = {
                    "returnUrl": body.get("returnUrl") or "",
                    "apiUrl": body.get("apiUrl") or (tenant or {}).get("apiUrl", ""),
                }
                return 200, {
                    "authorizeUrl": oauth_auth.build_authorize_url(
                        redirect_uri=redirect_uri,
                        tenant_id=tenant_id,
                        provider=idp,
                        state_extra=state_extra,
                    )
                }
            if segments[1] == "oauth" and len(segments) > 2 and segments[2] == "callback" and method == "POST":
                code = body.get("code") or ""
                redirect_uri = body.get("redirectUri") or ""
                if not code or not redirect_uri:
                    raise ValueError("code and redirectUri are required.")
                result = oauth_auth.exchange_authorization_code(code, redirect_uri)
                oauth_auth.ensure_oauth_user_tenant(
                    tenant_id,
                    result.get("email", ""),
                    result.get("name", ""),
                    result.get("role", "customer"),
                    plan_id=(tenant or {}).get("plan_id") or (tenant or {}).get("planId") or "launch",
                )
                seeded = _find_local_user(tenant_id, result.get("email", ""))
                if seeded and seeded.get("role"):
                    result["role"] = normalize_role(seeded.get("role"))
                return 200, result
            if segments[1] == "signup" and method == "POST":
                return 201, signup(tenant_id, body)
            if segments[1] == "signin" and method == "POST":
                return 200, signin(tenant_id, body)
        if resource == "payments":
            if method == "GET":
                if caller_role and normalize_role(caller_role) not in ("admin", "owner"):
                    return 403, {"error": "Admin access required for payment history."}
                return 200, {"payments": extended_api.list_payments(tenant_id)}
            if method == "POST" and len(segments) > 1 and segments[1] == "verify":
                return 200, extended_api.verify_payment(tenant_id, body)
            if method == "POST":
                return 201, extended_api.create_payment_order(tenant_id, body)
        if resource == "webhooks" and len(segments) > 1 and segments[1] == "razorpay" and method == "POST":
            signature = headers.get("x-razorpay-signature") or headers.get("X-Razorpay-Signature", "")
            try:
                result = extended_api.handle_razorpay_webhook(tenant_id, raw_body or b"", signature)
                return 200, result
            except PermissionError as exc:
                return 401, {"error": str(exc)}
        if resource == "email" and method == "POST":
            return _send_email_response(tenant_id, body)
        if resource == "whatsapp" and method == "POST":
            return 202, extended_api.send_whatsapp(tenant_id, body)
        if resource == "inventory":
            if method == "GET":
                return 200, {"inventory": extended_api.list_inventory(tenant_id)}
            if method == "POST":
                return 201, extended_api.upsert_inventory(tenant_id, body)
            if len(segments) > 2 and segments[1] == "adjust" and method == "POST":
                return 200, extended_api.adjust_inventory(tenant_id, segments[2], body)
        if resource == "push":
            if method == "POST" and len(segments) > 1 and segments[1] == "register":
                return 201, extended_api.register_push_device(tenant_id, body)
            if method == "POST":
                return 202, extended_api.send_push(tenant_id, body)
        if resource == "crm":
            if method == "GET" and (len(segments) == 1 or segments[1] == "leads"):
                return 200, {"leads": extended_api.list_crm_leads(tenant_id)}
            if method == "POST" and (len(segments) == 1 or segments[1] == "leads"):
                return 201, extended_api.create_crm_lead(tenant_id, body)
        if resource == "maps" and method == "POST":
            return 200, extended_api.geocode_location(tenant_id, body)
        if resource == "site" and method in ("PATCH", "PUT"):
            if normalize_role(caller_role or "") != "admin":
                return 403, {"error": "Owner access required to edit the website."}
            return 200, {"site": update_site(tenant_id, body)}
        if resource == "reviews":
            return _reviews_route(tenant_id, method, segments, body, headers, caller_role, sub_path)
        if resource == "branding":
            if method == "GET":
                return 200, extended_api.get_branding(tenant_id)
            if method == "PUT" or method == "PATCH" or method == "POST":
                return 200, extended_api.update_branding(tenant_id, body)
        if resource == "media" and len(segments) > 1 and segments[1] == "upload-url" and method == "POST":
            from services.tenant_media_service import create_upload_url

            return 201, create_upload_url(
                tenant_id,
                purpose=body.get("purpose") or "business",
                filename=body.get("filename") or "upload.jpg",
                content_type=body.get("contentType") or body.get("content_type") or "image/jpeg",
            )
        if resource == "admin" and len(segments) > 1 and segments[1] == "provisioned-access" and method == "GET":
            from services.provisioned_access import get_provisioned_access

            return 200, {"provisionedAccess": get_provisioned_access(tenant_id)}
        if resource == "api-keys":
            if method == "GET":
                return 200, {"apiKeys": extended_api.list_api_keys(tenant_id)}
            if method == "POST":
                return 201, extended_api.create_api_key(tenant_id, body)
        if resource == "ai" and method == "POST":
            return 200, ai_assistant.ask(tenant_id, body)
        if resource == "roles":
            if method == "GET":
                return 200, {"team": role_management.list_team(tenant_id)}
            if method == "PATCH" and len(segments) > 1:
                return 200, role_management.update_role(tenant_id, segments[1], body)
        if resource == "cart":
            if method == "GET":
                return 200, vertical_modules.get_cart(tenant_id, query.get("customerId") or body.get("customerId") or "guest")
            if method == "POST" and len(segments) > 1 and segments[1] == "checkout":
                return 201, vertical_modules.checkout_cart(tenant_id, body)
            if method == "POST":
                return 201, vertical_modules.add_to_cart(tenant_id, body)
        if resource == "orders":
            if method == "GET":
                customer_filter = None
                if caller_role and normalize_role(caller_role) == "customer":
                    customer_filter = _resolve_actor(tenant_id, headers)
                return 200, {"orders": vertical_modules.list_orders(tenant_id, customer_id=customer_filter)}
            if method == "POST":
                return 201, vertical_modules.create_order(tenant_id, body)
        if resource == "kitchen" and len(segments) > 1 and method in ("PATCH", "POST"):
            return 200, vertical_modules.update_kitchen_status(tenant_id, segments[1], body)
        if resource == "enrollments":
            if method == "GET":
                return 200, {"enrollments": vertical_modules.list_enrollments(tenant_id)}
            if method == "POST":
                return 201, vertical_modules.create_enrollment(tenant_id, body)
        if resource == "jobs":
            if method == "GET":
                return 200, {"jobs": vertical_modules.list_jobs(tenant_id)}
            if method == "POST" and len(segments) > 2 and segments[1] == "dispatch":
                return 200, vertical_modules.dispatch_job(tenant_id, segments[2], body)
            if method == "POST":
                return 201, vertical_modules.create_job(tenant_id, body)
        if resource == "consent":
            if method == "GET":
                return 200, {"consents": vertical_modules.list_patient_consents(tenant_id)}
            if method == "POST" and len(segments) > 1 and segments[1] == "withdraw":
                return 200, vertical_modules.withdraw_patient_consent(tenant_id, segments[2] if len(segments) > 2 else body.get("consentId", ""), body)
            if method == "POST":
                return 201, vertical_modules.record_patient_consent(tenant_id, body)
        if resource == "patients":
            if method == "GET":
                return 200, {"patients": vertical_modules.list_patients(tenant_id)}
            if method == "POST":
                return 201, vertical_modules.create_patient(tenant_id, body)
        if resource == "encounters":
            if method == "GET":
                patient_id = query.get("patientId") or body.get("patientId")
                return 200, {"encounters": vertical_modules.list_encounters(tenant_id, patient_id)}
            if method == "POST":
                return 201, vertical_modules.create_encounter(tenant_id, body)
        if resource == "baa":
            from compliance.baa import accept_baa, get_baa_status, update_counterparty_status

            if method == "GET":
                return 200, get_baa_status(tenant_id)
            if method == "POST" and len(segments) > 1 and segments[1] == "counterparty":
                return 200, update_counterparty_status(
                    tenant_id,
                    segments[2] if len(segments) > 2 else body.get("counterpartyId", ""),
                    body.get("status", "accepted"),
                    reference=body.get("reference"),
                )
            if method == "POST":
                actor = _resolve_actor(tenant_id, headers)
                return 201, accept_baa(tenant_id, body, actor=actor)
        if resource == "account" and len(segments) > 1 and segments[1] == "delete" and method == "POST":
            return 200, extended_api.delete_user_account(tenant_id, body, headers)
        return 404, {"error": f"No route for {method} /{path}"}
    except KeyError as exc:
        return 404, {"error": str(exc)}
    except ValueError as exc:
        return 400, {"error": str(exc)}
