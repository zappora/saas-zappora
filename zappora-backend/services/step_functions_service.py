"""
Step Functions integration for Zappora production pipelines.

- sf1-zappora-preview-pipeline-final  → app preview generation
- sf2-production-deployment           → post-payment production deployment
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

from services.deployments_service import get_deployment

import boto3
from botocore.exceptions import ClientError

from services.artifact_service import resolve_public_artifacts, merge_deployment_artifacts
from services.aws_resources import production_pipeline_version, production_state_machine_arn, state_machine_arn


def _client():
    return boto3.client("stepfunctions")


def _sanitize_execution_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "-", value)[:64]
    return cleaned or f"deploy-{uuid.uuid4().hex[:12]}"


def start_preview_pipeline(payload: Union[Dict[str, Any], List[Any]], execution_name: Optional[str] = None) -> Dict[str, Any]:
    name = _sanitize_execution_name(execution_name or f"preview-{uuid.uuid4().hex[:12]}")
    response = _client().start_execution(
        stateMachineArn=state_machine_arn("preview"),
        name=name,
        input=json.dumps(payload),
    )
    return {
        "executionArn": response["executionArn"],
        "startDate": response["startDate"].isoformat(),
        "deploymentId": name,
        "jobId": name,
    }


def start_production_deployment(
    payload: Dict[str, Any],
    execution_name: Optional[str] = None,
    *,
    pipeline_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Direct Step Functions start — used by sf2-trigger Lambda consumer."""
    version = (pipeline_version or payload.get("pipelineVersion") or production_pipeline_version()).lower()
    if version not in ("v1", "v2"):
        version = "v2"
    sm_arn = state_machine_arn("production_v1" if version == "v1" else "production_v2")
    # Never allow legacy env/config to route v2 starts to the v1 monolith state machine.
    if version == "v2" and "sf2-production-deployment-v2" not in sm_arn:
        sm_arn = production_state_machine_arn()
    name = _sanitize_execution_name(execution_name or f"prod-{uuid.uuid4().hex[:12]}")
    enriched = {**payload, "deploymentId": name, "pipelineVersion": version}
    response = _client().start_execution(
        stateMachineArn=sm_arn,
        name=name,
        input=json.dumps(enriched),
    )
    return {
        "executionArn": response["executionArn"],
        "startDate": response["startDate"].isoformat(),
        "deploymentId": name,
        "pipelineVersion": version,
        "stateMachineArn": sm_arn,
    }


def _lift_v2_deploy_summary(output: Dict[str, Any]) -> Dict[str, Any]:
    """SF2 v2 nests the DeployWeb summary under stage.result.summary; expose liveUrl etc. at top level.

    Without this, status polling finds no liveUrl and falls back to the SF1 preview URL.
    """
    summary = (((output.get("stage") or {}).get("result") or {}).get("summary")) or {}
    if not isinstance(summary, dict):
        return output
    lifted = dict(output)
    for key in ("liveUrl", "websiteUrl", "amplifyAppId", "amplifyAppName", "dashboardUrl"):
        if summary.get(key) and not lifted.get(key):
            lifted[key] = summary[key]
    if lifted.get("liveUrl") and not lifted.get("websiteUrl"):
        lifted["websiteUrl"] = lifted["liveUrl"]
    if lifted.get("liveUrl") and not lifted.get("dashboardUrl"):
        lifted["dashboardUrl"] = f"{lifted['liveUrl'].rstrip('/')}/admin"
    return lifted


def _parse_output(raw_output: str) -> Dict[str, Any]:
    if not raw_output:
        return {}
    try:
        parsed = json.loads(raw_output)
        return _lift_v2_deploy_summary(parsed) if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"raw": raw_output}


def _sf2_v2_stages(status: str) -> List[Dict[str, Any]]:
    """SF2 distributed v2 pipeline stages for deployment polling UI."""
    labels = [
        ("sf2-stage-planning", "Planning & Compliance"),
        ("sf2-qa-spec", "QA: Spec Gate"),
        ("sf2-stage-ir", "IR & Identity"),
        ("sf2-stage-backend", "Backend Provision"),
        ("sf2-qa-backend", "QA: Backend Gate"),
        ("sf2-stage-frontend", "Frontend Generation"),
        ("sf2-qa-frontend", "QA: Frontend Gate"),
        ("sf2-stage-infra", "Infrastructure"),
        ("sf2-stage-deploy-web", "Deploy Web (Next.js)"),
        ("sf2-stage-deploy-mobile", "Build Mobile (Expo)"),
        ("sf2-qa-production", "QA: Production Gate"),
        ("sf2-stage-finalize", "Finalize & Manifest"),
    ]
    return _build_stage_progress(labels, status)


def _sf2_stages(status: str) -> List[Dict[str, Any]]:
    """SF2 Hybrid Production pipeline stages for deployment polling UI."""
    labels = [
        ("load_config", "Load Project Config"),
        ("segregate", "Plan & Feature Segregation"),
        ("compliance", "Compliance Zone Routing"),
        ("ir", "Finalize Production IR"),
        ("identity", "Generate Unique App Identity"),
        ("ui", "UI Compiler"),
        ("backend", "Backend Build"),
        ("scale", "Apply Scale Profile"),
        ("infra", "Provision Infrastructure"),
        ("web", "Deploy Web"),
        ("mobile", "Build Mobile"),
        ("store_gate", "Store Readiness Gate"),
        ("live", "Deploy Production"),
    ]
    return _build_stage_progress(labels, status)


def _build_stage_progress(labels: List[tuple], status: str) -> List[Dict[str, Any]]:
    stages: List[Dict[str, Any]] = []
    total = len(labels)
    for idx, (stage_id, label) in enumerate(labels):
        if status == "SUCCEEDED":
            stage_status = "completed"
            percent = 100
        elif status == "FAILED":
            stage_status = "failed" if idx == total - 1 else "completed"
            percent = 100 if stage_status == "completed" else 0
        elif status == "RUNNING":
            progress_idx = min(int(total * 0.45), total - 2)
            if idx < progress_idx:
                stage_status = "completed"
            elif idx == progress_idx:
                stage_status = "in_progress"
            else:
                stage_status = "pending"
            percent = 100 if stage_status == "completed" else (50 if stage_status == "in_progress" else 0)
        else:
            stage_status = "pending"
            percent = 0
        stages.append({"id": stage_id, "label": label, "status": stage_status, "percent": percent})
    return stages


_TERMINAL_DEPLOYMENT_STATUSES = frozenset({"ready", "live", "completed", "succeeded"})


def is_deployment_complete(status: str) -> bool:
    return (status or "").lower() in _TERMINAL_DEPLOYMENT_STATUSES


def normalize_deployment_status(status: str) -> str:
    """Map pipeline/DynamoDB statuses to the UI completion token."""
    lowered = (status or "").lower()
    if lowered in _TERMINAL_DEPLOYMENT_STATUSES:
        return "ready"
    if lowered in ("deploying", "running", "queued"):
        return lowered
    if lowered == "failed":
        return "failed"
    return lowered or "queued"


def _infer_status_from_record(record: Optional[Dict[str, Any]]) -> Optional[str]:
    if not record:
        return None
    stored = (record.get("status") or "").lower()
    if is_deployment_complete(stored):
        return "ready"
    percent = int(record.get("percent") or 0)
    stages = record.get("stages") or []
    finalize_done = any(
        (entry.get("stage") or "") == "sf2-stage-finalize" and (entry.get("status") or "") == "completed"
        for entry in stages
    )
    if finalize_done and percent >= 100:
        return "ready"
    return None


def _stages_from_dynamodb(deployment_id: str, fallback_status: str) -> Optional[List[Dict[str, Any]]]:
    record = get_deployment(deployment_id)
    if not record:
        return None
    stages = record.get("stages")
    if isinstance(stages, list) and stages:
        sf_done = fallback_status == "SUCCEEDED" or _infer_status_from_record(record) == "ready"
        normalized = []
        for index, entry in enumerate(stages):
            stage_name = entry.get("stage", "")
            entry_status = entry.get("status", "completed")
            if sf_done:
                stage_status = "completed"
                percent = 100
            elif entry_status == "failed":
                stage_status = "failed"
                percent = 0
            elif entry_status == "completed":
                stage_status = "completed"
                percent = 100
            else:
                stage_status = "pending"
                percent = 0
            normalized.append({
                "id": stage_name,
                "label": stage_name.replace("sf2-", "").replace("-", " ").title(),
                "status": stage_status,
                "percent": percent,
            })
        if sf_done and normalized:
            normalized[-1]["status"] = "completed"
            normalized[-1]["percent"] = 100
        return normalized
    return None


def resolve_effective_execution_arn(deployment_id: str, stored_arn: str = "") -> str:
    """
    Return the Step Functions execution ARN that actually exists for a deployment.

    Repairs legacy records that point at the v1 state machine while v2 ran the job.
    """
    client = _client()
    candidates: List[str] = []
    for value in (stored_arn, resolve_execution_arn(deployment_id)):
        if value and value not in candidates:
            candidates.append(value)
    for kind in ("production_v2", "production_v1"):
        candidate = f"{state_machine_arn(kind).replace(':stateMachine:', ':execution:')}:{deployment_id}"
        if candidate not in candidates:
            candidates.append(candidate)

    best_running = ""
    best_succeeded = ""
    for arn in candidates:
        try:
            response = client.describe_execution(executionArn=arn)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("ExecutionDoesNotExist", "ResourceNotFoundException"):
                continue
            raise RuntimeError(exc.response["Error"]["Message"]) from exc
        status = response.get("status", "")
        if status == "SUCCEEDED" and not best_succeeded:
            best_succeeded = arn
        elif status == "RUNNING" and not best_running:
            best_running = arn

    if best_succeeded:
        return best_succeeded
    if best_running:
        return best_running
    return candidates[0] if candidates else resolve_execution_arn(deployment_id)


def _default_stages(status: str) -> List[Dict[str, Any]]:
    labels = [
        ("workspace", "Workspace Created"),
        ("subscription", "Subscription Verified"),
        ("tenant", "Tenant Created"),
        ("step_functions", "AWS Step Functions Started"),
        ("amplify", "Amplify Ready"),
        ("lambda", "Lambda Ready"),
        ("dynamo", "DynamoDB Ready"),
        ("cloudfront", "CloudFront Ready"),
    ]
    stages: List[Dict[str, Any]] = []
    for stage_id, label in labels:
        if status == "SUCCEEDED":
            stage_status = "completed"
            percent = 100
        elif status == "FAILED":
            stage_status = "failed" if stage_id == "cloudfront" else "completed"
            percent = 100 if stage_status == "completed" else 0
        elif status == "RUNNING":
            stage_status = "in_progress" if stage_id == "step_functions" else (
                "completed" if labels.index((stage_id, label)) < 3 else "pending"
            )
            percent = 45 if stage_status == "in_progress" else (100 if stage_status == "completed" else 0)
        else:
            stage_status = "pending"
            percent = 0
        stages.append({"id": stage_id, "label": label, "status": stage_status, "percent": percent})
    return stages


def _isoformat(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _prefer_working_url(output: Dict[str, Any], artifacts: Optional[Dict[str, Any]] = None) -> str:
    """Pick the production live URL — Amplify tenant app beats SF1 preview CloudFront."""
    artifacts = artifacts or {}
    candidates = [
        output.get("liveUrl"),
        output.get("websiteUrl"),
        artifacts.get("liveUrl"),
        artifacts.get("websiteUrl"),
        output.get("url"),
        output.get("previewUrl"),
        artifacts.get("previewUrl"),
    ]
    amplify_url = ""
    production_cloudfront = ""
    preview_cloudfront = ""
    fallback = ""
    for value in candidates:
        if not isinstance(value, str) or not value.strip().startswith("http"):
            continue
        url = value.strip()
        if "amplifyapp.com" in url:
            amplify_url = amplify_url or url
            continue
        if "cloudfront.net" in url:
            if "/previews/" in url:
                preview_cloudfront = preview_cloudfront or url
            else:
                production_cloudfront = production_cloudfront or url
            continue
        if ".zappora.app" in url:
            continue
        fallback = fallback or url
    return amplify_url or production_cloudfront or fallback or preview_cloudfront or _live_domain_from_output(output, "")


def _live_domain_from_output(output: Dict[str, Any], website_url: str = "") -> str:
    """Return a displayable live domain string; never a nested domain object."""
    for key in ("liveDomain", "liveUrl", "url", "websiteUrl"):
        value = output.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = value.get("liveDomain") or value.get("customDomain") or value.get("purchasedDomain")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    domain = output.get("domain")
    if isinstance(domain, str) and domain.strip():
        return domain.strip()
    if isinstance(domain, dict):
        nested = domain.get("liveDomain") or domain.get("customDomain") or domain.get("purchasedDomain")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return website_url or ""


def describe_deployment(execution_arn: str, *, deployment_id: str = "", stored_record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    deployment_id = deployment_id or execution_arn.rsplit(":", 1)[-1]
    stored_record = stored_record if stored_record is not None else get_deployment(deployment_id)
    try:
        response = _client().describe_execution(executionArn=execution_arn)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("ExecutionDoesNotExist", "ResourceNotFoundException"):
            deployment_id = execution_arn.rsplit(":", 1)[-1]
            return {
                "deploymentId": deployment_id,
                "id": deployment_id,
                "executionArn": execution_arn,
                "status": "queued",
                "percent": 2,
                "estimatedSecondsRemaining": 180,
                "stages": _default_stages("RUNNING"),
                "domain": {"liveDomain": "", "apiUrl": ""},
                "artifacts": {"websiteUrl": "", "dashboardUrl": "/dashboard/dashboard.html", "amplifyAppId": ""},
                "startedAt": None,
                "completedAt": None,
            }
        raise RuntimeError(exc.response["Error"]["Message"]) from exc

    status = response.get("status", "UNKNOWN")
    output = _parse_output(response.get("output") or "")
    execution_input = _parse_output(response.get("input") or "")
    deployment_id = execution_arn.rsplit(":", 1)[-1]

    if status in ("FAILED", "TIMED_OUT", "ABORTED") and not output.get("success"):
        failure_error = response.get("cause") or response.get("error") or output.get("error") or "Production deployment failed."
        output = {
            **output,
            "success": False,
            "status": "failed",
            "error": failure_error,
        }

    pipeline_version = output.get("pipelineVersion") or execution_input.get("pipelineVersion") or "v2"
    db_stages = _stages_from_dynamodb(deployment_id, status)
    if db_stages:
        stage_list = db_stages
    elif pipeline_version == "v2" or output.get("pipelineVersion") == "v2":
        stage_list = _sf2_v2_stages(status)
    elif output.get("stages") or output.get("ir"):
        stage_list = _sf2_stages(status)
    else:
        stage_list = _default_stages(status)

    mapped_status = {
        "RUNNING": "deploying",
        "SUCCEEDED": "ready",
        "FAILED": "failed",
        "TIMED_OUT": "failed",
        "ABORTED": "failed",
    }.get(status, "queued")
    if mapped_status == "queued":
        inferred = _infer_status_from_record(stored_record)
        if inferred:
            mapped_status = inferred
            status = "SUCCEEDED"

    percent = 100 if mapped_status == "ready" else (65 if mapped_status == "deploying" else 0)
    if mapped_status == "ready" and int((stored_record or {}).get("percent") or 0) >= 100:
        percent = 100
    raw_artifacts = output.get("artifacts") if isinstance(output.get("artifacts"), dict) else {}
    live_url = output.get("liveUrl") or output.get("websiteUrl") or output.get("url") or ""
    app_name = ""
    project_id = ""
    if isinstance(output.get("ir"), dict):
        app_name = output["ir"].get("appName", "")
        project_id = output["ir"].get("projectId", "")
    if not project_id:
        project_id = (
            execution_input.get("project_id")
            or execution_input.get("projectId")
            or ((execution_input.get("workspace") or {}).get("primaryApp") or {}).get("appId")
            or ""
        )
    if not app_name:
        app_name = execution_input.get("appName") or (execution_input.get("preview") or {}).get("appName") or ""
    resolved_artifacts = merge_deployment_artifacts(raw_artifacts, project_id=project_id, app_name=app_name or "app")
    preview_from_input = (
        (execution_input.get("preview") or {}).get("previewUrl")
        or ((execution_input.get("workspace") or {}).get("primaryApp") or {}).get("previewUrl")
        or ""
    )
    website_url = _prefer_working_url(
        {**output, "previewUrl": output.get("previewUrl") or preview_from_input},
        resolved_artifacts,
    )
    api_url = output.get("apiUrl") or output.get("tenant", {}).get("apiUrl") or ""
    if api_url and "execute-api" in api_url:
        pass
    elif not website_url and preview_from_input:
        website_url = preview_from_input
    artifacts = {
        "websiteUrl": website_url,
        "liveUrl": website_url,
        "apiUrl": api_url,
        "dashboardUrl": output.get("dashboardUrl") or "/dashboard/dashboard.html",
        "amplifyAppId": output.get("amplifyAppId") or "",
        "androidApkUrl": resolved_artifacts.get("androidApkUrl", ""),
        "androidAabUrl": resolved_artifacts.get("androidAabUrl", ""),
        "expoSourceZipUrl": resolved_artifacts.get("expoSourceZipUrl", ""),
        "androidBuildStatus": resolved_artifacts.get("androidBuildStatus", output.get("androidBuildStatus", "")),
        "iosBuildUrl": resolved_artifacts.get("iosBuildUrl", ""),
        "bundleIds": output.get("bundleIds") or {},
        "previewUrl": output.get("previewUrl") or preview_from_input,
    }
    domain = {
        "liveDomain": website_url,
        "apiUrl": output.get("apiUrl") or "",
    }

    return {
        "deploymentId": deployment_id,
        "id": deployment_id,
        "executionArn": execution_arn,
        "status": mapped_status,
        "percent": percent,
        "estimatedSecondsRemaining": 0 if mapped_status == "ready" else 120,
        "stages": stage_list,
        "pipelineVersion": pipeline_version,
        "domain": domain,
        "artifacts": artifacts,
        "projectId": project_id,
        "appName": app_name,
        "startedAt": _isoformat(response.get("startDate")),
        "completedAt": _isoformat(response.get("stopDate")),
    }


def resolve_execution_arn(deployment_id: str) -> str:
    if deployment_id.startswith("arn:aws:states:"):
        return deployment_id

    from services.aws_resources import region as aws_region, state_machine_arn

    region = aws_region()
    client = _client()
    for kind in ("production_v2", "production_v1"):
        candidate = f"{state_machine_arn(kind).replace(':stateMachine:', ':execution:')}:{deployment_id}"
        try:
            client.describe_execution(executionArn=candidate)
            return candidate
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code not in ("ExecutionDoesNotExist", "ResourceNotFoundException"):
                raise

    return f"{production_state_machine_arn().replace(':stateMachine:', ':execution:')}:{deployment_id}"
