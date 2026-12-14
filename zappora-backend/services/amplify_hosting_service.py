"""Amplify Hosting + CloudFront — production web deploy per plan tier."""

from __future__ import annotations

import io
import logging
import os
import re
import time
import zipfile
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import ClientError

from services.runtime_config import build_client_runtime_config
from services.web_deploy_service import inject_production_runtime, post_process_production_html

logger = logging.getLogger(__name__)

_JOB_WAIT_SECONDS = int(os.environ.get("SF2_AMPLIFY_JOB_WAIT_SECONDS", "120"))
_JOB_POLL_INTERVAL = 3
_DEDICATED_APPS = os.environ.get("SF2_DEDICATED_AMPLIFY_APPS", "true").lower() in ("1", "true", "yes")
_PRODUCTION_BRANCH = os.environ.get("SF2_AMPLIFY_PRODUCTION_BRANCH", "main")


def _amplify_client():
    return boto3.client("amplify", region_name=os.environ.get("AWS_REGION", "us-east-1"))


def amplify_app_resource_name(app_name: str, project_id: str = "") -> str:
    """Human-readable Amplify app name from tenant app label (e.g. Purple Jerry → zappora-purple-jerry-05431aa6)."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (app_name or "zappora-app").strip()).strip("-").lower()
    slug = re.sub(r"-+", "-", slug)[:40] or "zappora-app"
    short_id = re.sub(r"[^a-zA-Z0-9]", "", (project_id or "").replace("app_", ""))[:8]
    name = f"zappora-{slug}"
    if short_id:
        name = f"{name}-{short_id}"
    return name[:100]


def _branch_name(plan_tier: str, project_id: str, *, dedicated_app: bool) -> str:
    if dedicated_app:
        return _PRODUCTION_BRANCH
    prefix = {
        "launch": "live-launch",
        "growth": "live-growth",
        "scale": "live-scale",
    }.get((plan_tier or "launch").lower(), "live")
    safe_id = "".join(c if c.isalnum() or c in "-_" else "-" for c in project_id)[:48]
    return f"{prefix}-{safe_id}"


def _spa_custom_rules() -> list[dict[str, str]]:
    return [
        {"source": "/<*>", "target": "/index.html", "status": "404-200"},
    ]


def resolve_or_create_amplify_app(
    *,
    app_name: str,
    project_id: str,
    tenant_config: Optional[Dict[str, Any]] = None,
    amplify_app_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    One Amplify app per Zappora tenant app (named after appName).
    Reuses stored app id when present; otherwise creates a dedicated Amplify project.
    """
    tenant_config = tenant_config or {}
    shared_pool = (
        os.environ.get("AMPLIFY_TENANT_APP_ID")
        or os.environ.get("AMPLIFY_APP_ID")
        or "dwsc929pwn9h7"
    )
    if _DEDICATED_APPS:
        existing = tenant_config.get("amplifyAppId") or tenant_config.get("amplify_app_id")
        if existing and existing == shared_pool:
            existing = None
    else:
        existing = (
            amplify_app_id
            or tenant_config.get("amplifyAppId")
            or tenant_config.get("amplify_app_id")
            or os.environ.get("SF2_TENANT_AMPLIFY_APP_ID")
            or shared_pool
        )
    client = _amplify_client()
    resource_name = amplify_app_resource_name(app_name, project_id)

    if existing:
        try:
            app = client.get_app(appId=existing)["app"]
            return {
                "amplifyAppId": app["appId"],
                "amplifyAppName": app.get("name") or resource_name,
                "defaultDomain": app.get("defaultDomain", ""),
                "dedicated": _DEDICATED_APPS,
            }
        except ClientError:
            logger.warning("Stored Amplify app %s missing — creating %s", existing, resource_name)

    token: Optional[str] = None
    while True:
        kwargs: Dict[str, Any] = {"maxResults": 50}
        if token:
            kwargs["nextToken"] = token
        response = client.list_apps(**kwargs)
        for app in response.get("apps", []):
            if app.get("name") == resource_name:
                return {
                    "amplifyAppId": app["appId"],
                    "amplifyAppName": app.get("name") or resource_name,
                    "defaultDomain": app.get("defaultDomain", ""),
                    "dedicated": _DEDICATED_APPS,
                }
        token = response.get("nextToken")
        if not token:
            break

    if not _DEDICATED_APPS:
        shared = (
            os.environ.get("AMPLIFY_TENANT_APP_ID")
            or os.environ.get("AMPLIFY_APP_ID")
            or "dwsc929pwn9h7"
        )
        app = client.get_app(appId=shared)["app"]
        return {
            "amplifyAppId": app["appId"],
            "amplifyAppName": app.get("name") or resource_name,
            "defaultDomain": app.get("defaultDomain", ""),
            "dedicated": False,
        }

    created = client.create_app(
        name=resource_name,
        description=f"Zappora production web — {app_name}",
        platform="WEB",
        customRules=_spa_custom_rules(),
    )["app"]
    return {
        "amplifyAppId": created["appId"],
        "amplifyAppName": created.get("name") or resource_name,
        "defaultDomain": created.get("defaultDomain", ""),
        "dedicated": True,
        "created": True,
    }


def _build_zip(html: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html)
    return buffer.getvalue()


def deploy_static_zip_to_amplify(
    *,
    zip_bytes: bytes,
    project_id: str,
    app_name: str,
    plan_tier: str = "launch",
    amplify_app_id: Optional[str] = None,
    tenant_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deploy a pre-built static site zip (e.g. Next.js out/) to Amplify Hosting."""
    app_meta = resolve_or_create_amplify_app(
        app_name=app_name,
        project_id=project_id,
        tenant_config=tenant_config,
        amplify_app_id=amplify_app_id,
    )
    app_id = app_meta["amplifyAppId"]
    dedicated = bool(app_meta.get("dedicated"))
    branch = _branch_name(plan_tier, project_id, dedicated_app=dedicated)
    client = _amplify_client()
    try:
        client.create_branch(
            appId=app_id,
            branchName=branch,
            description=f"Zappora {plan_tier} — {app_name}",
            enableAutoBuild=False,
            stage="PRODUCTION",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("EntityAlreadyExistsException",):
            logger.warning("Amplify create_branch: %s", exc)

    deployment = client.create_deployment(appId=app_id, branchName=branch)
    job_id = deployment["jobId"]
    upload_url = deployment["zipUploadUrl"]

    import urllib.request

    request = urllib.request.Request(
        upload_url,
        data=zip_bytes,
        method="PUT",
        headers={"Content-Type": "application/zip"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        if response.status not in (200, 201, 204):
            raise RuntimeError(f"Amplify zip upload failed: HTTP {response.status}")

    client.start_deployment(appId=app_id, branchName=branch, jobId=job_id)
    job_status = _wait_for_job(client, app_id, branch, job_id)
    default_domain = client.get_app(appId=app_id)["app"]["defaultDomain"]
    branch_meta = client.get_branch(appId=app_id, branchName=branch)["branch"]
    display_name = branch_meta.get("displayName") or branch.replace("_", "-")
    live_url = f"https://{display_name}.{default_domain}"

    if job_status != "SUCCEED":
        raise RuntimeError(f"Amplify deployment job {job_id} ended with status {job_status}")

    return {
        "provider": "amplify",
        "liveUrl": live_url,
        "websiteUrl": live_url,
        "amplifyAppId": app_id,
        "amplifyAppName": app_meta.get("amplifyAppName", ""),
        "amplifyBranch": branch,
        "amplifyJobId": job_id,
        "amplifyJobStatus": job_status,
        "amplifyDedicatedApp": dedicated,
        "status": "deployed",
    }


def _wait_for_job(client, app_id: str, branch: str, job_id: str) -> str:
    deadline = time.time() + _JOB_WAIT_SECONDS
    status = "PENDING"
    while time.time() < deadline:
        job = client.get_job(appId=app_id, branchName=branch, jobId=job_id)["job"]["summary"]
        status = job.get("status", "PENDING")
        if status in ("SUCCEED", "FAILED", "CANCELLED"):
            break
        time.sleep(_JOB_POLL_INTERVAL)
    return status


def _prepare_html(
    html: str,
    *,
    project: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project_id: str,
    app_name: str,
    s3_backup_url: str = "",
) -> str:
    live_url = s3_backup_url or f"https://d1a9ighcp3dlyg.cloudfront.net/live/{project_id}/index.html"
    page_html = post_process_production_html(
        html,
        project=project,
        tenant_config=tenant_config,
        live_url=live_url,
    )
    runtime_config = build_client_runtime_config(
        tenant_config=tenant_config,
        app_name=app_name,
        project=project,
        extra={"hosting": "amplify", "s3BackupUrl": s3_backup_url},
    )
    return inject_production_runtime(page_html, runtime_config)


def deploy_to_amplify(
    *,
    html: str,
    project_id: str,
    app_name: str,
    tenant_config: Dict[str, Any],
    plan_tier: str = "launch",
    amplify_app_id: Optional[str] = None,
    project: Optional[Dict[str, Any]] = None,
    s3_backup_url: str = "",
) -> Dict[str, Any]:
    """
    Deploy tenant web app to AWS Amplify Hosting (branch per app).
    S3 artifact should already exist — this publishes the same HTML to Amplify.
    """
    app_meta = resolve_or_create_amplify_app(
        app_name=app_name,
        project_id=project_id,
        tenant_config=tenant_config,
        amplify_app_id=amplify_app_id,
    )
    app_id = app_meta["amplifyAppId"]
    dedicated = bool(app_meta.get("dedicated"))
    branch = _branch_name(plan_tier, project_id, dedicated_app=dedicated)
    project = project or {}
    page_html = _prepare_html(
        html,
        project=project,
        tenant_config=tenant_config,
        project_id=project_id,
        app_name=app_name,
        s3_backup_url=s3_backup_url,
    )

    client = _amplify_client()
    try:
        client.create_branch(
            appId=app_id,
            branchName=branch,
            description=f"Zappora {plan_tier} — {app_name}",
            enableAutoBuild=False,
            stage="PRODUCTION",
        )
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code not in ("EntityAlreadyExistsException",):
            logger.warning("Amplify create_branch: %s", exc)

    deployment = client.create_deployment(appId=app_id, branchName=branch)
    job_id = deployment["jobId"]
    upload_url = deployment["zipUploadUrl"]

    import urllib.request

    request = urllib.request.Request(
        upload_url,
        data=_build_zip(page_html),
        method="PUT",
        headers={"Content-Type": "application/zip"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        if response.status not in (200, 201, 204):
            raise RuntimeError(f"Amplify zip upload failed: HTTP {response.status}")

    client.start_deployment(appId=app_id, branchName=branch, jobId=job_id)
    job_status = _wait_for_job(client, app_id, branch, job_id)
    default_domain = client.get_app(appId=app_id)["app"]["defaultDomain"]
    branch_meta = client.get_branch(appId=app_id, branchName=branch)["branch"]
    display_name = branch_meta.get("displayName") or branch.replace("_", "-")
    live_url = f"https://{display_name}.{default_domain}"

    if job_status != "SUCCEED":
        raise RuntimeError(f"Amplify deployment job {job_id} ended with status {job_status}")

    return {
        "provider": "amplify",
        "liveUrl": live_url,
        "websiteUrl": live_url,
        "amplifyAppId": app_id,
        "amplifyAppName": app_meta.get("amplifyAppName", ""),
        "amplifyBranch": branch,
        "amplifyJobId": job_id,
        "amplifyJobStatus": job_status,
        "amplifyDedicatedApp": dedicated,
        "s3BackupUrl": s3_backup_url,
        "cloudFrontUrl": s3_backup_url,
        "status": "deployed",
    }
