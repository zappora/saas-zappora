from sf2.handlers.base import run_stage_handler
from tenant_runtime.app_auth import cognito_enabled
from sf2.pipeline_state import save_bytes, save_json, save_text
from sf2.quality_gate import validate_live_frontend_url


def _work(state, deployment_id):
    from sf2.stages.deploy_web import run_deploy_web

    stage_state = {
        "ir": state["ir"],
        "ui_result": state["ui_result"],
        "project": state["project"],
        "tenant_config": state["tenant_config"],
        "plan_architecture": state["plan_architecture"],
        "production_html": state.get("production_html", ""),
        "backend": state["backend"],
    }
    result = run_deploy_web(stage_state)
    web_deploy = result["web_deploy"]
    live_url = result.get("live_url") or web_deploy.get("liveUrl") or web_deploy.get("websiteUrl") or ""
    live_issues, _ = validate_live_frontend_url(live_url)
    if live_issues and not web_deploy.get("skipped"):
        raise RuntimeError(live_issues[0])

    if live_url:
        identity = dict(state.get("identity") or {})
        identity["webUrl"] = live_url
        state["identity"] = identity
        result["ir"]["identity"] = {**(result["ir"].get("identity") or {}), "webUrl": live_url}

    tenant_id = (state.get("tenant_config") or {}).get("tenantId")
    amplify_app_id = web_deploy.get("amplifyAppId")
    if tenant_id and amplify_app_id:
        try:
            from tenant_runtime.repository import get_tenant, put_tenant

            existing = get_tenant(tenant_id) or {}
            put_tenant(
                {
                    **existing,
                    "tenant_id": tenant_id,
                    "amplify_app_id": amplify_app_id,
                    "amplify_app_name": web_deploy.get("amplifyAppName", ""),
                    "live_url": live_url,
                }
            )
        except Exception:
            pass

    oauth_sync = {}
    if live_url and tenant_id and cognito_enabled():
        try:
            from services.cognito_oauth_service import sync_tenant_oauth_rbac

            plan_id = (state.get("plan_architecture") or {}).get("planId", "launch")
            custom_domain = ((state.get("project") or {}).get("domain") or {}).get("customDomain", "")
            oauth_sync = sync_tenant_oauth_rbac(
                tenant_id=tenant_id,
                plan_id=plan_id,
                live_url=live_url,
                custom_domain=custom_domain,
            )
        except Exception:
            pass

    return {
        **result,
        "summary": {
            "liveUrl": live_url,
            "framework": web_deploy.get("framework", "static"),
            "skipped": web_deploy.get("skipped"),
            "architectureVersion": web_deploy.get("architectureVersion", 1),
            "amplifyAppId": web_deploy.get("amplifyAppId", ""),
            "amplifyAppName": web_deploy.get("amplifyAppName", ""),
            "provider": web_deploy.get("provider", "amplify"),
            "oauthSync": oauth_sync.get("oauth", {}),
        },
    }


def _persist(deployment_id, state, result):
    keys = ["web-deploy.json"]
    save_json(deployment_id, "web-deploy.json", {
        "web_compile": result.get("web_compile"),
        "web_deploy": result.get("web_deploy"),
        "live_url": result.get("live_url"),
    })
    monorepo = result.get("monorepo")
    if monorepo:
        save_json(deployment_id, "monorepo-meta.json", result.get("monorepo_meta") or {})
        if monorepo.get("sourceZip"):
            save_bytes(deployment_id, "monorepo/source.zip", monorepo["sourceZip"], "application/zip")
            keys.append("monorepo/source.zip")
        if monorepo.get("kotlinAndroidZip"):
            save_bytes(deployment_id, "monorepo/kotlin-android.zip", monorepo["kotlinAndroidZip"], "application/zip")
            keys.append("monorepo/kotlin-android.zip")
        if monorepo.get("swiftIosZip"):
            save_bytes(deployment_id, "monorepo/swift-ios.zip", monorepo["swiftIosZip"], "application/zip")
            keys.append("monorepo/swift-ios.zip")
        if monorepo.get("mobileAppTsx"):
            save_text(deployment_id, "monorepo/mobile-App.tsx", monorepo["mobileAppTsx"], "text/plain")
            keys.append("monorepo/mobile-App.tsx")
    save_json(deployment_id, "ir.json", {
        "identity": result["ir"].get("identity") or state.get("identity") or {},
        "ir": result["ir"],
        "ui_result": state["ui_result"],
    })
    keys.append("ir.json")
    return keys


def handler(event, context=None):
    return run_stage_handler(event, context, stage_name="sf2-stage-deploy-web", work=_work, persist=_persist)


def lambda_handler(event, context):
    return handler(event, context)
