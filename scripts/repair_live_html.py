"""Re-finalize and upload live HTML from SF1 preview (one-off repair)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

from services.preview_proxy_service import fetch_clean_preview_html
from services.web_deploy_service import inject_production_runtime, post_process_production_html
from services.runtime_config import build_client_runtime_config
from services.artifact_service import PREVIEW_BUCKET, _s3

PREVIEW_URL = "https://d1a9ighcp3dlyg.cloudfront.net/previews/1789297337550-a5450ca6.html"
PROJECT_ID = "app_58d8700e5984"
LIVE_KEY = f"live/{PROJECT_ID}/index.html"

project = {
    "appName": "Test/13/9/26",
    "color": "#8a3293",
    "organization": {
        "phone": "+918668545216",
        "address": "Canal road Lane no 7 house no 26 saraswati niwas ground floor falt no 01\nKarvenagar",
        "companyName": "Test/13/9/26",
    },
    "workspace": {"country": "India", "businessCategory": "Beauty & Wellness"},
    "projectId": PROJECT_ID,
}
tenant_config = {
    "tenantId": "tenant_test-13-9-26",
    "apiUrl": "https://a98tu4d6c9.execute-api.us-east-1.amazonaws.com/api/v1/apps/tenant_test-13-9-26",
    "vertical": "beauty",
    "planId": "launch",
    "features": ["auth", "analytics", "email", "payments", "booking", "crm", "whatsapp", "maps"],
}
live_url = f"https://d1a9ighcp3dlyg.cloudfront.net/{LIVE_KEY}"

preview = fetch_clean_preview_html(PREVIEW_URL)
html = post_process_production_html(
    preview,
    project=project,
    tenant_config=tenant_config,
    live_url=live_url,
)
runtime_config = build_client_runtime_config(
    project=project,
    tenant_config=tenant_config,
    app_name=project["appName"],
)
html = inject_production_runtime(html, runtime_config)

_s3().put_object(
    Bucket=PREVIEW_BUCKET,
    Key=LIVE_KEY,
    Body=html.encode("utf-8"),
    ContentType="text/html; charset=utf-8",
)
print(f"Uploaded repaired HTML to s3://{PREVIEW_BUCKET}/{LIVE_KEY} ({len(html)} bytes)")
