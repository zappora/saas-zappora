#!/usr/bin/env python3
"""Re-finalize a broken preview HTML object on S3 (mustache / dashboard leaks)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--message-id", help="SF1 messageId (filename without .html)")
    parser.add_argument("--url", help="Full preview CloudFront URL")
    parser.add_argument("--app-name", default="My Business")
    parser.add_argument("--color", default="#7c3aed")
    args = parser.parse_args()

    from services.artifact_service import PREVIEW_BUCKET, canonical_preview_url, resolve_preview_key_from_url
    from services.preview_html_service import (
        _strip_runtime_for_check,
        finalize_preview_html,
        preview_quality_issues,
    )
    from services.preview_proxy_service import fetch_preview_html

    import boto3

    if args.url:
        url = canonical_preview_url(args.url.strip())
        message_id = args.message_id or Path(url).stem
    elif args.message_id:
        message_id = args.message_id.strip()
        url = canonical_preview_url(f"https://d1a9ighcp3dlyg.cloudfront.net/previews/{message_id}.html")
    else:
        print("Provide --message-id or --url", file=sys.stderr)
        return 1

    raw = fetch_preview_html(url)
    before = preview_quality_issues(raw)
    project = {"appName": args.app_name, "color": args.color}
    config = {
        "appName": args.app_name,
        "color": args.color,
        "jobId": message_id,
        "businessConfiguration": {"businessName": args.app_name, "businessCategory": "Beauty & Wellness"},
    }
    final = finalize_preview_html(raw, project=project, preview_url=url, runtime_config=config)
    after = preview_quality_issues(_strip_runtime_for_check(final))
    key = resolve_preview_key_from_url(url) or f"previews/{message_id}.html"
    boto3.client("s3").put_object(
        Bucket=PREVIEW_BUCKET,
        Key=key,
        Body=final.encode("utf-8"),
        ContentType="text/html; charset=utf-8",
        CacheControl="no-store",
    )
    print(json.dumps({"previewUrl": url, "s3Key": key, "issuesBefore": before, "issuesAfter": after}, indent=2))
    return 0 if not after else 1


if __name__ == "__main__":
    raise SystemExit(main())
