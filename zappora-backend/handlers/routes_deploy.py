"""Deploy domain routes: onboarding, domains, production deployment."""

from __future__ import annotations

import json
import os
from typing import Any, Dict

from api.domains import validate_domain
from api.payment_confirm import confirm_and_queue_deploy_from_checkout, payment_already_deployed
from api.projects import create_deployment, create_workspace
from router import parse_body, register, response
from services.deployments_service import get_deployment, save_deployment, update_deployment
from services.onboarding_service import save_onboarding
from services.artifact_service import presign_s3_uri, resolve_public_artifacts, merge_deployment_artifacts
from services.step_functions_service import (
    describe_deployment,
    is_deployment_complete,
    normalize_deployment_status,
    resolve_effective_execution_arn,
)


def _start_production_pipeline(
    payload: Dict[str, Any],
    payment: Dict[str, Any],
    owner_user_id: str = "",
    owner_email: str = "",
) -> Dict[str, Any]:
    order_id = payment.get("razorpayOrderId")
    if order_id:
        existing = payment_already_deployed(order_id)
        if existing:
            deployment = create_deployment(payload)["deployment"]
            deployment.update(
                {
                    "deploymentId": existing["deploymentId"],
                    "id": existing["deploymentId"],
                    "executionArn": existing["executionArn"],
                    "status": "deploying",
                    "percent": 10,
                }
            )
            return deployment

    sf_payload = {
        **payload,
        "payment": payment,
        "paymentVerified": True,
        "source": "api_deploy",
        "verifiedOwnerEmail": owner_email,  # set here from the verified token; any value sent by the browser is overwritten
        "region": os.environ.get("AWS_REGION", "us-east-1"),
        "amplifyAppId": os.environ.get("AMPLIFY_APP_ID", "d3iz5vdnddoo6u"),
        "cloudFrontDistributionIds": os.environ.get("CLOUDFRONT_DISTRIBUTION_IDS", "E3HXZ25EHIYOJP").split(","),
        "route53HostedZoneId": os.environ.get("ROUTE53_HOSTED_ZONE_ID", "Z03371671AGZU0W8II65W"),
    }

    checkout = {
        "razorpayOrderId": payment.get("razorpayOrderId"),
        "razorpayPaymentId": payment.get("razorpayPaymentId"),
        "razorpaySignature": payment.get("razorpaySignature"),
    }
    queued = confirm_and_queue_deploy_from_checkout(checkout, sf_payload)

    deployment = create_deployment(payload)["deployment"]
    deployment.update(
        {
            "deploymentId": queued["deploymentId"],
            "id": queued["deploymentId"],
            "executionArn": queued["executionArn"],
            "status": "queued",
            "percent": 2,
            "estimatedSecondsRemaining": 180,
        }
    )
    save_deployment(
        queued["deploymentId"],
        deployment,
        {**payload, "executionArn": queued["executionArn"]},
        owner_user_id=owner_user_id,
    )
    return deployment


def _project_id_from_stored(stored: Dict[str, Any] | None) -> str:
    if not stored:
        return ""
    payload_raw = stored.get("payload")
    if isinstance(payload_raw, str):
        try:
            payload = json.loads(payload_raw)
        except json.JSONDecodeError:
            payload = {}
    else:
        payload = payload_raw or {}
    return (
        payload.get("project_id")
        or payload.get("projectId")
        or ((payload.get("workspace") or {}).get("primaryApp") or {}).get("appId")
        or ""
    )


def _resolve_deployment_artifacts(stored: Dict[str, Any] | None, deployment: Dict[str, Any]) -> Dict[str, Any]:
    stored = stored or {}
    merged_artifacts = {**(stored.get("artifacts") or {}), **(deployment.get("artifacts") or {})}
    preview_url = (
        merged_artifacts.get("previewUrl")
        or (stored.get("preview") or {}).get("previewUrl")
        or ""
    )
    app_name = (
        (stored.get("preview") or {}).get("appName")
        or (stored.get("workspace") or {}).get("workspaceName")
        or deployment.get("appName")
        or "app"
    )
    project_id = _project_id_from_stored(stored) or deployment.get("projectId") or ""
    return merge_deployment_artifacts(
        {**merged_artifacts, "previewUrl": preview_url},
        project_id=project_id,
        app_name=app_name,
    )


def _verified_identity(event: Dict[str, Any]) -> Dict[str, str]:
    """Platform identity from a valid Bearer token: ``sub``, and ``email`` only when Cognito marks it verified.

    Empty strings mean absent or invalid. The email is what makes someone the owner of the app they deploy.
    """
    headers = event.get("headers") or {}
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        return {"sub": "", "email": ""}
    try:
        from api.create_order import _validate_token

        claims = _validate_token(
            auth[7:].strip(),
            {
                "COGNITO_REGION": os.environ.get("COGNITO_REGION", "us-east-1"),
                "COGNITO_USER_POOL_ID": os.environ.get("COGNITO_USER_POOL_ID", ""),
                "COGNITO_APP_CLIENT_ID": os.environ.get("COGNITO_APP_CLIENT_ID", ""),
            },
        )
    except Exception:  # noqa: BLE001 - an unverifiable token means "no user"
        return {"sub": "", "email": ""}
    verified = claims.get("email_verified") in (True, "true")
    email = str(claims.get("email") or "").strip().lower() if verified else ""
    return {"sub": str(claims.get("sub") or "").strip(), "email": email}


def _verified_user_id(event: Dict[str, Any]) -> str:
    """Cognito ``sub`` from a valid Bearer token, or "" when absent or invalid."""
    return _verified_identity(event)["sub"]


def _handle_onboarding(event: Dict[str, Any], context) -> Dict[str, Any]:
    body = parse_body(event)
    result = create_workspace(body)
    save_onboarding(
        result.get("workspace", {}).get("workspaceId"),
        body,
        result,
        user_id=_verified_user_id(event),
    )
    return response(200, result)


def _handle_validate_domain(event: Dict[str, Any], context) -> Dict[str, Any]:
    body = parse_body(event)
    result = validate_domain(body)
    return response(200, result)


def _handle_deploy(event: Dict[str, Any], context) -> Dict[str, Any]:
    body = parse_body(event)
    billing = body.get("billing") or {}
    payment = {
        "razorpayPaymentId": billing.get("razorpayPaymentId"),
        "razorpayOrderId": billing.get("razorpayOrderId"),
        "razorpaySignature": billing.get("razorpaySignature"),
        "paymentStatus": billing.get("paymentStatus"),
        "planId": (body.get("plan") or {}).get("planId"),
    }
    if payment.get("razorpayPaymentId") and not payment.get("razorpaySignature"):
        payment["razorpaySignature"] = billing.get("razorpaySignature")
    try:
        identity = _verified_identity(event)
        deployment = _start_production_pipeline(
            body, payment, owner_user_id=identity["sub"], owner_email=identity["email"]
        )
    except ValueError as exc:
        return response(400, {"error": str(exc)})
    return response(200, {"success": True, "deployment": deployment})


def _summarize_deployment(item: Dict[str, Any]) -> Dict[str, Any]:
    artifacts = item.get("artifacts") or {}
    try:
        payload = json.loads(item.get("payload") or "{}") if isinstance(item.get("payload"), str) else (item.get("payload") or {})
    except json.JSONDecodeError:
        payload = {}
    preview = payload.get("preview") or {}
    return {
        "deploymentId": item.get("deployment_id"),
        "id": item.get("deployment_id"),
        "status": normalize_deployment_status(str(item.get("status") or "")),
        "percent": int(item.get("percent") or 0),
        "startedAt": item.get("created_at") or "",
        "appName": preview.get("appName") or payload.get("appName") or "",
        "liveUrl": artifacts.get("liveUrl") or artifacts.get("websiteUrl") or "",
        "dashboardUrl": artifacts.get("dashboardUrl") or "",
        "previewUrl": artifacts.get("previewUrl") or preview.get("previewUrl") or "",
    }


def _handle_list_deployments(event: Dict[str, Any], context) -> Dict[str, Any]:
    """GET /api/v1/deployments — the signed-in user's deployments, so the dashboard works on any device."""
    from services.deployments_service import list_deployments_for_owner

    owner = _verified_user_id(event)
    if not owner:
        return response(401, {"error": "Sign in to view your deployments."})
    items = list_deployments_for_owner(owner)
    return response(200, {"success": True, "deployments": [_summarize_deployment(i) for i in items]})


def _handle_deploy_status(event: Dict[str, Any], context) -> Dict[str, Any]:
    route_param = event.get("_route_param")
    stored = get_deployment(route_param)
    stored_arn = (stored or {}).get("executionArn") or ""
    execution_arn = resolve_effective_execution_arn(route_param, stored_arn)
    deployment = describe_deployment(execution_arn, deployment_id=route_param, stored_record=stored)
    deployment["status"] = normalize_deployment_status(deployment.get("status", ""))
    deployment["executionArn"] = execution_arn
    if stored:
        merged_domain = {**(stored.get("domain") or {}), **(deployment.get("domain") or {})}
        live_domain = deployment.get("domain", {}).get("liveDomain")
        if isinstance(live_domain, str) and live_domain.strip():
            merged_domain["liveDomain"] = live_domain.strip()
        elif isinstance(merged_domain.get("liveDomain"), dict):
            nested = merged_domain["liveDomain"]
            merged_domain["liveDomain"] = (
                nested.get("liveDomain") or nested.get("customDomain") or nested.get("purchasedDomain") or ""
            )
        deployment = {
            **stored,
            **deployment,
            "domain": merged_domain,
            "artifacts": _resolve_deployment_artifacts(stored, deployment),
        }
        try:
            persisted_status = deployment.get("status") or stored.get("status") or "deploying"
            updates: Dict[str, Any] = {
                "artifacts": deployment["artifacts"],
                "status": "ready" if is_deployment_complete(persisted_status) else persisted_status,
                "percent": deployment.get("percent", stored.get("percent", 0)),
            }
            if execution_arn and execution_arn != stored_arn:
                updates["execution_arn"] = execution_arn
            update_deployment(route_param, updates)
        except Exception:
            pass
    elif is_deployment_complete(deployment.get("status")):
        deployment["artifacts"] = _resolve_deployment_artifacts(None, deployment)
    return response(200, {"success": True, "deployment": deployment})


def _handle_deploy_artifact(event: Dict[str, Any], context) -> Dict[str, Any]:
    route_param = event.get("_route_param") or ""
    deployment_id, _, artifact_type = route_param.partition("/artifacts/")
    if not deployment_id or not artifact_type:
        return response(400, {"error": "deploymentId and artifact type are required."})

    stored = get_deployment(deployment_id)
    stored_arn = (stored or {}).get("executionArn") or ""
    execution_arn = resolve_effective_execution_arn(deployment_id, stored_arn)
    deployment = describe_deployment(execution_arn, deployment_id=deployment_id, stored_record=stored)
    artifacts = _resolve_deployment_artifacts(stored, deployment)

    field_map = {
        "android-apk": "androidApkUrl",
        "android-aab": "androidAabUrl",
        "ios": "iosBuildUrl",
    }
    field = field_map.get(artifact_type.lower())
    if not field:
        return response(400, {"error": f"Unsupported artifact type: {artifact_type}"})

    build_status = artifacts.get("androidBuildStatus", "")
    installable = build_status == "SUCCEEDED"
    if artifact_type.lower() in ("android-apk", "android-aab") and not installable:
        field = "expoSourceZipUrl"

    download_url = artifacts.get(field, "")
    if download_url.startswith("s3://"):
        payload_raw = (stored or {}).get("payload") or ""
        app_name = "app"
        if isinstance(payload_raw, str) and payload_raw:
            try:
                payload = json.loads(payload_raw)
                app_name = payload.get("appName") or (payload.get("preview") or {}).get("appName") or app_name
            except json.JSONDecodeError:
                pass
        if field == "expoSourceZipUrl":
            filename = f"{app_name}-expo-source.zip"
            content_type = "application/zip"
        else:
            ext = artifact_type.split("-")[-1]
            filename = f"{app_name}.{ext}"
            content_type = "application/vnd.android.package-archive" if ext == "apk" else "application/octet-stream"
        download_url = presign_s3_uri(
            download_url,
            filename=filename,
            content_type=content_type,
        )

    if not download_url:
        return response(404, {"error": "Artifact is not available yet."})

    return response(200, {"success": True, "downloadUrl": download_url, "artifactType": artifact_type})


def register_deploy_routes() -> None:
    register("POST", "/api/v1/onboarding", _handle_onboarding)
    register("POST", "/api/v1/domains/validate", _handle_validate_domain)
    register("POST", "/api/v1/deploy", _handle_deploy)
    register("GET", "/api/v1/deployments", _handle_list_deployments)
    register("GET", "deploy_status", _handle_deploy_status)
    register("GET", "deploy_artifact", _handle_deploy_artifact)


DEPLOY_PREFIXES = [
    "/api/v1/onboarding",
    "/api/v1/domains/",
    "/api/v1/deploy",
    "deploy_status",
    "deploy_artifact",
]
