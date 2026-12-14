"""SF2 stage: GenerateUniqueAppIdentity → FinalizeProductionIR → UICompiler."""

from __future__ import annotations

import os
from typing import Any, Dict

from compilers.ir_builder import compile_ui, finalize_production_ir
from identity.app_identity import generate_app_identity


def run_ir_compile(state: Dict[str, Any]) -> Dict[str, Any]:
    project = state["project"]
    plan = state["plan"]
    compliance = state["compliance"]
    plan_architecture = state["plan_architecture"]
    kiro_spec = state.get("kiro_spec") or {}

    identity = generate_app_identity(
        project,
        plan,
        project_id=project.get("project_id") or project.get("projectId") or "",
        cloudfront_domain=plan_architecture.get("hosting", {}).get("cloudFrontDomain")
        or os.environ.get("PREVIEW_CLOUDFRONT_DOMAIN", "d1a9ighcp3dlyg.cloudfront.net"),
    )

    ir = finalize_production_ir(project, plan, compliance, identity)
    ir["kiro"] = kiro_spec
    ir["planArchitecture"] = plan_architecture
    ir["platforms"] = state["segregation"]["platforms"]

    ui_result = compile_ui(ir)
    ir["ui"] = ui_result

    return {
        "identity": identity,
        "ir": ir,
        "ui_result": ui_result,
    }
