"""Tests for the prebuilt tenant-web shell: per-tenant config.json and deploy zip (docs/specs/web-app-generation.md)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

from services import nextjs_deploy_service as deploy  # noqa: E402
from sf2.monorepo_codegen import build_tenant_web_config  # noqa: E402

TENANT = {
    "tenantId": "tenant_corp",
    "apiUrl": "https://api.example.com/v1/apps/tenant_corp",
    "apiKey": "secret-tenant-key",
    "vertical": "beauty",
    "provisionedAccess": {"admin": {"email": "admin@corp.in", "password": "Admin@123"}},
}


def _ir(vertical: str) -> dict:
    return {"appName": "Corp", "vertical": vertical, "designTokens": {"colors": {"primary": "#f59e0b"}}}


class TestTenantWebConfig(unittest.TestCase):
    def test_beauty_config_uses_domain_roles_and_labels(self):
        cfg = build_tenant_web_config(_ir("Beauty & Wellness"), TENANT, {"appName": "Corp"})
        self.assertEqual(cfg["vertical"], "beauty")
        self.assertEqual(set(cfg["domainPack"]["roles"]), {"owner", "stylist", "client"})
        self.assertEqual(cfg["labels"]["staffSingular"], "Stylist")
        self.assertEqual(cfg["design"]["primary"], "#f59e0b")
        self.assertEqual(cfg["roleAliases"], {"admin": "owner", "trainer": "stylist", "customer": "client"})
        self.assertEqual(cfg["apiUrl"], TENANT["apiUrl"])

    def test_fitness_config_uses_trainer_labels(self):
        cfg = build_tenant_web_config(_ir("Fitness"), {**TENANT, "vertical": "fitness"}, {})
        self.assertEqual(set(cfg["domainPack"]["roles"]), {"owner", "trainer", "member"})
        self.assertEqual(cfg["labels"]["bookingSingular"], "Session")
        self.assertEqual(cfg["subvertical"], "gym")

    def test_config_never_contains_secrets(self):
        blob = json.dumps(build_tenant_web_config(_ir("beauty"), TENANT, {}))
        for secret in ("secret-tenant-key", "Admin@123", "apiKey", "defaultPassword", "password"):
            self.assertNotIn(secret, blob)

    def test_config_shape_matches_web_shell(self):
        """Drift guard: keys must match tenant-web/public/config.json (mirrors lib/config.ts)."""
        sample = json.loads((ROOT / "tenant-web" / "public" / "config.json").read_text(encoding="utf-8"))
        cfg = build_tenant_web_config(_ir("beauty"), TENANT, {})
        self.assertEqual(set(cfg), set(sample))
        for key in ("labels", "theme", "copy", "business", "auth", "payments", "design", "roleAliases"):
            self.assertEqual(set(cfg[key]), set(sample[key]), key)


def _make_dist(root: Path) -> Path:
    (root / "book").mkdir()
    (root / "index.html").write_text("<html>home</html>", encoding="utf-8")
    (root / "book" / "index.html").write_text("<html>book</html>", encoding="utf-8")
    (root / "config.json").write_text('{"appName": "dev"}', encoding="utf-8")
    return root


class TestPrebuiltDeploy(unittest.TestCase):
    def test_zip_replaces_dev_config_and_keeps_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = deploy.build_prebuilt_web_zip(_make_dist(Path(tmp)), {"appName": "Corp"})
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            self.assertEqual(names.count("config.json"), 1)
            self.assertIn("book/index.html", names)
            self.assertEqual(json.loads(archive.read("config.json"))["appName"], "Corp")

    def _deploy(self, dist):
        uploaded = {}

        def fake_amplify(**kwargs):
            uploaded["zip"] = kwargs["zip_bytes"]
            return {"liveUrl": "https://main.example.amplifyapp.com"}

        with mock.patch.object(deploy, "tenant_web_dist_dir", return_value=dist), \
             mock.patch.object(deploy, "deploy_static_zip_to_amplify", side_effect=fake_amplify), \
             mock.patch.object(deploy, "_upload_monorepo_source", return_value="s3://b/k"), \
             mock.patch.object(deploy, "post_process_production_html", side_effect=lambda html, **_: html), \
             mock.patch.object(deploy, "inject_production_runtime", side_effect=lambda html, _cfg: html), \
             mock.patch.object(deploy, "build_client_runtime_config", return_value={}):
            result = deploy.deploy_nextjs_web(
                monorepo={"webConfig": {"appName": "Corp"}, "staticHtml": "<html>legacy</html>", "sourceZip": b""},
                project_id="app_1",
                app_name="Corp",
                tenant_config=TENANT,
            )
        with zipfile.ZipFile(io.BytesIO(uploaded["zip"])) as archive:
            return result, archive.namelist()

    def test_deploy_uses_prebuilt_shell_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, names = self._deploy(_make_dist(Path(tmp)))
        self.assertEqual(result["webShell"], "prebuilt")
        self.assertIn("book/index.html", names)
        self.assertIn("config.json", names)

    def test_deploy_falls_back_to_legacy_html(self):
        result, names = self._deploy(None)
        self.assertEqual(result["webShell"], "legacy-html")
        self.assertEqual(sorted(names), ["_next/static/chunks/manifest.json", "index.html"])


if __name__ == "__main__":
    unittest.main()
