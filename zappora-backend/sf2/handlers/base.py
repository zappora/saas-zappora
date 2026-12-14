"""Shared handler utilities for SF2 distributed pipeline Lambdas."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Optional

from sf2.handler import _ensure_payment_verified
from sf2.pipeline_state import (
    checkpoint,
    init_pipeline,
    load_context,
    load_json,
    load_project,
    resolve_deployment_id,
    save_json,
    save_project,
    save_qa_report,
    save_text,
    stage_response,
)
from sf2.runtime_budget import bind_lambda_context, clear_budget
from sf2.web_deploy_state import normalize_web_deploy_artifact

logger = logging.getLogger(__name__)


def _safe_deployment_id(event: Dict[str, Any]) -> str:
    """
    Safely extract deployment ID from event, returning 'unknown' on any error.
    
    This function wraps parse_event and resolve_deployment_id to handle
    any exceptions (invalid JSON, missing keys, etc.) gracefully.
    
    Args:
        event: Lambda event dict
        
    Returns:
        deployment_id string or 'unknown'
    """
    try:
        payload = parse_event(event)
        return resolve_deployment_id(payload)
    except Exception:
        logger.warning("Failed to resolve deployment ID from event")
        return "unknown"


def parse_event(event: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(event.get("body"), str):
        return json.loads(event["body"])
    if isinstance(event.get("Payload"), dict):
        return event["Payload"]
    return event


def load_state(deployment_id: str) -> Dict[str, Any]:
    """Reconstruct pipeline state from S3 artifacts."""
    planning = load_json(deployment_id, "planning.json", {})
    backend_doc = load_json(deployment_id, "backend.json", {})
    return {
        "project": load_project(deployment_id),
        "planning": planning,
        "segregation": planning.get("segregation", {}),
        "plan": planning.get("plan", {}),
        "plan_architecture": planning.get("plan_architecture", {}),
        "compliance": planning.get("compliance", {}),
        "kiro_spec": planning.get("kiro_spec", {}),
        "agent_swarm": planning.get("agent_swarm", {}),
        "supervisor_plan": planning.get("supervisor_plan", {}),
        "identity": load_json(deployment_id, "ir.json", {}).get("identity", {}),
        "ir": load_json(deployment_id, "ir.json", {}).get("ir", {}),
        "ui_result": load_json(deployment_id, "ir.json", {}).get("ui_result", {}),
        "backend": backend_doc,
        "tenant_config": backend_doc.get("tenant", {}),
        "production_html": load_json(deployment_id, "frontend.json", {}).get("production_html", ""),
        "agent_review": load_json(deployment_id, "frontend.json", {}).get("agent_review", {}),
        "infra": load_json(deployment_id, "infra.json", {}),
        **dict(
            zip(
                ("web_deploy", "live_url"),
                normalize_web_deploy_artifact(load_json(deployment_id, "web-deploy.json", {})),
            )
        ),
        "mobile_artifacts": load_json(deployment_id, "mobile-artifacts.json", {}),
        "monorepo": load_json(deployment_id, "monorepo-meta.json", {}),
        "quality_gate": load_json(deployment_id, "qa-reports/production.json", {}).get("qualityGate", {}),
    }


def run_stage_handler(
    event: Dict[str, Any],
    context: Any,
    *,
    stage_name: str,
    work: Callable[[Dict[str, Any], str], Dict[str, Any]],
    persist: Callable[[str, Dict[str, Any], Dict[str, Any]], list[str]],
    require_payment: bool = False,
) -> Dict[str, Any]:
    bind_lambda_context(context)
    try:
        payload = parse_event(event)
        deployment_id = resolve_deployment_id(payload)

        if payload.get("init") or not load_context(deployment_id):
            init_pipeline(deployment_id, payload)

        if require_payment:
            _ensure_payment_verified(payload)

        state = load_state(deployment_id)
        result = work(state, deployment_id)
        artifact_keys = persist(deployment_id, state, result)
        if not result.get("skipProgressCheckpoint"):
            checkpoint_status = result.get("checkpointStatus") or "deploying"
            checkpoint_percent = result.get("checkpointPercent")
            if stage_name == "sf2-stage-finalize":
                checkpoint_status = result.get("checkpointStatus") or "ready"
                checkpoint_percent = result.get("checkpointPercent", 100)
            checkpoint(
                deployment_id,
                stage_name,
                result.get("summary") or {},
                percent=checkpoint_percent,
                status=checkpoint_status,
            )
        return stage_response(deployment_id, success=True, summary=result.get("summary"), artifact_keys=artifact_keys)
    except PermissionError as exc:
        deployment_id = _safe_deployment_id(event)
        checkpoint(deployment_id, stage_name, {}, status="failed", error=str(exc), failed_stage=stage_name)
        return stage_response(deployment_id, success=False, error=str(exc))
    except Exception as exc:
        logger.exception("SF2_STAGE_FAILED %s", stage_name)
        deployment_id = _safe_deployment_id(event)
        checkpoint(deployment_id, stage_name, {}, status="failed", error=str(exc), failed_stage=stage_name)
        return stage_response(deployment_id, success=False, error=str(exc))
    finally:
        clear_budget()


def run_qa_handler(
    event: Dict[str, Any],
    context: Any,
    *,
    gate_name: str,
    gate_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
) -> Dict[str, Any]:
    bind_lambda_context(context)
    try:
        payload = parse_event(event)
        deployment_id = resolve_deployment_id(payload)
        state = load_state(deployment_id)
        report = gate_fn(state)
        
        # Ensure gate_fn returns a dict
        if not isinstance(report, dict):
            raise TypeError(f"QA gate {gate_name} must return a dict, got {type(report).__name__}")
        
        report_key = save_qa_report(deployment_id, gate_name, report)
        report["reportS3Key"] = report_key

        if not report.get("passed"):
            checkpoint(
                deployment_id,
                f"sf2-qa-{gate_name}",
                {"issues": report.get("issues", [])},
                status="failed",
                error=f"QA gate {gate_name} failed",
                failed_stage=f"sf2-qa-{gate_name}",
            )
            return stage_response(deployment_id, success=False, summary=report, error=report.get("issues", ["QA failed"])[0] if report.get("issues") else "QA failed")

        if gate_name == "production":
            # The deployed SF2 v2 ends at ProductionQA (no Finalize task), so this is where the record goes live.
            web = state.get("web_deploy") or {}
            live_url = state.get("live_url") or web.get("liveUrl") or web.get("websiteUrl") or ""
            checkpoint(
                deployment_id,
                f"sf2-qa-{gate_name}",
                {"passed": True, "liveUrl": live_url, "dashboardUrl": f"{live_url.rstrip('/')}/admin" if live_url else ""},
                status="ready",
                percent=100,
            )
        else:
            checkpoint(deployment_id, f"sf2-qa-{gate_name}", {"passed": True})
        return stage_response(deployment_id, success=True, summary=report, artifact_keys=[f"qa-reports/{gate_name}.json"])
    except Exception as exc:
        logger.exception("SF2_QA_FAILED %s", gate_name)
        deployment_id = _safe_deployment_id(event)
        return stage_response(deployment_id, success=False, error=str(exc))
    finally:
        clear_budget()
