import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from tenant_runtime.provisioner import provision_tenant_runtime


class TestProvisionerDuplicate(unittest.TestCase):
    @patch("tenant_runtime.provisioner.ensure_cognito_users_for_app")
    @patch("tenant_runtime.provisioner.put_tenant")
    @patch("tenant_runtime.provisioner.get_tenant")
    @patch("tenant_runtime.provisioner.get_plan_architecture")
    @patch("tenant_runtime.provisioner.plan_features")
    def test_duplicate_tenant_merges_inventory_module(
        self,
        mock_plan_features,
        mock_get_plan_arch,
        mock_get_tenant,
        mock_put_tenant,
        mock_ensure_cognito,
    ):
        mock_ensure_cognito.return_value = {"provisioned": 0, "skipped": 3, "mode": "cognito"}
        mock_get_tenant.return_value = {
            "tenant_id": "tenant_test",
            "project_id": "app_1",
            "status": "live",
            "api_url": "https://api.example/apps/tenant_test",
            "api_key": "key-123",
            "modules": {"core": True, "auth": {"provider": "cognito"}},
            "features": ["auth", "booking"],
        }
        mock_plan_features.return_value = ["auth", "booking", "inventory"]
        mock_get_plan_arch.return_value = {"apiModules": ["core", "auth", "inventory"]}

        result = provision_tenant_runtime(
            project={},
            ir={"projectId": "app_1", "planId": "launch", "appName": "Salon", "vertical": "beauty"},
            features=["inventory"],
            compliance_zone="A",
            scale_profile="SP-100K",
        )

        self.assertTrue(result.get("duplicate"))
        self.assertIn("inventory", result.get("modules", {}))
        self.assertIn("inventory", result.get("features", []))
        self.assertEqual(result.get("cognitoUsers", {}).get("skipped"), 3)
        mock_put_tenant.assert_called_once()
        mock_ensure_cognito.assert_called_once()


class TestTenantIdIsolation(unittest.TestCase):
    """A second app must never reuse (and overwrite) another app's tenant."""

    def test_same_id_for_a_different_project_gets_a_stable_suffix(self):
        from tenant_runtime.provisioner import _unique_tenant_id

        with patch("tenant_runtime.provisioner.get_tenant", return_value={"project_id": "app_OTHER"}):
            first = _unique_tenant_id("tenant_salon", "app_2")
            again = _unique_tenant_id("tenant_salon", "app_2")
        self.assertEqual(first, again)
        self.assertTrue(first.startswith("tenant_salon-"))
        self.assertNotEqual(first, "tenant_salon")

    def test_redeploy_of_the_same_project_keeps_its_tenant(self):
        from tenant_runtime.provisioner import _unique_tenant_id

        with patch("tenant_runtime.provisioner.get_tenant", return_value={"project_id": "app_2"}):
            self.assertEqual(_unique_tenant_id("tenant_salon", "app_2"), "tenant_salon")

    def test_unused_id_and_legacy_records_are_left_alone(self):
        from tenant_runtime.provisioner import _unique_tenant_id

        with patch("tenant_runtime.provisioner.get_tenant", return_value=None):
            self.assertEqual(_unique_tenant_id("tenant_salon", "app_2"), "tenant_salon")
        with patch("tenant_runtime.provisioner.get_tenant", return_value={"tenant_id": "tenant_salon"}):
            self.assertEqual(_unique_tenant_id("tenant_salon", "app_2"), "tenant_salon")

    @patch("tenant_runtime.provisioner.persist_provisioned_access")
    @patch("tenant_runtime.provisioner.provision_cognito_users", return_value={"provisioned": 0, "mode": "skipped"})
    @patch("tenant_runtime.provisioner.seed_entities", return_value=0)
    @patch("tenant_runtime.provisioner.put_tenant")
    @patch("tenant_runtime.provisioner.get_plan_architecture", return_value={"apiModules": ["core"]})
    @patch("tenant_runtime.provisioner.plan_features", return_value=["auth"])
    def test_provisioning_a_clashing_app_creates_its_own_tenant(self, _pf, _arch, put_tenant, _seed, _cog, _persist):
        victim = {"tenant_id": "tenant_salon", "project_id": "app_1", "status": "live", "owner_email": "owner@one.com"}
        calls = []

        def fake_get_tenant(tenant_id):
            calls.append(tenant_id)
            return victim if tenant_id == "tenant_salon" else None

        with patch("tenant_runtime.provisioner.get_tenant", side_effect=fake_get_tenant):
            result = provision_tenant_runtime(
                project={"workspace": {"tenantId": "tenant_salon"}, "ownerEmail": "attacker@two.com"},
                ir={"projectId": "app_2", "planId": "launch", "appName": "Salon", "vertical": "beauty"},
                features=["auth"],
                compliance_zone="A",
                scale_profile="SP-100K",
            )
        self.assertNotEqual(result["tenantId"], "tenant_salon")
        written = [c.args[0]["tenant_id"] for c in put_tenant.call_args_list]
        self.assertNotIn("tenant_salon", written)
        self.assertEqual(victim["owner_email"], "owner@one.com")


if __name__ == "__main__":
    unittest.main()
