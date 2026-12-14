"""Per-app deployment manifest — AWS resources for debugging."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import boto3

from services.artifact_service import PREVIEW_BUCKET, _s3
from sf2.plan_architecture import get_plan_architecture, normalize_plan_id

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _account_id() -> str:
    return os.environ.get("AWS_ACCOUNT_ID", "343665659284")


def _region() -> str:
    return os.environ.get("AWS_REGION", "us-east-1")


def build_deployment_manifest(
    *,
    project_id: str,
    ir: Dict[str, Any],
    plan_id: str,
    platforms: List[str],
    tenant_config: Dict[str, Any],
    web_deploy: Dict[str, Any],
    mobile_artifacts: Dict[str, Any],
    backend: Dict[str, Any],
    infra: Dict[str, Any],
    architecture: Dict[str, Any],
) -> Dict[str, Any]:
    plan_arch = get_plan_architecture(plan_id)
    identity = ir.get("identity") or {}
    api_gw = plan_arch.get("apiGateway") or {}
    hosting = architecture.get("hosting") or plan_arch.get("hostingConfig") or {}
    tenant_id = tenant_config.get("tenantId") or backend.get("tenantId", "")
    api_url = tenant_config.get("apiUrl") or backend.get("apiUrl", "")

    features_included = list(plan_arch.get("features") or [])
    modules = tenant_config.get("modules") or backend.get("modules") or {}

    manifest = {
        "manifestVersion": "1.0",
        "generatedAt": _now_iso(),
        "projectId": project_id,
        "tenantId": tenant_id,
        "appName": ir.get("appName", ""),
        "vertical": ir.get("vertical", "default"),
        "plan": {
            "planId": normalize_plan_id(plan_id),
            "displayName": plan_arch.get("displayName"),
            "scaleProfile": plan_arch.get("scaleProfile"),
            "complianceZone": plan_arch.get("complianceZone"),
            "isolation": plan_arch.get("isolation"),
        },
        "platforms": {
            "selected": platforms,
            "web": "web" in platforms,
            "android": "android" in platforms,
            "ios": "ios" in platforms,
        },
        "features": {
            "included": features_included,
            "modules": modules,
            "apiModules": plan_arch.get("apiModules", []),
        },
        "clientStack": architecture.get("clientStack") or {},
        "frontend": {
            "liveUrl": web_deploy.get("liveUrl") or web_deploy.get("websiteUrl", ""),
            "framework": web_deploy.get("framework", "static"),
            "language": web_deploy.get("language", "javascript"),
            "architectureVersion": web_deploy.get("architectureVersion", 1),
            "monorepoSourceS3": web_deploy.get("monorepoSourceS3", ""),
            "hostingProvider": web_deploy.get("provider", hosting.get("provider", "amplify")),
            "amplifyAppId": web_deploy.get("amplifyAppId") or hosting.get("amplifyAppId", ""),
            "amplifyBranch": web_deploy.get("amplifyBranch", ""),
            "cloudFrontDomain": hosting.get("cloudFrontDomain", ""),
            "s3LivePath": f"s3://{PREVIEW_BUCKET}/live/{project_id}/index.html",
        },
        "backend": {
            "apiUrl": api_url,
            "apiGateway": {
                "name": api_gw.get("name"),
                "apiId": api_gw.get("apiId") or os.environ.get(f"{plan_arch['tier'].upper()}_TENANT_API_ID", ""),
                "baseUrl": plan_arch.get("tenantApiBaseUrl"),
                "throttleBurst": api_gw.get("throttleBurst"),
                "throttleRate": api_gw.get("throttleRate"),
            },
            "lambda": {
                "functionName": os.environ.get("TENANT_API_LAMBDA", "Order-Creation-Lambda"),
                "arn": f"arn:aws:lambda:{_region()}:{_account_id()}:function:{os.environ.get('TENANT_API_LAMBDA', 'Order-Creation-Lambda')}",
            },
            "dynamodb": {
                "tenantsTable": plan_arch.get("dynamodb", {}).get("tenantsTable", "zappora-tenants"),
                "tenantDataTable": plan_arch.get("dynamodb", {}).get("tenantDataTable", "zappora-tenant-data"),
                "tenantPartitionKey": f"tenant_id={tenant_id}",
            },
            "cognito": {
                "userPoolId": os.environ.get("COGNITO_USER_POOL_ID", ""),
                "appClientId": os.environ.get("COGNITO_APP_CLIENT_ID", ""),
            },
        },
        "mobile": {
            "android": mobile_artifacts.get("androidArtifacts")
            or {
                "apk": mobile_artifacts.get("androidApkUrl", ""),
                "aab": mobile_artifacts.get("androidAabUrl", ""),
                "expoSource": mobile_artifacts.get("androidExpoSourceZipUrl")
                or mobile_artifacts.get("expoSourceZipUrl", ""),
                "kotlinShell": mobile_artifacts.get("kotlinAndroidZipUrl", ""),
                "buildStatus": mobile_artifacts.get("androidBuildStatus", ""),
            },
            "ios": mobile_artifacts.get("iosArtifacts")
            or {
                "expoSource": mobile_artifacts.get("iosExpoSourceZipUrl")
                or mobile_artifacts.get("iosSourceZipUrl", ""),
                "swiftShell": mobile_artifacts.get("swiftIosZipUrl", ""),
                "ipa": mobile_artifacts.get("iosBuildUrl", ""),
                "buildStatus": mobile_artifacts.get("iosBuildStatus", ""),
            },
            "codebuildProject": plan_arch.get("mobile", {}).get("codebuildProject", ""),
            "buildProfile": plan_arch.get("mobile", {}).get("buildProfile", ""),
        },
        "provisionedAccess": tenant_config.get("provisionedAccess") or {},
        "identity": {
            "iosBundleId": identity.get("iosBundleId"),
            "androidPackageName": identity.get("androidPackageName"),
            "shortId": identity.get("shortId"),
        },
        "infrastructure": infra,
        "observability": plan_arch.get("observability", {}),
        "aws": {
            "accountId": _account_id(),
            "region": _region(),
        },
        "debugging": {
            "tenantApiHealth": f"{api_url.rstrip('/')}/health" if api_url else "",
            "cloudWatchLogGroup": f"/aws/lambda/{os.environ.get('TENANT_API_LAMBDA', 'Order-Creation-Lambda')}",
            "stepFunction": os.environ.get("PRODUCTION_STATE_MACHINE_NAME", "sf2-production-deployment-v2"),
        },
    }
    return manifest


def persist_deployment_manifest(
    manifest: Dict[str, Any],
    *,
    project_id: str,
) -> Dict[str, Any]:
    """Store manifest in S3 and return URIs."""
    key = f"manifests/{project_id}/deployment-manifest.json"
    body = json.dumps(manifest, indent=2, default=str).encode("utf-8")
    bucket = os.environ.get("ZAPPORA_MANIFEST_BUCKET", PREVIEW_BUCKET)
    try:
        _s3().put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            CacheControl="max-age=300",
        )
        s3_uri = f"s3://{bucket}/{key}"
        cf_domain = os.environ.get("PREVIEW_CLOUDFRONT_DOMAIN", "d1a9ighcp3dlyg.cloudfront.net")
        https_url = f"https://{cf_domain}/{key}"
        return {"s3Uri": s3_uri, "httpsUrl": https_url, "bucket": bucket, "key": key}
    except Exception as exc:
        logger.warning("Manifest persistence failed: %s", exc)
        return {"error": str(exc), "inline": manifest}

