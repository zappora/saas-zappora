"""SF2 production quality gate — web, API, and mobile artifact validation."""

from __future__ import annotations

import os
import re
import zipfile
from io import BytesIO
from typing import Any, Dict, List, Tuple

from services.html_completeness import validate_production_html
from sf2.feature_quality_gate import validate_tenant_features

import boto3
from botocore.exceptions import ClientError


def _strict_mode() -> bool:
    return os.environ.get("SF2_QUALITY_GATE_STRICT", "false").lower() in ("1", "true", "yes")


def is_valid_apk_bytes(data: bytes) -> bool:
    """True if bytes look like a real Android APK (ZIP with AndroidManifest)."""
    if not data or len(data) < 22:
        return False
    if data[:2] != b"PK":
        return False
    try:
        with zipfile.ZipFile(BytesIO(data), "r") as archive:
            names = archive.namelist()
            if "AndroidManifest.xml" not in names:
                return False
            if not any(n.endswith(".dex") for n in names):
                return False
            return True
    except zipfile.BadZipFile:
        return False


def validate_html_quality(html: str) -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not html or len(html) < 500:
        issues.append("HTML is empty or too short for production")
        return issues, warnings

    mnc_issues, mnc_warnings = validate_production_html(html)
    if _strict_mode():
        issues.extend(mnc_issues)
    else:
        warnings.extend(mnc_issues)
    warnings.extend(mnc_warnings)

    lower = html.lower()
    if "<!doctype" not in lower:
        warnings.append("Missing DOCTYPE declaration")
    if "lorem ipsum" in lower:
        issues.append("Placeholder lorem ipsum text detected")
    if re.search(r"\{\{[^}]+\}\}", html):
        issues.append("Unresolved template placeholders detected ({{...}})")
    if "data-zp-action" not in html:
        warnings.append("Missing Zappora runtime action hooks (data-zp-action)")
    if "production-runtime-loader" not in html and "zappora-production-runtime" not in html:
        warnings.append("Production runtime loader not injected (expected at deploy time)")
    return issues, warnings


def validate_live_frontend_url(url: str) -> Tuple[List[str], List[str]]:
    """Block broken S3/CloudFront XML responses and non-HTML live URLs."""
    issues: List[str] = []
    warnings: List[str] = []
    if not url or not url.startswith("http"):
        issues.append("Live frontend URL is missing or invalid")
        return issues, warnings

    lower = url.lower()
    if "cloudfront.net/live/" in lower and not lower.endswith("index.html"):
        issues.append(
            "Live URL points at CloudFront preview prefix without index.html — use Amplify hosting URL"
        )

    try:
        import urllib.request

        request = urllib.request.Request(
            url,
            method="GET",
            headers={"User-Agent": "Zappora-SF2-QA/1.0", "Accept": "text/html,application/xhtml+xml"},
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(12000).decode("utf-8", errors="replace")
            if response.status != 200:
                issues.append(f"Live frontend returned HTTP {response.status}")
            elif "<Code>AccessDenied</Code>" in body or (
                body.lstrip().startswith("<?xml") and "<html" not in body.lower()
            ):
                issues.append("Live frontend returned S3 AccessDenied XML — deployment is broken")
            elif "<html" not in body.lower() and "<!doctype" not in body.lower():
                issues.append("Live frontend response is not HTML")
            elif "amplifyapp.com" not in lower and _strict_mode():
                warnings.append("Live URL is not an Amplify domain — verify production hosting target")
    except Exception as exc:
        if _strict_mode():
            issues.append(f"Live frontend probe failed: {exc}")
        else:
            warnings.append(f"Live frontend probe: {exc}")
    return issues, warnings


def validate_tenant_api(api_url: str, api_key: str = "") -> Tuple[List[str], List[str]]:
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url or not api_url.startswith("http"):
        issues.append("Tenant API URL is missing or invalid")
        return issues, warnings

    try:
        import urllib.request

        health_url = api_url.rstrip("/") + "/health"
        req = urllib.request.Request(health_url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status != 200:
                issues.append(f"Tenant health check returned HTTP {resp.status}")
    except Exception as exc:
        issues.append(f"Tenant API health check failed: {exc}")

    if api_key:
        try:
            import urllib.request

            services_url = api_url.rstrip("/") + "/services"
            req = urllib.request.Request(services_url, method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                if resp.status != 200:
                    issues.append(f"Services endpoint returned HTTP {resp.status}")
                elif '"services"' not in body:
                    warnings.append("Services response missing services array")
        except Exception as exc:
            warnings.append(f"Services endpoint check: {exc}")

    return issues, warnings


def _admin_credentials(
    *,
    vertical: str,
    app_name: str,
    tenant_config: Dict[str, Any] | None = None,
) -> Tuple[str, str, str]:
    """Resolve provisioned admin credentials from tenant seed data."""
    from tenant_runtime.seed_data import seeds_for_vertical

    slug = "".join(c for c in (app_name or "app").lower() if c.isalnum())[:16] or "app"
    email, password, role = f"admin@{slug}.in", "Admin@123", "admin"
    role_passwords = {"admin": "Admin@123", "trainer": "Trainer@123", "customer": "Member@123"}
    for seed in seeds_for_vertical(vertical, app_name):
        if (seed.get("entity_type") or "").upper() != "USER":
            continue
        data = seed.get("data") or {}
        if (data.get("role") or "") != "admin":
            continue
        email = (data.get("email") or email).strip().lower()
        role = data.get("role") or role
        password = role_passwords.get(role, password)
        break
    if tenant_config:
        access = tenant_config.get("provisionedAccess") or {}
        admin = access.get("admin") or {}
        if admin.get("email"):
            email = admin.get("email", email).strip().lower()
            password = admin.get("password") or password
            role = admin.get("role") or role
        for user in tenant_config.get("seedUsers") or []:
            if (user.get("role") or "") == "admin":
                email = (user.get("email") or email).strip().lower()
                password = user.get("password") or password
                role = user.get("role") or role
                break
    return email, password, role


def _cognito_provisioning_blockers(tenant_config: Dict[str, Any] | None) -> List[str]:
    """Surface explicit Cognito seed failures before auth smoke tests."""
    if not tenant_config:
        return []
    cognito = tenant_config.get("cognitoUsers")
    if not cognito:
        # Duplicate/live tenant retries may omit cognitoUsers — auth signin smoke test is authoritative.
        return []
    errors = [str(e) for e in (cognito.get("errors") or []) if e]
    if errors:
        return [f"Cognito user provisioning failed: {errors[0]}"]
    from tenant_runtime.cognito_provisioner import cognito_users_ready

    if not cognito_users_ready(cognito):
        return ["Cognito user provisioning produced zero users — auth smoke test cannot pass"]
    return []


def _session_auth_smoke(api_url: str, tenant_config: Dict[str, Any] | None) -> Tuple[List[str], List[str]]:
    """Google-only apps: an in-process owner session must pass RBAC on a protected route."""
    issues: List[str] = []
    warnings: List[str] = []
    tenant_id = (tenant_config or {}).get("tenantId") or ""
    if not tenant_id:
        warnings.append("Auth smoke skipped: tenantId missing from tenant config")
        return issues, warnings
    import urllib.request

    from tenant_runtime import app_auth

    try:
        with app_auth.qa_session(tenant_id, "admin") as token:
            request = urllib.request.Request(
                api_url.rstrip("/") + "/bookings",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status != 200:
                    issues.append(f"Authenticated bookings check returned HTTP {response.status}")
    except Exception as exc:
        (issues if _strict_mode() else warnings).append(f"Production auth smoke test failed: {exc}")
    return issues, warnings


def validate_tenant_auth(
    api_url: str,
    *,
    vertical: str = "fitness",
    app_name: str = "App",
    tenant_config: Dict[str, Any] | None = None,
) -> Tuple[List[str], List[str]]:
    """Smoke-test signin and RBAC for production deploys."""
    issues: List[str] = []
    warnings: List[str] = []
    if not api_url or not api_url.startswith("http"):
        return issues, warnings

    from tenant_runtime import app_auth

    if not app_auth.cognito_enabled():
        return _session_auth_smoke(api_url, tenant_config)
    cognito_issues = _cognito_provisioning_blockers(tenant_config)
    if cognito_issues and _strict_mode():
        issues.extend(cognito_issues)
        return issues, warnings
    warnings.extend(cognito_issues)

    try:
        import json
        import urllib.request

        email, password, role = _admin_credentials(
            vertical=vertical,
            app_name=app_name,
            tenant_config=tenant_config,
        )

        signin_url = api_url.rstrip("/") + "/auth/signin"
        payload = json.dumps({"email": email, "password": password, "role": role}).encode("utf-8")
        req = urllib.request.Request(
            signin_url,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            token = body.get("accessToken") or body.get("token")
            if not token:
                warnings.append("Auth signin succeeded but returned no token (check Cognito provisioning)")
            else:
                bookings_url = api_url.rstrip("/") + "/bookings"
                authed = urllib.request.Request(
                    bookings_url,
                    method="GET",
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
                with urllib.request.urlopen(authed, timeout=10) as bookings_resp:
                    if bookings_resp.status != 200:
                        issues.append(f"Authenticated bookings check returned HTTP {bookings_resp.status}")
    except Exception as exc:
        detail = str(exc)
        if "400" in detail and "USER_PASSWORD_AUTH" not in detail.upper():
            detail = (
                f"{detail} — verify Cognito app client ExplicitAuthFlows includes "
                "ALLOW_USER_PASSWORD_AUTH (register_tenant_oauth_urls must preserve password auth)"
            )
        if _strict_mode():
            issues.append(f"Production auth smoke test failed: {detail}")
        else:
            warnings.append(f"Production auth smoke test: {detail}")
    return issues, warnings


def validate_mobile_artifacts(artifacts: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    from services.artifact_service import flatten_mobile_artifacts

    issues: List[str] = []
    warnings: List[str] = []
    flat = flatten_mobile_artifacts(artifacts)
    apk_url = flat.get("androidApkUrl") or ""
    expo_url = (
        flat.get("androidExpoSourceZipUrl")
        or flat.get("expoSourceZipUrl")
        or ""
    )

    if not apk_url and not expo_url:
        warnings.append("No mobile artifacts produced")
        return issues, warnings

    if apk_url.startswith("s3://"):
        valid, detail = _check_s3_apk(apk_url)
        if not valid:
            issues.append(detail)
    elif apk_url.startswith("http"):
        warnings.append("APK URL is external — skipping binary validation")

    if expo_url.startswith("s3://") and not apk_url:
        warnings.append("Only Expo source zip available — APK not yet built")

    return issues, warnings


def _check_s3_apk(s3_uri: str) -> Tuple[bool, str]:
    parsed = s3_uri.replace("s3://", "").split("/", 1)
    if len(parsed) != 2:
        return False, "Invalid APK S3 URI"
    bucket, key = parsed
    try:
        obj = boto3.client("s3").get_object(Bucket=bucket, Key=key)
        data = obj["Body"].read()
        if is_valid_apk_bytes(data):
            return True, ""
        if data[:2] == b"PK" and b"README" in data[:2000]:
            return False, "APK artifact is a placeholder ZIP — not installable on Android"
        return False, "APK artifact is not a valid Android package (missing AndroidManifest.xml or classes.dex)"
    except ClientError as exc:
        return False, f"Could not read APK from S3: {exc}"


def run_quality_gate(
    *,
    html: str,
    api_url: str,
    api_key: str,
    artifacts: Dict[str, Any],
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any] | None = None,
    live_url: str = "",
) -> Dict[str, Any]:
    """
    Production quality gate — blocks go-live when critical checks fail.
    """
    issues: List[str] = []
    warnings: List[str] = []

    html_issues, html_warnings = validate_html_quality(html)
    template_issues = [i for i in html_issues if "template" in i.lower()]
    other_html_issues = [i for i in html_issues if i not in template_issues]
    issues.extend(template_issues)
    if _strict_mode():
        issues.extend(other_html_issues)
    else:
        warnings.extend(other_html_issues)
    warnings.extend(html_warnings)

    api_issues, api_warnings = validate_tenant_api(api_url, api_key)
    if _strict_mode():
        issues.extend(api_issues)
    else:
        warnings.extend(api_issues)
    warnings.extend(api_warnings)

    auth_issues, auth_warnings = validate_tenant_auth(
        api_url,
        vertical=ir.get("vertical", "fitness"),
        app_name=ir.get("appName", "App"),
        tenant_config=tenant_config,
    )
    if _strict_mode():
        issues.extend(auth_issues)
    else:
        warnings.extend(auth_issues)
    warnings.extend(auth_warnings)

    e2e_checks: Dict[str, Any] = {}
    if live_url and api_url:
        from sf2.production_e2e_gate import run_production_e2e_gate

        e2e_gate = run_production_e2e_gate(
            api_url=api_url,
            live_url=live_url,
            tenant_config=tenant_config,
        )
        e2e_checks = e2e_gate.get("checks") or {}
        if _strict_mode():
            issues.extend(e2e_gate.get("issues") or [])
        else:
            warnings.extend(e2e_gate.get("issues") or [])
        warnings.extend(e2e_gate.get("warnings") or [])

    feature_issues, feature_warnings, feature_checks = validate_tenant_features(
        api_url,
        api_key,
        ir=ir,
        tenant_config=tenant_config,
    )
    if _strict_mode():
        issues.extend(feature_issues)
    else:
        warnings.extend(feature_issues)
    warnings.extend(feature_warnings)

    from sf2.vertical_quality_gate import validate_vertical_features

    vert_issues, vert_warnings, vert_checks = validate_vertical_features(
        api_url,
        api_key,
        ir=ir,
        tenant_config=tenant_config,
    )
    if _strict_mode():
        issues.extend(vert_issues)
    else:
        warnings.extend(vert_issues)
    warnings.extend(vert_warnings)

    from services.artifact_service import flatten_mobile_artifacts

    mobile_flat = flatten_mobile_artifacts(artifacts)
    mobile_issues, mobile_warnings = validate_mobile_artifacts(artifacts)
    if _strict_mode():
        issues.extend(mobile_issues)
        platforms = [str(p).lower() for p in (ir.get("platforms") or [])]
        if "android" in platforms:
            has_expo = bool(
                mobile_flat.get("androidExpoSourceZipUrl") or mobile_flat.get("expoSourceZipUrl")
            )
            if not has_expo and not mobile_flat.get("androidApkUrl"):
                issues.append("Android platform selected but no mobile artifacts (expo source or APK)")
            elif not mobile_flat.get("androidApkUrl") and mobile_flat.get("androidBuildStatus") != "SUCCEEDED":
                if has_expo:
                    warnings.append("Installable APK not ready — Expo source available for download")
    else:
        warnings.extend(mobile_issues)
    warnings.extend(mobile_warnings)

    platforms = ir.get("platforms") or []
    has_android_source = bool(
        mobile_flat.get("androidExpoSourceZipUrl") or mobile_flat.get("expoSourceZipUrl")
    )
    if "android" in platforms and not mobile_flat.get("androidApkUrl") and not has_android_source:
        msg = "Android platform selected but no mobile artifacts"
        if _strict_mode():
            issues.append(msg)
        else:
            warnings.append(msg)

    passed = len(issues) == 0
    return {
        "passed": passed,
        "gate": "ProductionQualityGate",
        "issues": issues,
        "warnings": warnings,
        "checks": {
            "htmlValid": len(html_issues) == 0,
            "apiHealthy": len(api_issues) == 0,
            "authWorking": len(auth_issues) == 0,
            "featuresWorking": len(feature_issues) == 0,
            "featureModules": feature_checks.get("modules", {}),
            "providers": feature_checks.get("providers", {}),
            "verticalGate": vert_checks,
            "mobileArtifacts": len(mobile_issues) == 0,
            "productionE2E": e2e_checks,
        },
    }
