#!/usr/bin/env python3
"""
One-shot: re-inject production runtime (v10) + auth config for all live tenant apps.

- Reads zappora-tenants (status=live)
- Re-finalizes HTML from S3 live/{project_id}/index.html (or current live URL)
- Uploads S3 backup + optional Amplify zip deploy (dedicated tenant apps only)
- sync_tenant_oauth_rbac for each live URL

Does NOT touch the Zappora SaaS platform Amplify app (zappora.co / git-connected hosting).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))


def _load_production_config_early() -> Dict[str, Any]:
    cfg_path = ROOT / "config" / "aws-production.json"
    if cfg_path.exists():
        return json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    return {}


def _bootstrap_platform_env() -> None:
    data = _load_production_config_early()
    cognito = data.get("cognito") or {}
    os.environ.setdefault("COGNITO_USER_POOL_ID", str(cognito.get("userPoolId") or ""))
    os.environ.setdefault("COGNITO_APP_CLIENT_ID", str(cognito.get("appClientId") or ""))
    os.environ.setdefault("COGNITO_REGION", str(cognito.get("region") or data.get("region") or "us-east-1"))
    os.environ.setdefault("AWS_REGION", str(data.get("region") or "us-east-1"))


_bootstrap_platform_env()

import boto3

from services.artifact_service import PREVIEW_BUCKET, PREVIEW_CLOUDFRONT_DOMAIN, _s3
from services.cognito_oauth_service import sync_tenant_oauth_rbac
from services.provisioned_access import get_provisioned_access
from services.web_deploy_service import (
    PRODUCTION_RUNTIME_VERSION,
    inject_production_runtime,
    post_process_production_html,
)
from tenant_runtime.repository import get_tenant, put_tenant

# Platform marketing / builder — git-connected; never zip-deploy from this script.
PLATFORM_AMPLIFY_APP_IDS = frozenset(
    {
        "d20kfrefzf4l9a",  # zappora.co (config/aws-production.json amplify.appId)
    }
)
PLATFORM_HOST_PATTERNS = (
    re.compile(r"^https?://(www\.)?zappora\.co", re.I),
    re.compile(r"^https?://[^/]*zappora-saas", re.I),
)


def _load_production_config() -> Dict[str, Any]:
    return _load_production_config_early()


def _cloudfront_distribution_id() -> str:
    data = _load_production_config()
    ids = (data.get("cloudFront") or {}).get("distributionIds") or []
    return str(ids[0]) if ids else "E3HXZ25EHIYOJP"


def _scan_live_tenants(table_name: str) -> List[Dict[str, Any]]:
    table = boto3.resource("dynamodb").Table(table_name)
    items: List[Dict[str, Any]] = []
    scan_kwargs: Dict[str, Any] = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items") or [])
        token = response.get("LastEvaluatedKey")
        if not token:
            break
        scan_kwargs["ExclusiveStartKey"] = token
    live = [i for i in items if (i.get("status") or "").lower() == "live"]
    return live


def _is_platform_host(url: str) -> bool:
    u = (url or "").strip()
    if not u:
        return False
    return any(p.match(u) for p in PLATFORM_HOST_PATTERNS)


def _tenant_config(item: Dict[str, Any]) -> Dict[str, Any]:
    tenant_id = item["tenant_id"]
    identity = item.get("identity") or {}
    org = identity.get("organization") or {}
    return {
        "tenantId": tenant_id,
        "apiUrl": item.get("api_url") or "",
        "planId": item.get("plan_id") or "launch",
        "vertical": item.get("vertical") or "business",
        "features": list(item.get("features") or []),
        "modules": item.get("modules") or {},
        "brandColor": identity.get("color") or item.get("brand_color") or "#7c3aed",
        "businessConfiguration": {
            "businessName": item.get("app_name") or "App",
            "businessCategory": identity.get("businessCategory") or item.get("vertical") or "",
            **({k: org[k] for k in ("phone", "address", "email", "whatsapp") if org.get(k)}),
        },
        "provisionedAccess": get_provisioned_access(tenant_id),
    }


def _project_from_tenant(item: Dict[str, Any]) -> Dict[str, Any]:
    identity = item.get("identity") or {}
    return {
        "projectId": item.get("project_id") or "",
        "project_id": item.get("project_id") or "",
        "appName": item.get("app_name") or "App",
        "app_name": item.get("app_name") or "App",
        "color": identity.get("color") or item.get("brand_color") or "#7c3aed",
        "businessCategory": identity.get("businessCategory") or item.get("vertical") or "",
        "organization": identity.get("organization") or {},
        "workspace": identity.get("workspace") or {},
    }


def _fetch_url_html(url: str, timeout: int = 45) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ZapporaRehydrate/1.0", "Accept": "text/html"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _resolve_live_url(item: Dict[str, Any]) -> str:
    live_url = (item.get("live_url") or "").strip()
    if live_url:
        return live_url
    identity = item.get("identity") or {}
    return (identity.get("webUrl") or "").strip()


def _load_source_html(project_id: str, live_url: str) -> Tuple[str, str]:
    """Return (html, source_label)."""
    s3 = _s3()
    key = f"live/{project_id}/index.html"
    try:
        raw = s3.get_object(Bucket=PREVIEW_BUCKET, Key=key)["Body"].read().decode("utf-8", errors="replace")
        if raw.strip():
            return raw, f"s3://{PREVIEW_BUCKET}/{key}"
    except Exception:
        pass

    candidates = []
    if live_url:
        candidates.append(live_url.rstrip("/") + ("" if live_url.endswith(".html") else "/"))
        if not live_url.endswith("index.html"):
            candidates.append(live_url.rstrip("/") + "/index.html")
    for url in candidates:
        try:
            html = _fetch_url_html(url)
            if html.strip():
                return html, url
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return "", ""


def _needs_runtime_bump(html: str) -> bool:
    if PRODUCTION_RUNTIME_VERSION in html:
        return False
    if "production-runtime-loader.js" not in html:
        return True
    return True


def _rehydrate_html(
    raw_html: str,
    *,
    project: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project_id: str,
    s3_backup_url: str,
) -> str:
    from services.runtime_config import build_client_runtime_config

    live_url = s3_backup_url or f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/live/{project_id}/index.html"
    app_name = project.get("appName") or "App"
    page = post_process_production_html(
        raw_html,
        project=project,
        tenant_config=tenant_config,
        live_url=live_url,
    )
    runtime = build_client_runtime_config(
        tenant_config=tenant_config,
        app_name=app_name,
        project=project,
        extra={"hosting": "amplify", "s3BackupUrl": s3_backup_url},
    )
    return inject_production_runtime(page, runtime)


def _invalidate_cloudfront(project_id: str) -> None:
    dist_id = _cloudfront_distribution_id()
    cf = boto3.client("cloudfront")
    cf.create_invalidation(
        DistributionId=dist_id,
        InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": [f"/live/{project_id}/*"]},
            "CallerReference": f"rehydrate-{project_id}-{int(time.time())}",
        },
    )


def _should_skip_tenant(item: Dict[str, Any]) -> Optional[str]:
    tenant_id = item.get("tenant_id") or ""
    project_id = (item.get("project_id") or "").strip()
    if not tenant_id:
        return "missing tenant_id"
    if not project_id:
        return "missing project_id"
    amplify_id = (item.get("amplify_app_id") or "").strip()
    if amplify_id in PLATFORM_AMPLIFY_APP_IDS:
        return f"platform amplify app {amplify_id}"
    if _is_platform_host(_resolve_live_url(item)):
        return "platform live_url"
    return None


def rehydrate_one(
    item: Dict[str, Any],
    *,
    deploy_amplify: bool,
    dry_run: bool,
) -> Dict[str, Any]:
    tenant_id = item["tenant_id"]
    project_id = item["project_id"]
    skip = _should_skip_tenant(item)
    if skip:
        return {"tenantId": tenant_id, "skipped": True, "reason": skip}

    project = _project_from_tenant(item)
    tenant_config = _tenant_config(item)
    live_url = _resolve_live_url(item)
    s3_backup_url = f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/live/{project_id}/index.html"

    raw, source = _load_source_html(project_id, live_url)
    if not raw:
        oauth_sync: Dict[str, Any] = {}
        plan_tier = (tenant_config.get("planId") or "launch").lower()
        if live_url and not _is_platform_host(live_url) and not dry_run:
            try:
                oauth_sync = sync_tenant_oauth_rbac(
                    tenant_id=tenant_id,
                    plan_id=plan_tier,
                    live_url=live_url.rstrip("/"),
                    custom_domain="",
                )
            except Exception as exc:
                return {
                    "tenantId": tenant_id,
                    "error": "no HTML source (S3 live or live_url)",
                    "oauthError": str(exc),
                }
        return {
            "tenantId": tenant_id,
            "warning": "no HTML source — OAuth callbacks synced only" if oauth_sync else "no HTML source",
            "liveUrl": live_url,
            "oauthSync": (oauth_sync.get("oauth") or oauth_sync) if oauth_sync else {},
            "ok": bool(oauth_sync),
        }

    new_html = _rehydrate_html(
        raw,
        project=project,
        tenant_config=tenant_config,
        project_id=project_id,
        s3_backup_url=s3_backup_url,
    )

    result: Dict[str, Any] = {
        "tenantId": tenant_id,
        "projectId": project_id,
        "source": source,
        "runtimeVersion": PRODUCTION_RUNTIME_VERSION,
        "bytes": len(new_html.encode("utf-8")),
    }

    if dry_run:
        result["dryRun"] = True
        return result

    dest_key = f"live/{project_id}/index.html"
    _s3().put_object(
        Bucket=PREVIEW_BUCKET,
        Key=dest_key,
        Body=new_html.encode("utf-8"),
        ContentType="text/html; charset=utf-8",
        CacheControl="max-age=60",
    )
    try:
        _invalidate_cloudfront(project_id)
    except Exception as exc:
        result["cloudfrontWarning"] = str(exc)

    amplify_id = (item.get("amplify_app_id") or "").strip()
    if not amplify_id and deploy_amplify and live_url:
        try:
            host = urlparse(live_url).hostname or ""
            labels = host.split(".")
            if len(labels) >= 4 and labels[-2].lower() == "amplifyapp":
                amplify_id = labels[-3]
        except Exception:
            pass
    plan_tier = (tenant_config.get("planId") or "launch").lower()
    final_live_url = live_url or s3_backup_url

    if deploy_amplify and amplify_id and amplify_id not in PLATFORM_AMPLIFY_APP_IDS:
        from services.amplify_hosting_service import deploy_to_amplify

        try:
            amp = deploy_to_amplify(
                html=raw,
                project_id=project_id,
                app_name=project.get("appName") or "App",
                tenant_config=tenant_config,
                plan_tier=plan_tier,
                amplify_app_id=amplify_id,
                project=project,
                s3_backup_url=s3_backup_url,
            )
            final_live_url = amp.get("liveUrl") or amp.get("websiteUrl") or final_live_url
            result["amplify"] = {
                "appId": amp.get("amplifyAppId"),
                "jobId": amp.get("amplifyJobId"),
                "liveUrl": final_live_url,
            }
        except Exception as exc:
            result["amplifyError"] = str(exc)

    oauth_sync: Dict[str, Any] = {}
    if final_live_url and not _is_platform_host(final_live_url):
        try:
            oauth_sync = sync_tenant_oauth_rbac(
                tenant_id=tenant_id,
                plan_id=plan_tier,
                live_url=final_live_url,
                custom_domain="",
            )
        except Exception as exc:
            result["oauthError"] = str(exc)
    result["oauthSync"] = (oauth_sync.get("oauth") or oauth_sync) if oauth_sync else {}
    result["liveUrl"] = final_live_url

    try:
        existing = get_tenant(tenant_id) or {}
        put_tenant(
            {
                **existing,
                **item,
                "tenant_id": tenant_id,
                "live_url": final_live_url,
                "rehydrated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "runtime_version": PRODUCTION_RUNTIME_VERSION,
            }
        )
    except Exception:
        pass

    result["ok"] = True
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Rehydrate live tenant HTML + Cognito OAuth callbacks")
    parser.add_argument("--tenant-id", action="append", default=[], help="Limit to tenant id(s)")
    parser.add_argument("--dry-run", action="store_true", help="List actions without AWS writes")
    parser.add_argument(
        "--no-amplify",
        action="store_true",
        help="S3 + OAuth only (skip Amplify zip deploy)",
    )
    parser.add_argument("--table", default="", help="Tenants DynamoDB table")
    parser.add_argument(
        "--oauth-only",
        action="store_true",
        help="Register Cognito callbacks only (no HTML / Amplify)",
    )
    args = parser.parse_args()

    prod = _load_production_config()
    table_name = args.table or (prod.get("dynamodb") or {}).get("tenantsTable") or "zappora-tenants"

    tenants = _scan_live_tenants(table_name)
    if args.tenant_id:
        allow = {t.strip() for t in args.tenant_id if t.strip()}
        tenants = [t for t in tenants if t.get("tenant_id") in allow]

    print(f"Found {len(tenants)} live tenant(s) in {table_name}")
    deploy_amplify = not args.no_amplify and not args.oauth_only
    results: List[Dict[str, Any]] = []

    for item in sorted(tenants, key=lambda x: x.get("tenant_id") or ""):
        tid = item.get("tenant_id")
        print(f"--- {tid} ---")
        try:
            if args.oauth_only:
                skip = _should_skip_tenant(item)
                if skip:
                    res = {"tenantId": tid, "skipped": True, "reason": skip}
                else:
                    live_url = _resolve_live_url(item).rstrip("/")
                    plan_tier = (item.get("plan_id") or "launch").lower()
                    if not live_url or _is_platform_host(live_url):
                        res = {"tenantId": tid, "error": "no tenant live_url"}
                    elif args.dry_run:
                        res = {"tenantId": tid, "dryRun": True, "liveUrl": live_url}
                    else:
                        oauth_sync = sync_tenant_oauth_rbac(
                            tenant_id=tid,
                            plan_id=plan_tier,
                            live_url=live_url,
                            custom_domain="",
                        )
                        res = {
                            "tenantId": tid,
                            "liveUrl": live_url,
                            "oauthSync": oauth_sync.get("oauth") or oauth_sync,
                            "ok": True,
                        }
            else:
                res = rehydrate_one(item, deploy_amplify=deploy_amplify, dry_run=args.dry_run)
            results.append(res)
            if res.get("skipped"):
                print(f"  skip: {res.get('reason')}")
            elif res.get("warning"):
                print(f"  warning: {res['warning']}")
            elif res.get("error"):
                print(f"  error: {res['error']}")
            elif res.get("dryRun"):
                print(f"  dry-run ok ({res.get('bytes')} bytes from {res.get('source')})")
            else:
                print(f"  ok live={res.get('liveUrl')} amplify={bool(res.get('amplify'))}")
                if res.get("amplifyError"):
                    print(f"  amplify warning: {res['amplifyError']}")
        except Exception as exc:
            print(f"  failed: {exc}")
            results.append({"tenantId": tid, "error": str(exc)})

    summary = {
        "total": len(results),
        "ok": sum(1 for r in results if r.get("ok")),
        "skipped": sum(1 for r in results if r.get("skipped")),
        "errors": sum(1 for r in results if r.get("error") and not r.get("skipped")),
        "runtimeVersion": PRODUCTION_RUNTIME_VERSION,
    }
    print(json.dumps({"summary": summary, "results": results}, indent=2))
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
