"""Tests for SF2 Hybrid Production Platform."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from compliance.domain_packs import check_plan_upgrade_required, route_compliance
from identity.app_identity import generate_app_identity
from sf2.orchestrator import load_project_config, run_pipeline
from sf2.segregation import get_plan_entitlements, segregate_by_plan_and_features
from store.readiness_gate import validate_store_readiness


class TestPlanSegregation(unittest.TestCase):
    def test_launch_supports_all_three_platforms(self):
        plan = get_plan_entitlements("launch")
        self.assertEqual(set(plan["platforms"]), {"web", "ios", "android"})

    def test_growth_supports_all_three_platforms(self):
        plan = get_plan_entitlements("growth")
        self.assertEqual(set(plan["platforms"]), {"web", "ios", "android"})

    def test_launch_vs_growth_signing_differs(self):
        launch = get_plan_entitlements("launch")
        growth = get_plan_entitlements("growth")
        self.assertEqual(launch["signing"], "shared_pool")
        self.assertEqual(growth["signing"], "per_app")

    def test_segregate_launch_project(self):
        project = {
            "planId": "launch",
            "platforms": ["web", "ios", "android"],
            "features": ["auth", "analytics"],
            "prompt": "Beauty salon booking app",
        }
        result = segregate_by_plan_and_features(project)
        self.assertEqual(len(result["platforms"]), 3)
        self.assertEqual(result["compliance"]["zone"], "A")


class TestComplianceRouting(unittest.TestCase):
    def test_retail_routes_zone_a(self):
        compliance = route_compliance("Beauty salon app", "A", "beauty")
        self.assertEqual(compliance["zone"], "A")
        self.assertIn("SOC2", compliance["packs"])

    def test_finance_not_supported(self):
        from compliance.domain_packs import VerticalNotSupportedError, assert_vertical_supported

        with self.assertRaises(VerticalNotSupportedError):
            assert_vertical_supported("finance")

    def test_government_not_supported(self):
        upgrade, details = check_plan_upgrade_required(
            "Government portal for citizens",
            "launch",
            "A",
            "government",
        )
        self.assertTrue(upgrade)
        self.assertEqual(details.get("error"), "vertical_not_supported")

    def test_healthcare_not_supported(self):
        from compliance.domain_packs import VerticalNotSupportedError, assert_vertical_supported

        with self.assertRaises(VerticalNotSupportedError):
            assert_vertical_supported("healthcare")

    def test_healthcare_pipeline_blocked(self):
        payload = {
            "paymentVerified": True,
            "source": "test",
            "planId": "scale",
            "platforms": ["web", "android"],
            "features": ["auth", "payments"],
            "prompt": "Clinic appointment booking for patients",
            "appName": "CityClinic",
            "project_id": "proj_health001",
            "user_id": "user_health001",
        }
        result = run_pipeline(payload)
        self.assertFalse(result["success"])
        self.assertIn("not available", result.get("error", "").lower())


class TestAppIdentity(unittest.TestCase):
    def test_unique_bundle_ids(self):
        project = {"appName": "Glow Salon", "project_id": "proj_abc123", "user_id": "user_xyz"}
        plan = get_plan_entitlements("growth")
        identity = generate_app_identity(project, plan)
        self.assertTrue(identity["iosBundleId"].startswith("com.zappora."))
        self.assertTrue(identity["androidPackageName"].startswith("app.zappora."))
        self.assertIn("privacy", identity["privacyPolicyUrl"])
        self.assertEqual(identity["signingProfile"], "per_app")


class TestStoreReadinessGate(unittest.TestCase):
    def test_passes_with_valid_ir(self):
        ir = {
            "platforms": ["web", "ios", "android"],
            "features": ["auth", "booking", "payments"],
            "screens": ["home", "booking", "checkout"],
            "identity": {
                "iosBundleId": "com.zappora.glow-salon.a1b2c3d4",
                "androidPackageName": "app.zappora.glow-salon.a1b2c3d4",
                "privacyPolicyUrl": "https://glow.zappora.app/legal/privacy",
                "termsUrl": "https://glow.zappora.app/legal/terms",
                "supportUrl": "https://glow.zappora.app/support",
            },
        }
        result = validate_store_readiness(ir)
        self.assertTrue(result["passed"])

    def test_fails_generic_bundle(self):
        ir = {
            "platforms": ["android"],
            "features": ["auth"],
            "screens": ["home"],
            "identity": {
                "androidPackageName": "com.generic.template",
                "privacyPolicyUrl": "https://example.com/privacy",
                "termsUrl": "https://example.com/terms",
            },
        }
        result = validate_store_readiness(ir)
        self.assertFalse(result["passed"])


@unittest.skipUnless(
    os.environ.get("ZAPPORA_LIVE_E2E") == "1",
    "Runs the real SF2 pipeline and deploys live AWS resources; set ZAPPORA_LIVE_E2E=1 to run.",
)
class TestFullPipeline(unittest.TestCase):
    def test_launch_web_ios_android_live(self):
        payload = {
            "paymentVerified": True,
            "source": "test",
            "planId": "launch",
            "platforms": ["web", "ios", "android"],
            "features": ["auth", "analytics", "booking", "payments"],
            "prompt": "Fitness studio booking",
            "appName": "FitStudio Pro",
            "project_id": "proj_test001",
            "user_id": "user_test001",
        }
        result = run_pipeline(payload)
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "live")
        self.assertTrue(result["bundleIds"]["ios"])
        self.assertTrue(result["bundleIds"]["android"])
        self.assertTrue(result["storeGate"]["passed"])
        self.assertTrue(
            result["artifacts"].get("androidApkUrl")
            or result["artifacts"].get("androidBuild")
            or result["artifacts"].get("expoSourceZipUrl")
        )

    def test_finance_pipeline_blocked(self):
        payload = {
            "paymentVerified": True,
            "source": "test",
            "planId": "scale",
            "platforms": ["web", "android"],
            "features": ["auth", "payments"],
            "prompt": "Stock trading dashboard",
            "appName": "TradeHub",
            "project_id": "proj_fin001",
            "user_id": "user_fin001",
        }
        result = run_pipeline(payload)
        self.assertFalse(result["success"])
        self.assertIn("not available", result.get("error", "").lower())

    def test_payment_gate_blocks_unpaid(self):
        from sf2.handler import handler

        result = handler({"prompt": "test"}, None)
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "blocked")

    def test_legacy_api_deploy_payload(self):
        from sf2.handler import handler
        from sf2.payload_normalizer import normalize_deploy_payload

        payload = {
            "source": "api_deploy",
            "plan": {"catalogPlanId": "launch", "planId": "launch_monthly"},
            "workspace": {
                "workspaceName": "ttttt",
                "businessCategory": "Beauty & Wellness",
                "primaryApp": {"appId": "app_0e182a714296", "name": "sssss", "prompt": "create app for salon"},
            },
            "preview": {
                "appName": "sssss",
                "prompt": "create app for salon",
                "previewUrl": "https://d1m9w6nt5ms7rk.cloudfront.net/previews/1787667755468-eabf9b41.html",
            },
            "platforms": ["web", "android", "pwa"],
            "features": ["AI Assistant", "Analytics", "Payments", "Booking"],
            "payment": {"paymentStatus": "completed", "razorpayPaymentId": "pay_test"},
        }
        normalized = normalize_deploy_payload(payload)
        self.assertTrue(normalized["paymentVerified"])
        self.assertEqual(normalized["planId"], "launch")
        self.assertIn("analytics", normalized["features"])

        result = handler(payload, None)
        self.assertTrue(result["success"])
        self.assertTrue(str(result.get("liveUrl", "")).startswith("https://"))
        self.assertNotIn("app.zappora.app", result.get("websiteUrl", ""))


if __name__ == "__main__":
    unittest.main()
