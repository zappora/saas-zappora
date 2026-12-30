"""Tests for SF2 quality gate and Kiro spec."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from services.artifact_service import is_valid_apk_bytes
from sf2.kiro.engine import run_kiro_spec_pipeline
from sf2.quality_gate import (
    _cognito_provisioning_blockers,
    run_quality_gate,
    validate_html_quality,
    validate_tenant_auth,
)


class TestQualityGate(unittest.TestCase):
    def test_template_placeholder_fails(self):
        html = (
            "<!DOCTYPE html><html><head><title>Salon</title></head><body>"
            + ("<p>Section content for length padding. </p>" * 40)
            + "<p>{{customer}} — {{serviceName}}</p></body></html>"
        )
        issues, _ = validate_html_quality(html)
        self.assertTrue(any("template" in i.lower() for i in issues))

    def test_valid_html_passes(self):
        html = (
            "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width'>"
            "<title>Salon Pro</title></head><body><main>"
            "<section id='about'><h1>About our salon</h1><p>Professional beauty services in India.</p></section>"
            "<section id='services'><h2>Services</h2><p>Haircut, facial, manicure and more.</p>"
            "<button data-zp-action='book'>Book now</button></section>"
            "<section id='pricing'><h2>Pricing</h2><p>Plans from ₹499.</p></section>"
            "<section id='contact'><h2>Contact</h2><p>Call us today.</p></section>"
            "</main></body></html>"
        )
        issues, warnings = validate_html_quality(html)
        self.assertEqual(issues, [])

    def test_fake_apk_detected(self):
        fake = b"PK\x03\x04README placeholder"
        self.assertFalse(is_valid_apk_bytes(fake))

    def test_cognito_provisioning_blockers_detected(self):
        issues = _cognito_provisioning_blockers(
            {"cognitoUsers": {"provisioned": 0, "errors": ["admin@demo.in: AccessDenied"]}}
        )
        self.assertTrue(any("Cognito user provisioning failed" in issue for issue in issues))

    def test_cognito_blockers_ignore_missing_cognito_users(self):
        self.assertEqual(_cognito_provisioning_blockers({"tenantId": "tenant_t1", "duplicate": True}), [])

    def test_validate_tenant_auth_blocks_unprovisioned_cognito(self):
        # The Cognito path is an opt-in option (APP_AUTH_COGNITO_ENABLED); apps default to Google sign-in.
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"SF2_QUALITY_GATE_STRICT": "true", "APP_AUTH_COGNITO_ENABLED": "true"}):
            issues, _ = validate_tenant_auth(
                "https://example.com/api/v1/apps/t1",
                vertical="beauty",
                app_name="ZARY-SF-V2",
                tenant_config={
                    "cognitoUsers": {
                        "provisioned": 0,
                        "errors": ["admin@zarysfv2.in: not authorized"],
                    }
                },
            )
        self.assertTrue(any("Cognito user provisioning failed" in issue for issue in issues))

    def test_validate_tenant_auth_without_cognito_uses_session_smoke(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"SF2_QUALITY_GATE_STRICT": "true", "APP_AUTH_COGNITO_ENABLED": ""}):
            with patch("sf2.quality_gate._session_auth_smoke", return_value=(["boom"], [])) as smoke:
                issues, _ = validate_tenant_auth("https://example.com/api/v1/apps/t1", tenant_config={"tenantId": "t1"})
        smoke.assert_called_once()
        self.assertEqual(issues, ["boom"])

    def test_quality_gate_lenient_offline(self):
        result = run_quality_gate(
            html="",
            api_url="https://example.com/api/v1/apps/t1",
            api_key="key",
            artifacts={"expoSourceZipUrl": "s3://bucket/key.zip"},
            ir={"platforms": ["web", "android"]},
        )
        self.assertTrue(result["passed"])


class TestKiroSpec(unittest.TestCase):
    def test_fallback_spec_without_bedrock(self):
        import os

        os.environ["SF2_BEDROCK_ENABLED"] = "false"
        spec = run_kiro_spec_pipeline(
            {"appName": "Salon", "prompt": "salon app", "features": ["booking"]},
            {"planId": "launch", "name": "Launch", "features": ["booking"]},
            {"vertical": "beauty", "zone": "A"},
        )
        self.assertEqual(spec["status"], "completed")
        self.assertIn("requirements", spec)
        self.assertIn("design", spec)


if __name__ == "__main__":
    unittest.main()
