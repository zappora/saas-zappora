#!/usr/bin/env python3
"""Hotfix live HTML: re-finalize with pipeline fixes and redeploy (no Bedrock)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

import boto3

from services.artifact_service import PREVIEW_BUCKET, PREVIEW_CLOUDFRONT_DOMAIN, _s3
from services.runtime_config import build_client_runtime_config
from services.web_deploy_service import inject_production_runtime, post_process_production_html

PROJECT_ID = "app_bac0b6d8eaa0"
LIVE_KEY = f"live/{PROJECT_ID}/index.html"

project = {
    "appName": "ZAry",
    "projectId": PROJECT_ID,
    "color": "#7c3aed",
    "businessCategory": "Beauty & Wellness",
    "organization": {"phone": "8668545216", "address": "pune", "email": "hello@zary.in"},
    "workspace": {"country": "India", "businessCategory": "Beauty & Wellness", "city": "Pune"},
}
tenant_config = {
    "tenantId": "tenant_zary",
    "apiUrl": "https://unqwouw33f.execute-api.us-east-1.amazonaws.com/api/v1/apps/tenant_zary",
    "vertical": "beauty",
    "planId": "growth",
    "brandColor": "#7c3aed",
    "businessConfiguration": project["organization"] | {"businessName": "ZAry", "city": "Pune"},
}

s3 = _s3()
raw = s3.get_object(Bucket=PREVIEW_BUCKET, Key=LIVE_KEY)["Body"].read().decode("utf-8", errors="replace")
live_url = f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/{LIVE_KEY}"
html = post_process_production_html(raw, project=project, tenant_config=tenant_config, live_url=live_url)
runtime = build_client_runtime_config(project=project, tenant_config=tenant_config, app_name="ZAry")
html = inject_production_runtime(html, runtime)
s3.put_object(
    Bucket=PREVIEW_BUCKET,
    Key=LIVE_KEY,
    Body=html.encode("utf-8"),
    ContentType="text/html; charset=utf-8",
)
cf = boto3.client("cloudfront", region_name="us-east-1")
cf.create_invalidation(
    DistributionId="E3HXZ25EHIYOJP",
    InvalidationBatch={
        "Paths": {"Quantity": 1, "Items": [f"/live/{PROJECT_ID}/*"]},
        "CallerReference": f"hotfix-{PROJECT_ID}",
    },
)
print(f"Hotfixed {LIVE_KEY} ({len(html)} bytes)")
