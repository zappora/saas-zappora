#!/usr/bin/env python3
"""Regenerate a tenant production frontend via Bedrock Frontend agent and deploy to S3."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

import boto3

from services.artifact_service import PREVIEW_BUCKET, PREVIEW_CLOUDFRONT_DOMAIN
from services.runtime_config import build_client_runtime_config
from services.web_deploy_service import deploy_production_web, inject_production_runtime, post_process_production_html
from sf2.agents.swarm import run_frontend_agent, run_supervisor_plan
from sf2.kiro.engine import run_kiro_spec_pipeline


def _cloudfront_distribution_id() -> str:
    cfg_path = ROOT / "config" / "aws-production.json"
    if cfg_path.exists():
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        ids = data.get("cloudFrontDistributionIds") or []
        if ids:
            return str(ids[0])
    return os.environ.get("PREVIEW_CLOUDFRONT_DISTRIBUTION_ID", "E3HXZ25EHIYOJP")


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenerate tenant frontend with Bedrock agent")
    parser.add_argument("--project-id", default="app_bac0b6d8eaa0")
    parser.add_argument("--tenant-id", default="tenant_zary")
    parser.add_argument("--preview-url", default="")
    parser.add_argument("--api-url", default="https://unqwouw33f.execute-api.us-east-1.amazonaws.com/api/v1/apps/tenant_zary")
    parser.add_argument("--app-name", default="ZAry")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("SF2_BEDROCK_AGENTS_ENABLED", "true")
    os.environ.setdefault("AWS_PROFILE", "zappora")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

    preview_url = args.preview_url.strip()
    if not preview_url:
        s3 = boto3.client("s3", region_name="us-east-1")
        prefix = f"live/{args.project_id}/"
        try:
            live_obj = s3.get_object(Bucket=PREVIEW_BUCKET, Key=f"{prefix}index.html")
            live_html = live_obj["Body"].read().decode("utf-8", errors="replace")
            import re

            match = re.search(r'"previewUrl"\s*:\s*"([^"]+)"', live_html)
            if match:
                preview_url = match.group(1)
        except Exception:
            pass
    if not preview_url:
        preview_url = f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/live/{args.project_id}/index.html"

    project = {
        "appName": args.app_name,
        "app_name": args.app_name,
        "projectId": args.project_id,
        "project_id": args.project_id,
        "color": "#7c3aed",
        "prompt": f"Premium salon and spa in Pune — {args.app_name}. Customer booking site with services, memberships, bridal packages.",
        "businessCategory": "Beauty & Wellness",
        "planId": "growth",
        "platforms": ["web"],
        "organization": {
            "phone": "8668545216",
            "address": "pune",
            "email": "hello@zary.in",
            "companyName": args.app_name,
        },
        "workspace": {"country": "India", "businessCategory": "Beauty & Wellness", "city": "Pune"},
    }
    plan = {
        "planId": "growth_monthly",
        "name": "Growth",
        "features": [
            "auth",
            "booking",
            "payments",
            "crm",
            "analytics",
            "email",
            "whatsapp",
            "maps",
            "ai_assistant",
            "role_management",
        ],
    }
    tenant_config = {
        "tenantId": args.tenant_id,
        "apiUrl": args.api_url,
        "vertical": "beauty",
        "planId": "growth",
        "brandColor": "#7c3aed",
        "features": plan["features"],
        "businessConfiguration": {
            "businessName": args.app_name,
            "businessCategory": "Beauty & Wellness",
            "phone": "8668545216",
            "address": "pune",
            "email": "hello@zary.in",
            "city": "Pune",
        },
    }
    project["tenant_config"] = tenant_config

    print(f"[1/4] Kiro spec + supervisor plan for {args.app_name}...")
    kiro = run_kiro_spec_pipeline(project, plan, compliance={"vertical": "Beauty & Wellness"})
    supervisor = run_supervisor_plan(project, plan, kiro_spec=kiro)

    print(f"[2/4] Bedrock Frontend agent (preview ref: {preview_url[:80]}...)")
    frontend = run_frontend_agent(
        project,
        supervisor_plan=supervisor,
        kiro_spec=kiro,
        preview_url=preview_url,
        api_url=args.api_url,
        tenant_config=tenant_config,
    )
    html = frontend.get("html") or ""
    print(f"  source={frontend.get('source')} enhanced={frontend.get('enhanced')} bytes={len(html)}")

    if not html or len(html) < 3000:
        print("ERROR: Frontend agent returned insufficient HTML", file=sys.stderr)
        return 1

    live_url = f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/live/{args.project_id}/index.html"
    html = post_process_production_html(html, project=project, tenant_config=tenant_config, live_url=live_url)
    runtime_config = build_client_runtime_config(project=project, tenant_config=tenant_config, app_name=args.app_name)
    html = inject_production_runtime(html, runtime_config)

    out_path = ROOT / f"tmp-{args.project_id}-regenerated.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"[3/4] Wrote local preview: {out_path} ({len(html)} bytes)")

    if args.dry_run:
        print("Dry run — skipping S3 upload")
        return 0

    print(f"[4/4] Uploading to s3://{PREVIEW_BUCKET}/live/{args.project_id}/index.html")
    deploy_production_web(
        preview_url=preview_url,
        project_id=args.project_id,
        tenant_config=tenant_config,
        app_name=args.app_name,
        production_html=html,
        project=project,
    )

    dist_id = _cloudfront_distribution_id()
    cf = boto3.client("cloudfront", region_name="us-east-1")
    cf.create_invalidation(
        DistributionId=dist_id,
        InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": [f"/live/{args.project_id}/*"]},
            "CallerReference": f"regen-{args.project_id}-{os.getpid()}",
        },
    )
    print(f"CloudFront invalidation submitted on {dist_id}")
    print(f"LIVE: {live_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
