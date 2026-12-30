"""Regression tests for the 2026-12-14 RCA: preview CSP, runtime reachability, dashboard live URL, QA false pass."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

from services import html_completeness, preview_proxy_service, step_functions_service  # noqa: E402
from services.preview_html_service import tag_action_ctas  # noqa: E402
from sf2 import production_e2e_gate as gate  # noqa: E402

CDN = "https://d1a9ighcp3dlyg.cloudfront.net/runtime"


class TestDeployStatusLiveUrl(unittest.TestCase):
    def test_v2_output_summary_is_lifted(self):
        raw = json.dumps({"stage": {"result": {"summary": {"liveUrl": "https://main.dabc.amplifyapp.com", "amplifyAppId": "dabc"}}},
                          "project": {"preview": {"previewUrl": "https://cdn/previews/x.html"}}})
        out = step_functions_service._parse_output(raw)
        self.assertEqual(out["liveUrl"], "https://main.dabc.amplifyapp.com")
        self.assertEqual(out["dashboardUrl"], "https://main.dabc.amplifyapp.com/admin")
        self.assertEqual(out["amplifyAppId"], "dabc")
        self.assertEqual(step_functions_service._prefer_working_url(out, {}), "https://main.dabc.amplifyapp.com")

    def test_existing_top_level_url_wins(self):
        out = step_functions_service._parse_output(json.dumps({"liveUrl": "https://a.amplifyapp.com",
                                                               "stage": {"result": {"summary": {"liveUrl": "https://b"}}}}))
        self.assertEqual(out["liveUrl"], "https://a.amplifyapp.com")


class TestPreviewCsp(unittest.TestCase):
    def test_csp_allows_runtime_hosts(self):
        with mock.patch.dict(os.environ, {"ZAPPORA_PREVIEW_ASSETS_URL": CDN, "PREVIEW_CLOUDFRONT_DOMAIN": "d1a9ighcp3dlyg.cloudfront.net"}):
            csp = html_completeness._production_csp()
        script_src = csp.split("script-src", 1)[1].split(";", 1)[0]
        self.assertIn("https://zappora.co", script_src)
        self.assertIn("https://d1a9ighcp3dlyg.cloudfront.net", script_src)
        self.assertIn("https://zappora.co", csp.split("style-src", 1)[1].split(";", 1)[0])

    def test_old_host_injection_is_replaced(self):
        old = ('<html><head><!-- zappora-preview-runtime -->\n<link rel="stylesheet" href="https://zappora.co/preview/preview-shell.css?v=8" />\n'
               '<script src="https://zappora.co/preview/preview-domain-packs.js?v=8"></script>\n'
               '<script src="https://zappora.co/preview/preview-app-shell.js?v=8"></script>\n'
               '<script src="https://zappora.co/preview/preview-site-bridge.js?v=8"></script>\n</head><body></body></html>')
        with mock.patch.dict(os.environ, {"ZAPPORA_PREVIEW_ASSETS_URL": CDN}):
            self.assertFalse(preview_proxy_service._has_v4_injection(old))
            new = preview_proxy_service.inject_preview_runtime(old, preview_url="https://x/p.html", config={})
            self.assertTrue(preview_proxy_service._has_v4_injection(new))
        self.assertNotIn("zappora.co/preview", new)
        self.assertEqual(new.count("preview-site-bridge.js"), 1)
        self.assertIn(f"{CDN}/preview-site-bridge.js", new)


class TestCtaTagging(unittest.TestCase):
    def test_tags_obvious_ctas_only(self):
        html = ('<a href="#">Book now</a><button class="x">Sign In</button><button>Sign up free</button>'
                '<button>Redeem</button><a data-zp-action="dashboard">Dashboard</a>')
        out = tag_action_ctas(html)
        self.assertIn('<a href="#" data-zp-action="book">Book now</a>', out)
        self.assertIn('data-zp-action="login">Sign In', out)
        self.assertIn('data-zp-action="signup">Sign up free', out)
        self.assertIn("<button>Redeem</button>", out)
        self.assertEqual(out.count('data-zp-action="dashboard"'), 1)


def _resp(body: str = "", status: int = 200):
    r = mock.MagicMock()
    r.status = status
    r.read.return_value = body.encode()
    r.__enter__.return_value = r
    return r


class TestLiveRuntimeGate(unittest.TestCase):
    PAGE = ('<meta http-equiv="Content-Security-Policy" content="script-src \'self\' https://*.cloudfront.net; style-src x" />'
            '<script src="https://d1a9ighcp3dlyg.cloudfront.net/runtime/production-runtime-loader.js?v=20"></script>')

    def _run(self, page: str, asset_status: int):
        def fake(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            if "amplifyapp.com" in url:
                return _resp(page)
            if asset_status != 200:
                raise urllib.error.HTTPError(url, asset_status, "x", {}, io.BytesIO())
            return _resp("", 200)

        with mock.patch.object(gate.urllib.request, "urlopen", side_effect=fake):
            return gate.validate_live_runtime_reachable("https://main.dabc.amplifyapp.com")[0]

    def test_passes_when_assets_load(self):
        self.assertEqual(self._run(self.PAGE, 200), [])

    def test_fails_on_403_assets(self):
        issues = self._run(self.PAGE, 403)
        self.assertEqual(len(issues), 3)
        self.assertIn("HTTP 403", issues[0])

    def test_fails_when_csp_blocks_host(self):
        page = self.PAGE.replace("d1a9ighcp3dlyg.cloudfront.net/runtime", "zappora.co/runtime")
        self.assertTrue(any("CSP script-src blocks" in i for i in self._run(page, 200)))

    def test_fails_without_loader(self):
        self.assertEqual(self._run("<html></html>", 200), ["Live page does not load production-runtime-loader.js"])


class TestPrebuiltShellGate(unittest.TestCase):
    """Prebuilt tenant-web shell: config comes from /config.json, runtime from /_next/ chunks."""

    LIVE = "https://main.dabc.amplifyapp.com"
    PAGE = '<script src="/_next/static/chunks/main-app-1.js" async=""></script><script src="/_next/static/chunks/app/page-2.js"></script>'
    CONFIG = {
        "tenantId": "tenant_x",
        "apiUrl": "https://api.example/apps/tenant_x",
        "auth": {"providers": ["google"], "emailLogin": False},
    }

    def _fake(self, config, asset_status=200):
        def fake(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith("/config.json"):
                return _resp(json.dumps(config))
            if "/_next/" in url:
                if asset_status != 200:
                    raise urllib.error.HTTPError(url, asset_status, "x", {}, io.BytesIO())
                return _resp("", 200)
            return _resp(self.PAGE)
        return fake

    def _shell(self, config):
        with mock.patch.object(gate.urllib.request, "urlopen", side_effect=self._fake(config)):
            return gate.validate_live_production_shell(self.LIVE, {"tenantId": "tenant_x"})[0]

    def _runtime(self, asset_status):
        with mock.patch.object(gate.urllib.request, "urlopen", side_effect=self._fake(self.CONFIG, asset_status)):
            return gate.validate_live_runtime_reachable(self.LIVE)[0]

    def test_complete_config_passes(self):
        self.assertEqual(self._shell(self.CONFIG), [])

    def test_app_without_google_sign_in_fails(self):
        issues = self._shell({**self.CONFIG, "auth": {"providers": [], "emailLogin": False}})
        self.assertEqual(issues, ["Live app /config.json does not enable Google sign-in"])

    def test_wrong_tenant_fails(self):
        issues = self._shell({**self.CONFIG, "tenantId": "tenant_other"})
        self.assertIn("does not match", issues[0])

    def test_shell_assets_load(self):
        self.assertEqual(self._runtime(200), [])

    def test_broken_shell_asset_fails(self):
        issues = self._runtime(404)
        self.assertEqual(len(issues), 2)
        self.assertIn("HTTP 404", issues[0])

    def test_legacy_page_still_needs_loader(self):
        with mock.patch.object(gate.urllib.request, "urlopen", return_value=_resp("<html>no shell</html>")):
            self.assertEqual(gate.validate_live_runtime_reachable(self.LIVE)[0],
                             ["Live page does not load production-runtime-loader.js"])


class TestProductionQaDoesNotMarkReady(unittest.TestCase):
    def test_passing_production_gate_leaves_ready_to_finalize(self):
        from sf2.handlers import base

        state = {"web_deploy": {"liveUrl": "https://main.dabc.amplifyapp.com"}}
        with mock.patch.object(base, "parse_event", return_value={}), \
             mock.patch.object(base, "resolve_deployment_id", return_value="dep1"), \
             mock.patch.object(base, "load_state", return_value=state), \
             mock.patch.object(base, "save_qa_report", return_value="k"), \
             mock.patch.object(base, "checkpoint") as cp:
            out = base.run_qa_handler({}, None, gate_name="production", gate_fn=lambda s: {"passed": True})
        self.assertTrue(out["success"])
        self.assertNotIn("status", cp.call_args.kwargs)

    def test_other_gates_unchanged(self):
        from sf2.handlers import base

        with mock.patch.object(base, "parse_event", return_value={}), \
             mock.patch.object(base, "resolve_deployment_id", return_value="dep1"), \
             mock.patch.object(base, "load_state", return_value={}), \
             mock.patch.object(base, "save_qa_report", return_value="k"), \
             mock.patch.object(base, "checkpoint") as cp:
            base.run_qa_handler({}, None, gate_name="frontend", gate_fn=lambda s: {"passed": True})
        self.assertNotIn("status", cp.call_args.kwargs)


class TestDeploymentsList(unittest.TestCase):
    def test_owner_filter_and_pagination(self):
        from services import deployments_service

        table = mock.MagicMock()
        table.scan.side_effect = [
            {"Items": [{"deployment_id": "a", "created_at": "2026-12-13"}], "LastEvaluatedKey": {"deployment_id": "a"}},
            {"Items": [{"deployment_id": "b", "created_at": "2026-12-14"}]},
        ]
        with mock.patch.object(deployments_service, "_table", return_value=table):
            items = deployments_service.list_deployments_for_owner("sub-1")
        self.assertEqual([i["deployment_id"] for i in items], ["b", "a"])
        self.assertEqual(table.scan.call_args_list[0].kwargs["ExpressionAttributeValues"], {":o": "sub-1"})
        self.assertEqual(deployments_service.list_deployments_for_owner(""), [])

    def test_route_requires_user_and_summarizes(self):
        from handlers import routes_deploy

        with mock.patch.object(routes_deploy, "_verified_user_id", return_value=""):
            self.assertEqual(routes_deploy._handle_list_deployments({}, None)["statusCode"], 401)
        item = {"deployment_id": "d1", "status": "ready", "percent": 100, "created_at": "t",
                "artifacts": {"liveUrl": "https://main.dabc.amplifyapp.com"},
                "payload": json.dumps({"preview": {"appName": "Salon", "previewUrl": "https://p"}})}
        with mock.patch.object(routes_deploy, "_verified_user_id", return_value="sub-1"), \
             mock.patch("services.deployments_service.list_deployments_for_owner", return_value=[item]):
            res = routes_deploy._handle_list_deployments({}, None)
        body = json.loads(res["body"])
        self.assertEqual(body["deployments"][0]["liveUrl"], "https://main.dabc.amplifyapp.com")
        self.assertEqual(body["deployments"][0]["appName"], "Salon")


if __name__ == "__main__":
    unittest.main()
