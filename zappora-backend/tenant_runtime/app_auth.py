"""Google sign-in for generated apps (signup and login are the same click).

Design (docs/AUTH.md, "Generated-app authentication"):
- Cognito is NOT used for app customers. ``cognito_enabled()`` is the switch that keeps the legacy
  Cognito password path available; it stays off by default.
- A login only ever happens inside one app: every row below lives in that app's ``tenant_id`` partition,
  so an admin or customer of app A has no row, session or role in app B.
- Browsers never hold Google or Cognito tokens. They get an opaque ``sess_`` token; only its SHA-256 is stored.

Flow: start (signed state + Google PKCE) -> Google -> zappora.co relay -> complete (verify Google ID token,
upsert member, mint one-time ticket) -> app page redeems ticket with its own browser-held secret -> session.

shortcut: no per-IP rate limit here (API Gateway plan throttling only); add a WAF rate rule on /auth/google/*
before opening Google sign-in to untrusted public traffic.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Set

import boto3
from botocore.exceptions import ClientError
from jose import jwt
from jose.exceptions import JWTError

from tenant_runtime.auth_rbac import normalize_role
from tenant_runtime.repository import consume_entity, get_entity, get_tenant, put_entity

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
DEFAULT_REDIRECT_URI = "https://zappora.co/auth/app-callback.html"

SESSION_PREFIX = "sess_"
STATE_TTL_SECONDS = 600
TICKET_TTL_SECONDS = 60
DEFAULT_SESSION_HOURS = 168  # 7 days; override with APP_AUTH_SESSION_HOURS

_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_PATH_RE = re.compile(r"^/[A-Za-z0-9/_\-.?=&%]{0,199}$")
_SECRET_CACHE: Dict[str, str] = {}
_KEYS_CACHE: Dict[str, Any] = {"at": 0.0, "keys": []}

RoleResolver = Callable[[str, str], Optional[str]]


# --- configuration -------------------------------------------------------------------------------

def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def cognito_enabled() -> bool:
    """Legacy Cognito password/OAuth path for app customers. Off by default (cost); the option stays wired."""
    return _truthy("APP_AUTH_COGNITO_ENABLED")


def _secret(name: str) -> str:
    """Env var first, then Secrets Manager via ``{name}_ARN``. Never logged."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    arn = os.environ.get(f"{name}_ARN", "").strip()
    if not arn:
        return ""
    if arn not in _SECRET_CACHE:
        try:
            _SECRET_CACHE[arn] = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
        except ClientError:
            logger.exception("APP_AUTH_SECRET_UNAVAILABLE name=%s", name)
            return ""
    return _SECRET_CACHE[arn]


def _client_id() -> str:
    return os.environ.get("APP_AUTH_GOOGLE_CLIENT_ID", "").strip()


def _redirect_uri() -> str:
    return os.environ.get("APP_AUTH_REDIRECT_URI", "").strip() or DEFAULT_REDIRECT_URI


def google_enabled() -> bool:
    return bool(_client_id() and _secret("APP_AUTH_GOOGLE_CLIENT_SECRET") and _secret("APP_AUTH_STATE_KEY"))


def _session_seconds() -> int:
    try:
        return max(1, int(float(os.environ.get("APP_AUTH_SESSION_HOURS", DEFAULT_SESSION_HOURS)) * 3600))
    except ValueError:
        return DEFAULT_SESSION_HOURS * 3600


# --- small helpers -------------------------------------------------------------------------------

def _now() -> int:
    return int(time.time())


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _s256(value: str) -> str:
    return _b64(hashlib.sha256(value.encode()).digest())


def _origin(url: str) -> str:
    parsed = urllib.parse.urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return f"https://{parsed.netloc.lower()}"


def allowed_origins(tenant: Dict[str, Any]) -> Set[str]:
    """Where this app may receive a login. Comes from the tenant record, never from the request."""
    urls = [
        tenant.get("live_url"),
        (tenant.get("identity") or {}).get("webUrl"),
        tenant.get("custom_domain"),
    ]
    return {origin for origin in (_origin(str(u)) for u in urls if u) if origin}


def _safe_path(value: Any) -> str:
    path = str(value or "").strip()
    return path if _PATH_RE.match(path) and not path.startswith("//") else ""


def _live_tenant(tenant_id: str) -> Dict[str, Any]:
    tenant = get_tenant(tenant_id)
    if not tenant or tenant.get("status") != "live":
        raise ValueError("App not found or not active.")
    return tenant


def _require_google() -> None:
    if not google_enabled():
        raise ValueError("Google sign-in is not configured.")


# --- signed state --------------------------------------------------------------------------------

def _sign_state(payload: Dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = hmac.new(_secret("APP_AUTH_STATE_KEY").encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def _verify_state(state: Any) -> Dict[str, Any]:
    invalid = ValueError("Invalid or expired sign-in request. Please try again.")
    if not isinstance(state, str) or state.count(".") != 1:
        raise invalid
    body, mac = state.split(".")
    expected = hmac.new(_secret("APP_AUTH_STATE_KEY").encode(), body.encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), expected):
            raise invalid
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise invalid from exc
    if not isinstance(payload, dict) or int(payload.get("e", 0)) < _now():
        raise invalid
    return payload


# --- Google --------------------------------------------------------------------------------------

def _google_keys(force: bool = False) -> List[Dict[str, Any]]:
    if force or not _KEYS_CACHE["keys"] or _now() - _KEYS_CACHE["at"] > 3600:
        with urllib.request.urlopen(GOOGLE_CERTS_URL, timeout=10) as response:  # noqa: S310 - fixed https URL
            _KEYS_CACHE["keys"] = json.loads(response.read().decode()).get("keys", [])
        _KEYS_CACHE["at"] = _now()
    return _KEYS_CACHE["keys"]


def _verify_google_id_token(id_token: str, nonce: str) -> Dict[str, str]:
    unverifiable = ValueError("Google sign-in could not be verified. Please try again.")
    try:
        kid = jwt.get_unverified_header(id_token).get("kid")
        key = next((k for k in _google_keys() if k.get("kid") == kid), None) or next(
            (k for k in _google_keys(force=True) if k.get("kid") == kid), None
        )
        if key is None:
            raise unverifiable
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=_client_id(),
            options={"verify_iss": False, "verify_at_hash": False},
        )
    except (JWTError, urllib.error.URLError) as exc:
        logger.warning("GOOGLE_ID_TOKEN_REJECTED: %s", type(exc).__name__)
        raise unverifiable from exc
    if claims.get("iss") not in GOOGLE_ISSUERS or not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise unverifiable
    if claims.get("email_verified") not in (True, "true"):
        raise ValueError("Your Google email address is not verified.")
    sub, email = str(claims.get("sub") or ""), str(claims.get("email") or "").strip().lower()
    if not sub or not email:
        raise unverifiable
    return {"sub": sub, "email": email, "name": str(claims.get("name") or email.split("@")[0])}


def _google_identity(code: str, verifier: str, nonce: str) -> Dict[str, str]:
    """Exchange the code (server-side, with the client secret) and verify the ID token."""
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _redirect_uri(),
            "client_id": _client_id(),
            "client_secret": _secret("APP_AUTH_GOOGLE_CLIENT_SECRET"),
            "code_verifier": verifier,
        }
    ).encode()
    request = urllib.request.Request(
        GOOGLE_TOKEN_URL, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https URL
            payload = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        logger.warning("GOOGLE_TOKEN_EXCHANGE_FAILED status=%s", exc.code)
        raise ValueError("Google sign-in failed. Please try again.") from exc
    except urllib.error.URLError as exc:
        logger.warning("GOOGLE_UNAVAILABLE: %s", type(exc).__name__)
        raise ValueError("Google is not reachable right now. Please try again shortly.") from exc
    if not payload.get("id_token"):
        raise ValueError("Google sign-in failed. Please try again.")
    return _verify_google_id_token(payload["id_token"], nonce)


# --- members and sessions ------------------------------------------------------------------------

def _upsert_user(tenant_id: str, identity: Dict[str, str], role_for_email: RoleResolver) -> Dict[str, Any]:
    """The member row lives in this app's partition only; ``USER#{google sub}`` is the identity key."""
    sub = identity["sub"]
    existing = get_entity(tenant_id, f"USER#{sub}")
    if existing and (existing.get("status") or "active") != "active":
        raise PermissionError("This account is suspended.")
    resolved = role_for_email(tenant_id, identity["email"])
    role = normalize_role(resolved or (existing or {}).get("role") or "customer")
    skip = ("tenant_id", "entity_sk", "entity_type", "entity_id", "updated_at")
    kept = {k: v for k, v in (existing or {}).items() if k not in skip}
    payload = {
        **kept,
        "email": identity["email"],
        "name": identity["name"],
        "role": role,
        "provider": "google",
        "status": "active",
        "lastLoginAt": _iso(_now()),
    }
    return put_entity(tenant_id, "USER", payload, entity_id=sub)


def member_ref(tenant_id: str, sub: str) -> str:
    """Short display ID for the account badge. Per app and one-way, so it is not the Google id and the
    same person has a different ref in every app."""
    return hashlib.sha256(f"{tenant_id}:{sub}".encode()).hexdigest()[:10].upper()


def _issue_session(tenant_id: str, sub: str, seconds: int) -> str:
    token = f"{SESSION_PREFIX}{secrets.token_urlsafe(32)}"
    expires = _now() + seconds
    put_entity(
        tenant_id,
        "APP_SESSION",
        {"sub": sub, "expiresAt": _iso(expires), "ttl": expires},
        entity_id=_sha256_hex(token),
    )
    return token


def start_google_login(tenant_id: str, body: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, str]:
    """Step 1 (called by the app page). Returns the Google URL; the return origin comes from the tenant record."""
    tenant = _live_tenant(tenant_id)
    _require_google()
    challenge = str(body.get("challenge") or "")
    if not _CHALLENGE_RE.match(challenge):
        raise ValueError("A valid sign-in challenge is required.")
    origin = _origin(headers.get("origin", ""))
    if not origin or origin not in allowed_origins(tenant):
        raise PermissionError("This site is not allowed to start sign-in for this app.")
    nonce, verifier, expires = secrets.token_urlsafe(24), secrets.token_urlsafe(48), _now() + STATE_TTL_SECONDS
    put_entity(
        tenant_id,
        "AUTH_STATE",
        {
            "verifier": verifier,
            "challenge": challenge,
            "origin": origin,
            "returnPath": _safe_path(body.get("returnPath")),
            "ttl": expires,
        },
        entity_id=nonce,
    )
    state = _sign_state({"t": tenant_id, "n": nonce, "e": expires, "a": tenant.get("api_url", "")})
    query = urllib.parse.urlencode(
        {
            "client_id": _client_id(),
            "redirect_uri": _redirect_uri(),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": _s256(verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    return {"authorizeUrl": f"{GOOGLE_AUTH_URL}?{query}"}


def complete_google_login(tenant_id: str, body: Dict[str, Any], role_for_email: RoleResolver) -> Dict[str, str]:
    """Step 2 (called by the zappora.co relay page). Verifies Google, upserts the member, mints a one-time ticket."""
    tenant = _live_tenant(tenant_id)
    _require_google()
    state = _verify_state(body.get("state"))
    code = str(body.get("code") or "")
    if state.get("t") != tenant_id or not code:
        raise ValueError("Invalid or expired sign-in request. Please try again.")
    pending = consume_entity(tenant_id, f"AUTH_STATE#{state.get('n')}")  # single use
    if not pending or int(pending.get("ttl", 0)) < _now() or pending.get("origin") not in allowed_origins(tenant):
        raise ValueError("Sign-in request expired. Please try again.")
    identity = _google_identity(code, str(pending["verifier"]), str(state["n"]))
    user = _upsert_user(tenant_id, identity, role_for_email)
    ticket = secrets.token_urlsafe(32)
    expires = _now() + TICKET_TTL_SECONDS
    put_entity(
        tenant_id,
        "AUTH_TICKET",
        {"sub": user["entity_id"], "challenge": pending["challenge"], "returnPath": pending.get("returnPath", ""), "ttl": expires},
        entity_id=_sha256_hex(ticket),
    )
    logger.info("APP_AUTH_LOGIN tenant=%s role=%s", tenant_id, user.get("role"))
    return {"redirectUrl": f"{pending['origin']}/auth/done/?ticket={ticket}"}


def redeem_ticket(tenant_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Step 3 (called by the app's /auth/done page): the browser proves it started the login."""
    _live_tenant(tenant_id)
    ticket, secret = str(body.get("ticket") or ""), str(body.get("secret") or "")
    denied = PermissionError("Invalid or expired sign-in. Please try again.")
    item = consume_entity(tenant_id, f"AUTH_TICKET#{_sha256_hex(ticket)}") if ticket else None  # burned even on failure
    if not item or int(item.get("ttl", 0)) < _now() or not secret:
        raise denied
    if not hmac.compare_digest(_s256(secret), str(item.get("challenge", ""))):
        raise denied
    user = get_entity(tenant_id, f"USER#{item['sub']}")
    if not user or (user.get("status") or "active") != "active":
        raise denied
    seconds = _session_seconds()
    token = _issue_session(tenant_id, str(item["sub"]), seconds)
    return {
        "accessToken": token,
        "expiresAt": _iso(_now() + seconds),
        "email": user.get("email", ""),
        "name": user.get("name", ""),
        "role": normalize_role(user.get("role") or "customer"),
        "userRef": member_ref(tenant_id, str(item["sub"])),
        "provider": str(user.get("provider") or "google"),
        "returnPath": item.get("returnPath", ""),
    }


def session_identity(tenant_id: str, token: str) -> Optional[Dict[str, str]]:
    """Resolve a ``sess_`` token for THIS app only; the role is read from the member row on every call."""
    if not token.startswith(SESSION_PREFIX):
        return None
    session = get_entity(tenant_id, f"APP_SESSION#{_sha256_hex(token)}")
    if not session or int(session.get("ttl", 0)) < _now():
        return None
    user = get_entity(tenant_id, f"USER#{session['sub']}")
    if not user or (user.get("status") or "active") != "active":
        return None
    return {
        "sub": str(session["sub"]),
        "email": str(user.get("email", "")),
        "name": str(user.get("name", "")),
        "role": normalize_role(user.get("role") or "customer"),
        "userRef": member_ref(tenant_id, str(session["sub"])),
        "provider": str(user.get("provider") or "google"),
    }


def logout(tenant_id: str, token: str) -> None:
    if token.startswith(SESSION_PREFIX):
        consume_entity(tenant_id, f"APP_SESSION#{_sha256_hex(token)}")


@contextmanager
def qa_session(tenant_id: str, role: str = "customer") -> Iterator[str]:
    """Short-lived in-process session for quality gates. No HTTP route exposes this."""
    sub = f"qa-{secrets.token_hex(6)}"
    put_entity(
        tenant_id,
        "USER",
        {"email": f"{sub}@zappora-qa.invalid", "name": "QA", "role": normalize_role(role), "provider": "qa", "status": "active"},
        entity_id=sub,
    )
    token = _issue_session(tenant_id, sub, 900)
    try:
        yield token
    finally:
        consume_entity(tenant_id, f"APP_SESSION#{_sha256_hex(token)}")
        consume_entity(tenant_id, f"USER#{sub}")
