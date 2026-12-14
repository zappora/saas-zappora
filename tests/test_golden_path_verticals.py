"""Golden-path deploy tests — all supported verticals must reach live status."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from sf2.orchestrator import run_pipeline

GOLDEN_VERTICALS = [
    ("beauty", "Beauty & Wellness", "Luxury salon booking and stylist appointments", "Glow Salon"),
    ("fitness", "Fitness", "Gym membership and yoga class booking", "FitStudio Pro"),
    ("food", "Food & Beverage", "Restaurant table reservations and menu ordering", "Spice Route"),
    ("retail", "Retail", "Fashion retail catalog and online checkout", "Urban Mart"),
    ("education", "Education", "Coaching academy course enrollments", "Ace Academy"),
    ("field", "Field Services", "HVAC field service dispatch and job booking", "CoolAir Services"),
    ("real_estate", "Real Estate", "Property listings and buyer site visits", "HomeBridge Realty"),
    ("business", "Professional Services", "Consulting firm client bookings and CRM", "Nexus Consulting"),
]


def _payload(category: str, prompt: str, app_name: str, project_suffix: str) -> dict:
    return {
        "paymentVerified": True,
        "source": "golden_path_matrix",
        "planId": "launch",
        "platforms": ["web", "ios", "android"],
        "features": ["auth", "analytics", "booking", "payments"],
        "prompt": prompt,
        "appName": app_name,
        "businessCategory": category,
        "project_id": f"proj_golden_{project_suffix}",
        "user_id": "user_golden_matrix",
    }


@unittest.skipUnless(
    os.environ.get("ZAPPORA_LIVE_E2E") == "1",
    "Runs the real SF2 pipeline and deploys live AWS resources; set ZAPPORA_LIVE_E2E=1 to run.",
)
class TestGoldenPathVerticals(unittest.TestCase):
    def test_all_supported_verticals_deploy_live(self):
        failures = []
        for suffix, category, prompt, name in GOLDEN_VERTICALS:
            result = run_pipeline(_payload(category, prompt, name, suffix))
            if not result.get("success"):
                failures.append(f"{suffix}: {result.get('error')}")
            else:
                self.assertEqual(result.get("status"), "live", suffix)
                self.assertTrue(result.get("storeGate", {}).get("passed"), suffix)
        if failures:
            self.fail("Golden path failures:\n" + "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
