"""Production E2E readiness — tenant app auth, CORS, OAuth, and live shell config."""

from __future__ import annotations

import json
import re
import secrets
from datetime import date
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse


def _origin(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _live_html_fetch_url(live_url: str) -> str:
    """CloudFront /live/{id} URLs must request index.html explicitly."""
    u = (live_url or "").strip().rstrip("/")
    if not u:
        return u
    lower = u.lower()
    if "cloudfront.net/live/" in lower and not lower.endswith(".html"):
        return f"{u}/index.html"
    return live_url


def validate_tenant_cors(api_url: str, live_url: str) -> Tuple[List[str], List[str]]:
    """OPTIONS preflight from the tenant Amplify origin must succeed (browser auth depends on this)."""
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url or not live_url:
        return issues, warnings
    origin = _origin(live_url)
    if not origin:
        warnings.append("Live URL origin could not be parsed for CORS check")
        return issues, warnings
    signin_url = api_url.rstrip("/") + "/auth/signin"
    req = urllib.request.Request(
        signin_url,
        method="OPTIONS",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            allow_origin = resp.headers.get("Access-Control-Allow-Origin", "")
            if resp.status not in (200, 204):
                issues.append(f"Tenant API CORS preflight returned HTTP {resp.status}")
            elif allow_origin not in ("*", origin):
                issues.append(
                    f"Tenant API CORS blocks Amplify origin ({origin}); got Allow-Origin={allow_origin or 'missing'}"
                )
    except urllib.error.HTTPError as exc:
        allow_origin = exc.headers.get("Access-Control-Allow-Origin", "") if exc.headers else ""
        if allow_origin not in ("*", origin):
            issues.append(
                f"Tenant API CORS preflight failed (HTTP {exc.code}) for origin {origin} — login will show NetworkError"
            )
    except Exception as exc:
        issues.append(f"Tenant API CORS preflight failed: {exc}")
    return issues, warnings


_NEXT_SCRIPT_RE = re.compile(r'<script[^>]+src="(/_next/static/[^"]+\.js)"', re.IGNORECASE)


def _is_prebuilt_shell(html: str) -> bool:
    """Prebuilt tenant-web shell (services/nextjs_deploy_service.py) reads /config.json instead of an inline blob."""
    return "__ZAPPORA_PRODUCTION_CONFIG__" not in html and bool(_NEXT_SCRIPT_RE.search(html))


def _validate_prebuilt_shell_config(live_url: str, tenant_config: Dict[str, Any] | None) -> Tuple[List[str], List[str]]:
    """The shell's /config.json must carry the API origin and Cognito OAuth settings (tenant-web/lib/config.ts)."""
    issues: List[str] = []
    config_url = _origin(live_url) + "/config.json"
    try:
        with urllib.request.urlopen(config_url, timeout=12) as resp:
            config = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return [f"Live app /config.json could not be loaded — auth shell cannot initialize: {exc}"], []
    if not isinstance(config, dict):
        return ["Live app /config.json is not a JSON object — auth shell cannot initialize"], []
    auth = config.get("auth") if isinstance(config.get("auth"), dict) else {}
    if not (config.get("apiUrl") or (tenant_config or {}).get("apiUrl")):
        issues.append("Live app /config.json missing apiUrl")
    expected_tenant = (tenant_config or {}).get("tenantId")
    if expected_tenant and config.get("tenantId") != expected_tenant:
        issues.append(f"Live app /config.json tenantId {config.get('tenantId')!r} does not match {expected_tenant!r}")
    if "google" not in (auth.get("providers") or []):
        issues.append("Live app /config.json does not enable Google sign-in")
    return issues, []


def validate_live_production_shell(live_url: str, tenant_config: Dict[str, Any] | None = None) -> Tuple[List[str], List[str]]:
    """Live Amplify HTML must inject production runtime config for auth."""
    issues: List[str] = []
    warnings: List[str] = []
    if not live_url or not live_url.startswith("http"):
        return issues, warnings
    fetch_url = _live_html_fetch_url(live_url)
    try:
        with urllib.request.urlopen(fetch_url, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        issues.append(f"Could not load live app HTML for auth shell check: {exc}")
        return issues, warnings

    if _is_prebuilt_shell(html):
        return _validate_prebuilt_shell_config(live_url, tenant_config)

    if "__ZAPPORA_PRODUCTION_CONFIG__" not in html:
        issues.append("Live app missing __ZAPPORA_PRODUCTION_CONFIG__ — auth shell cannot initialize")
        return issues, warnings

    match = re.search(r"__ZAPPORA_PRODUCTION_CONFIG__\s*=\s*(\{.*?\});", html)
    if not match:
        warnings.append("Production config blob present but could not be parsed from live HTML")
        return issues, warnings
    try:
        injected = json.loads(match.group(1))
    except json.JSONDecodeError:
        warnings.append("Production config JSON in live HTML is malformed")
        return issues, warnings

    api_url = injected.get("apiUrl") or (tenant_config or {}).get("apiUrl") or ""
    if not api_url:
        issues.append("Live app production config missing apiUrl")
    try:
        from services.web_deploy_service import PRODUCTION_RUNTIME_VERSION

        if PRODUCTION_RUNTIME_VERSION not in html:
            issues.append(
                f"Live app runtime loader version mismatch — expected {PRODUCTION_RUNTIME_VERSION} in HTML"
            )
    except Exception:
        pass

    if not injected.get("cognitoClientId"):
        issues.append("Live app production config missing cognitoClientId — OAuth disabled")
    if not injected.get("cognitoDomain"):
        issues.append("Live app production config missing cognitoDomain — OAuth disabled")
    oauth_providers = injected.get("oauthProviders") or []
    if not oauth_providers:
        issues.append("Live app production config missing oauthProviders — Google/Apple sign-in buttons hidden")
    if injected.get("adminOnboarding", {}).get("email"):
        warnings.append(f"Provisioned admin: {injected['adminOnboarding']['email']}")
    return issues, warnings


def validate_oauth_authorize(api_url: str, live_url: str) -> Tuple[List[str], List[str]]:
    """OAuth authorize endpoint must return a Cognito hosted UI URL."""
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url or not live_url:
        return issues, warnings
    payload = json.dumps(
        {
            "provider": "google",
            "redirectUri": "https://zappora.co/auth/tenant-oauth-callback.html",
            "returnUrl": live_url,
            "apiUrl": api_url,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        api_url.rstrip("/") + "/auth/oauth/authorize",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            authorize_url = body.get("authorizeUrl") or ""
            if not authorize_url.startswith("http"):
                issues.append("OAuth authorize did not return authorizeUrl")
            elif "amazoncognito.com" not in authorize_url:
                issues.append("OAuth authorizeUrl is not a Cognito hosted UI URL")
    except Exception as exc:
        issues.append(f"OAuth authorize smoke test failed: {exc}")
    return issues, warnings


def _json_request(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = {"error": raw or str(exc)}
        return exc.code, body


_LOADER_SRC_RE = re.compile(r'<script[^>]+src="([^"]*production-runtime-loader\.js[^"]*)"', re.IGNORECASE)
_SCRIPT_SRC_CSP_RE = re.compile(r"script-src\s+([^;\"]+)", re.IGNORECASE)


def _csp_allows(csp_sources: str, url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    for source in csp_sources.split():
        src_host = (urlparse(source).hostname or "").lower() if "://" in source else ""
        if not src_host:
            continue
        if src_host.startswith("*.") and host.endswith(src_host[1:]):
            return True
        if host == src_host:
            return True
    return False


def _http_status(url: str, timeout: int = 12) -> int:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return 0


def validate_live_runtime_reachable(live_url: str) -> Tuple[List[str], List[str]]:
    """The live page's runtime loader (and the bridge it loads) must return 200 from a CSP-allowed host.

    Without this, login/signup/booking/dashboard silently do nothing in the browser.
    """
    issues: List[str] = []
    try:
        with urllib.request.urlopen(_live_html_fetch_url(live_url), timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return [f"Live page could not be fetched for runtime check: {exc}"], []
    if _is_prebuilt_shell(html):
        origin = _origin(live_url)
        for src in dict.fromkeys(_NEXT_SCRIPT_RE.findall(html)):
            status = _http_status(origin + src)
            if status != 200:
                issues.append(f"Shell asset {src} returned HTTP {status or 'error'}")
        return issues, []
    match = _LOADER_SRC_RE.search(html)
    if not match:
        return ["Live page does not load production-runtime-loader.js"], []
    loader = match.group(1)
    csp = _SCRIPT_SRC_CSP_RE.search(html)
    if csp and not _csp_allows(csp.group(1), loader):
        issues.append(f"Page CSP script-src blocks runtime host {urlparse(loader).hostname}")
    base = loader.split("/production-runtime-loader.js")[0]
    for url in (loader, f"{base}/production-site-bridge.js", f"{base}/production-app-shell.js"):
        status = _http_status(url)
        if status != 200:
            issues.append(f"Runtime asset {url.split('?')[0]} returned HTTP {status or 'error'}")
    return issues, []


def validate_runtime_assets() -> Tuple[List[str], List[str]]:
    """Layer-2 runtime must include customer-portal UX fixes (badge, forms, shell)."""
    issues: List[str] = []
    warnings: List[str] = []
    try:
        from pathlib import Path

        here = Path(__file__).resolve()
        # Lambda package root (/var/task/frontend, copied by deploy-sf2-distributed.ps1) first, then the repo root.
        root = next((p for p in (here.parents[1], here.parents[2]) if (p / "frontend" / "runtime").is_dir()), here.parents[2])
        bridge = (root / "frontend" / "runtime" / "production-site-bridge.js").read_text(encoding="utf-8")
        shell = (root / "frontend" / "runtime" / "production-app-shell.js").read_text(encoding="utf-8")
        css = (root / "frontend" / "runtime" / "production-shell.css").read_text(encoding="utf-8")
        checks = (
            ("hideDuplicateAccountControls", "integrated auth badge (no duplicate My account)", bridge),
            ("zp-shell-open", "hide marketing badge while portal open", bridge + css),
            ("app-shell__form-grid", "production-grade profile/settings forms", css),
            ("data-wizard-stylist", "booking wizard stylist step click handling", shell),
            ("pick-profile-photo", "tap-to-upload profile photo UX", shell),
            ("hydrateMarketingCatalog", "marketing page syncs services/plans from API", bridge),
            ("data-form=\"edit-service\"", "owner can edit service pricing in admin shell", shell),
            ("renderFeed", "feed-first customer portal home", shell),
            ("getFeed", "production runtime activity feed API client", (root / "frontend" / "runtime" / "production-runtime.js").read_text(encoding="utf-8")),
        )
        for needle, label, haystack in checks:
            if needle not in haystack:
                issues.append(f"Production runtime missing {label} ({needle})")
    except Exception as exc:
        warnings.append(f"Runtime asset static check skipped: {exc}")
    return issues, warnings


def validate_catalog_api(api_url: str) -> Tuple[List[str], List[str]]:
    """Public catalog endpoints must exist (services + optional packages)."""
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url:
        return issues, warnings
    base = api_url.rstrip("/")
    feed_status, feed_body = _json_request(f"{base}/feed", method="GET")
    if feed_status != 200:
        issues.append(f"Public activity feed failed (HTTP {feed_status})")
    elif not (feed_body.get("items") or []):
        warnings.append("Activity feed returned no items")

    svc_status, svc_body = _json_request(f"{base}/services", method="GET")
    if svc_status != 200:
        issues.append(f"Public services catalog failed (HTTP {svc_status})")
    elif not (svc_body.get("services") or []):
        issues.append("Tenant has no seeded services — booking and marketing catalog empty")
    pkg_status, pkg_body = _json_request(f"{base}/packages", method="GET")
    if pkg_status == 404:
        warnings.append("Packages API not deployed — membership plans may be client-only fallback")
    elif pkg_status == 200 and not (pkg_body.get("packages") or []):
        warnings.append("No PACKAGE entities seeded — run backfill or redeploy tenant runtime")
    return issues, warnings


def validate_google_start(api_url: str, live_url: str) -> Tuple[List[str], List[str]]:
    """Google sign-in must start from the live origin and return a Google URL (proves secrets and origin are set)."""
    issues: List[str] = []
    origin = _origin(live_url)
    if not api_url or not origin:
        return issues, []
    status, body = _json_request(
        api_url.rstrip("/") + "/auth/google/start",
        method="POST",
        payload={"challenge": "A" * 43},
        headers={"Origin": origin},
    )
    if status != 200 or not str(body.get("authorizeUrl") or "").startswith("https://accounts.google.com/"):
        issues.append(f"Google sign-in did not start (HTTP {status}): {body.get('error', 'no authorizeUrl returned')}")
    return issues, []


def validate_session_isolation(api_url: str, tenant_config: Optional[Dict[str, Any]] = None) -> Tuple[List[str], List[str]]:
    """Google-only apps: owner session works, customer session is refused, another app's session is useless."""
    issues: List[str] = []
    tenant_id = (tenant_config or {}).get("tenantId") or ""
    if not api_url or not tenant_id:
        return issues, []
    from tenant_runtime import app_auth

    url = api_url.rstrip("/") + "/customers"

    def status_for(token: str) -> int:
        return _json_request(url, headers={"Authorization": f"Bearer {token}"})[0]

    with app_auth.qa_session(tenant_id, "admin") as token:
        code = status_for(token)
        if code != 200:
            issues.append(f"Owner session could not open owner routes (HTTP {code})")
    with app_auth.qa_session(tenant_id, "customer") as token:
        code = status_for(token)
        if code != 403:
            issues.append(f"A customer session reached owner-only routes (HTTP {code})")
    with app_auth.qa_session("tenant-qa-isolation-probe", "admin") as token:
        code = status_for(token)
        if code != 401:
            issues.append(f"A session from another app was accepted (HTTP {code}); apps are not isolated")
    return issues, []


def validate_customer_portal_journey(
    api_url: str,
    tenant_config: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[str]]:
    """E2E: customer can sign in/up and create a Razorpay order (not blocked by RBAC)."""
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url:
        return issues, warnings
    base = api_url.rstrip("/")
    from tenant_runtime import app_auth

    if not app_auth.cognito_enabled():
        tenant_id = (tenant_config or {}).get("tenantId") or ""
        if not tenant_id:
            return issues, warnings
        with app_auth.qa_session(tenant_id, "customer") as qa_token:
            return _customer_journey_checks(base, "qa-customer@zappora-qa.invalid", qa_token)
    token = ""
    email = ""
    password = "Member@123"
    accounts = ((tenant_config or {}).get("provisionedAccess") or {}).get("accounts") or []
    customer_account = next((a for a in accounts if (a.get("role") or "").lower() == "customer"), None)
    if customer_account and customer_account.get("email"):
        email = str(customer_account["email"]).strip().lower()
        password = str(customer_account.get("password") or password)
        status, body = _json_request(
            f"{base}/auth/signin",
            method="POST",
            payload={"email": email, "password": password},
        )
        if status == 200:
            token = body.get("accessToken") or body.get("token") or ""
    if not token and customer_account and customer_account.get("email"):
        email = str(customer_account["email"]).strip().lower()
        password = str(customer_account.get("password") or password)
    elif not token:
        email = f"qa-e2e-{secrets.token_hex(4)}@customers.zappora-qa.invalid"
        password = "Member@12345!"
        status, body = _json_request(
            f"{base}/auth/signup",
            method="POST",
            payload={"email": email, "password": password, "name": "QA Customer", "role": "customer"},
        )
        if status not in (200, 201):
            warnings.append(f"Customer signup smoke skipped (HTTP {status}): {body.get('error', body)}")
        token = body.get("accessToken") or body.get("token") or ""
    if not token:
        status, body = _json_request(
            f"{base}/auth/signin",
            method="POST",
            payload={"email": email, "password": password},
        )
        if status != 200:
            issues.append(f"Customer sign-in smoke failed (HTTP {status}): {body.get('error', 'unknown')}")
            return issues, warnings
        token = body.get("accessToken") or body.get("token") or ""
    if not token:
        issues.append("Customer auth smoke did not return accessToken")
        return issues, warnings
    return _customer_journey_checks(base, email, token)


def _customer_journey_checks(base: str, email: str, token: str) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    auth_headers = {"Authorization": f"Bearer {token}"}
    pay_status, pay_body = _json_request(
        f"{base}/payments",
        method="POST",
        payload={"amount": 10000, "currency": "INR", "customerEmail": email, "notes": {"qa": "e2e"}},
        headers=auth_headers,
    )
    if pay_status == 403:
        issues.append("Customer cannot create payment order — Razorpay packages/booking checkout will fail")
    elif pay_status not in (200, 201):
        issues.append(f"Customer payment order smoke failed (HTTP {pay_status}): {pay_body.get('error', pay_body)}")
    elif not (pay_body.get("orderId") or pay_body.get("order_id")):
        warnings.append("Payment order response missing orderId (test/mock path may still work)")
    book_status, book_body = _json_request(f"{base}/bookings", method="GET", headers=auth_headers)
    if book_status == 403:
        issues.append("Customer cannot list own bookings")
    elif book_status != 200:
        warnings.append(f"Customer bookings GET returned HTTP {book_status}")

    stylist_status, stylist_body = _json_request(f"{base}/stylists", method="GET")
    if stylist_status != 200:
        issues.append(f"Public stylists list failed (HTTP {stylist_status}) — booking wizard step 2 broken")
    elif not (stylist_body.get("stylists") or []):
        warnings.append("No stylists seeded — wizard should still offer 'any available' fallback")

    slot_status, _ = _json_request(
        f"{base}/slots/{date.today().isoformat()}?stylistId=any",
        method="GET",
    )
    if slot_status != 200:
        issues.append(f"Slot availability API failed (HTTP {slot_status}) — booking wizard cannot pick time")

    patch_status, patch_body = _json_request(
        f"{base}/profile",
        method="PATCH",
        payload={"name": "QA Customer", "phone": "+910000000000"},
        headers=auth_headers,
    )
    if patch_status not in (200, 201):
        issues.append(f"Customer profile save failed (HTTP {patch_status}): {patch_body.get('error', patch_body)}")
    return issues, warnings


def run_production_e2e_gate(
    *,
    api_url: str,
    live_url: str,
    tenant_config: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    issues: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, Any] = {}

    cors_issues, cors_warnings = validate_tenant_cors(api_url, live_url)
    issues.extend(cors_issues)
    warnings.extend(cors_warnings)
    checks["tenantCors"] = len(cors_issues) == 0

    shell_issues, shell_warnings = validate_live_production_shell(live_url, tenant_config)
    issues.extend(shell_issues)
    warnings.extend(shell_warnings)
    checks["liveAuthShell"] = len(shell_issues) == 0

    from tenant_runtime import app_auth

    start_check = validate_oauth_authorize if app_auth.cognito_enabled() else validate_google_start
    oauth_issues, oauth_warnings = start_check(api_url, live_url)
    issues.extend(oauth_issues)
    warnings.extend(oauth_warnings)
    checks["oauthAuthorize"] = len(oauth_issues) == 0

    admin = (tenant_config or {}).get("provisionedAccess", {}).get("admin", {})
    admin_signin_ok = True
    if app_auth.cognito_enabled() and admin.get("email") and admin.get("password"):
        signin_url = api_url.rstrip("/") + "/auth/signin"
        payload = json.dumps({"email": admin["email"], "password": admin["password"]}).encode("utf-8")
        req = urllib.request.Request(
            signin_url,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if not body.get("accessToken"):
                    admin_signin_ok = False
                    issues.append("Provisioned admin sign-in did not return accessToken")
                elif body.get("role") not in ("admin", "owner", "trainer", "customer"):
                    warnings.append(f"Admin sign-in returned unexpected role: {body.get('role')}")
        except Exception as exc:
            admin_signin_ok = False
            issues.append(f"Provisioned admin sign-in smoke test failed: {exc}")
    if not app_auth.cognito_enabled():
        isolation_issues, _ = validate_session_isolation(api_url, tenant_config)
        issues.extend(isolation_issues)
        admin_signin_ok = not isolation_issues
        checks["appIsolation"] = admin_signin_ok
    checks["adminPasswordSignIn"] = admin_signin_ok  # with Cognito off this means owner/customer/foreign session checks

    runtime_issues, runtime_warnings = validate_runtime_assets()
    live_rt_issues, _ = validate_live_runtime_reachable(live_url) if live_url else ([], [])
    runtime_issues = runtime_issues + live_rt_issues
    issues.extend(runtime_issues)
    warnings.extend(runtime_warnings)
    checks["runtimeAssets"] = len(runtime_issues) == 0

    catalog_issues, catalog_warnings = validate_catalog_api(api_url)
    issues.extend(catalog_issues)
    warnings.extend(catalog_warnings)
    checks["catalogApi"] = len(catalog_issues) == 0

    cust_issues, cust_warnings = validate_customer_portal_journey(api_url, tenant_config)
    issues.extend(cust_issues)
    warnings.extend(cust_warnings)
    checks["customerPortalE2E"] = len(cust_issues) == 0

    vertical = str((tenant_config or {}).get("vertical") or "").lower()
    plan_id = str((tenant_config or {}).get("planId") or (tenant_config or {}).get("plan_id") or "launch").lower()
    api_key = str((tenant_config or {}).get("apiKey") or (tenant_config or {}).get("api_key") or "")
    _VERTICAL_SMOKE = {
        "food",
        "restaurant",
        "retail",
        "shop",
        "store",
        "education",
        "academy",
        "school",
        "field",
        "field_services",
        "fitness",
        "gym",
        "beauty",
        "salon",
        "spa",
        "real_estate",
        "realestate",
        "property",
        "business",
        "professional",
        "services",
    }
    if api_url and api_key and vertical in _VERTICAL_SMOKE:
        from sf2.vertical_quality_gate import validate_vertical_features

        ir = {
            "businessCategory": vertical,
            "vertical": vertical,
            "prompt": vertical,
        }
        vert_issues, vert_warnings, vert_meta = validate_vertical_features(
            api_url,
            api_key,
            ir=ir,
            tenant_config={**(tenant_config or {}), "plan_id": plan_id},
        )
        if plan_id != "scale" and vertical in ("retail", "shop", "store"):
            vert_issues = [i for i in vert_issues if "inventory" not in i.lower()]
        issues.extend(vert_issues)
        warnings.extend(vert_warnings)
        checks["verticalSmoke"] = vert_meta.get("passed", not vert_issues)
    elif vertical in _VERTICAL_SMOKE:
        warnings.append("Vertical API smoke skipped — missing apiKey in tenant_config")

    return {
        "passed": len(issues) == 0,
        "gate": "ProductionE2EGate",
        "issues": issues,
        "warnings": warnings,
        "checks": checks,
        "agent": "production_e2e_validator",
    }
