"""Deploy SF2 Architecture 2 Next.js static export to Amplify + S3."""

from __future__ import annotations

import io
import json
import logging
import os
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

import boto3

from services.amplify_hosting_service import deploy_static_zip_to_amplify
from services.artifact_service import PREVIEW_BUCKET
from services.runtime_config import build_client_runtime_config
from services.web_deploy_service import inject_production_runtime, post_process_production_html

logger = logging.getLogger(__name__)


def _upload_monorepo_source(project_id: str, source_zip: bytes) -> str:
    key = f"artifacts/{project_id}/monorepo/source.zip"
    try:
        boto3.client("s3").put_object(
            Bucket=PREVIEW_BUCKET,
            Key=key,
            Body=source_zip,
            ContentType="application/zip",
        )
        return f"s3://{PREVIEW_BUCKET}/{key}"
    except Exception as exc:
        logger.warning("Monorepo source upload failed: %s", exc)
        return ""


def tenant_web_dist_dir() -> Optional[Path]:
    """Prebuilt tenant-web `out/`: env override, Lambda package copy, then local repo build."""
    candidates = [
        os.environ.get("TENANT_WEB_DIST_DIR", ""),
        str(Path(__file__).resolve().parents[1] / "tenant_web_dist"),
        str(Path(__file__).resolve().parents[2] / "tenant-web" / "out"),
    ]
    for candidate in candidates:
        if candidate and (Path(candidate) / "index.html").is_file():
            return Path(candidate)
    return None


def build_prebuilt_web_zip(dist_dir: Path, web_config: Dict[str, Any]) -> bytes:
    """Zip the prebuilt shell and replace its /config.json with this tenant's config."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(dist_dir.rglob("*")):
            rel = path.relative_to(dist_dir).as_posix()
            if path.is_file() and rel != "config.json":
                archive.write(path, rel)
        archive.writestr("config.json", json.dumps(web_config, indent=2))
    return buffer.getvalue()


def _legacy_static_zip(monorepo: Dict[str, Any], project: Dict[str, Any], tenant_config: Dict[str, Any], app_name: str) -> bytes:
    """Pre-M0 path: single runtime-injected index.html."""
    page_html = post_process_production_html(
        monorepo.get("staticHtml", ""),
        project=project,
        tenant_config=tenant_config,
        live_url=project.get("liveUrl") or "",
    )
    runtime_config = build_client_runtime_config(
        tenant_config=tenant_config,
        app_name=app_name,
        project=project,
        extra={
            "hosting": "amplify",
            "clientStack": monorepo.get("architectureName", "typescript-nextjs-expo"),
            "webFramework": "nextjs",
        },
    )
    page_html = inject_production_runtime(page_html, runtime_config)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", page_html)
        archive.writestr(
            "_next/static/chunks/manifest.json",
            '{"framework":"nextjs","export":true,"architecture":2}',
        )
    return buffer.getvalue()


def deploy_nextjs_web(
    *,
    monorepo: Dict[str, Any],
    project_id: str,
    app_name: str,
    tenant_config: Dict[str, Any],
    plan_tier: str = "launch",
    amplify_app_id: Optional[str] = None,
    project: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Deploy Architecture 2 web to Amplify: the prebuilt tenant-web shell plus this tenant's /config.json,
    or the legacy runtime-injected index.html when the shell is not packaged.
    """
    project = project or {}
    dist_dir = tenant_web_dist_dir()
    web_config = monorepo.get("webConfig")
    if dist_dir and web_config:
        static_zip = build_prebuilt_web_zip(dist_dir, web_config)
        web_shell = "prebuilt"
    else:
        logger.warning("Prebuilt tenant-web shell unavailable; deploying legacy single-page HTML.")
        static_zip = _legacy_static_zip(monorepo, project, tenant_config, app_name)
        web_shell = "legacy-html"

    source_uri = _upload_monorepo_source(project_id, monorepo.get("sourceZip", b""))

    amplify_result = deploy_static_zip_to_amplify(
        zip_bytes=static_zip,
        project_id=project_id,
        app_name=app_name,
        plan_tier=plan_tier,
        amplify_app_id=amplify_app_id,
        tenant_config=tenant_config,
    )
    return {
        **amplify_result,
        "framework": "nextjs",
        "webShell": web_shell,
        "architectureVersion": monorepo.get("architectureVersion", 2),
        "architectureName": monorepo.get("architectureName", "typescript-nextjs-expo"),
        "monorepoSourceS3": source_uri,
        "runtime": "production",
        "language": "typescript",
        "packages": monorepo.get("packages", []),
    }
