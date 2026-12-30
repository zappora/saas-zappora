"""The app owner is the verified platform user who deploys it, never a value typed into a form."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from handlers import routes_deploy  # noqa: E402
from services.provisioned_access import _owner_email_from_project  # noqa: E402

EVENT = {"headers": {"authorization": "Bearer abc"}}


def claims(**extra):
    return {"sub": "sub-1", "email": "Owner@Gmail.com", "email_verified": True, "token_use": "id", **extra}


class TestVerifiedIdentity(unittest.TestCase):
    def identity(self, token_claims=None, error=None, event=EVENT):
        patch = mock.patch("api.create_order._validate_token", side_effect=error, return_value=token_claims)
        with patch:
            return routes_deploy._verified_identity(event)

    def test_verified_email_is_returned_lowercase(self):
        self.assertEqual(self.identity(claims()), {"sub": "sub-1", "email": "owner@gmail.com"})

    def test_unverified_email_is_ignored(self):
        self.assertEqual(self.identity(claims(email_verified=False))["email"], "")
        self.assertEqual(self.identity({"sub": "s", "email": "a@b.com"})["email"], "")

    def test_string_true_counts_as_verified(self):
        self.assertEqual(self.identity(claims(email_verified="true"))["email"], "owner@gmail.com")

    def test_missing_or_invalid_token_gives_no_identity(self):
        self.assertEqual(self.identity(event={"headers": {}}), {"sub": "", "email": ""})
        self.assertEqual(self.identity(error=ValueError("bad token")), {"sub": "", "email": ""})

    def test_user_id_helper_still_returns_the_sub(self):
        with mock.patch("api.create_order._validate_token", return_value=claims()):
            self.assertEqual(routes_deploy._verified_user_id(EVENT), "sub-1")


class TestDeployRecordsOwner(unittest.TestCase):
    def deploy(self, payload, owner_email):
        captured = {}

        def fake_confirm(checkout, sf_payload):
            captured.update(sf_payload)
            return {"deploymentId": "d1", "executionArn": "arn"}

        with mock.patch.object(routes_deploy, "payment_already_deployed", return_value=None), \
             mock.patch.object(routes_deploy, "confirm_and_queue_deploy_from_checkout", side_effect=fake_confirm), \
             mock.patch.object(routes_deploy, "create_deployment", return_value={"deployment": {}}), \
             mock.patch.object(routes_deploy, "save_deployment"):
            routes_deploy._start_production_pipeline(payload, {"razorpayOrderId": "o1"}, owner_user_id="sub-1", owner_email=owner_email)
        return captured

    def test_owner_comes_from_the_verified_token(self):
        sent = self.deploy({"appName": "Salon"}, "owner@gmail.com")
        self.assertEqual(sent["verifiedOwnerEmail"], "owner@gmail.com")
        self.assertEqual(_owner_email_from_project(sent), "owner@gmail.com")

    def test_a_value_sent_by_the_browser_cannot_set_the_owner(self):
        sent = self.deploy({"verifiedOwnerEmail": "attacker@evil.com"}, "owner@gmail.com")
        self.assertEqual(sent["verifiedOwnerEmail"], "owner@gmail.com")
        unsigned = self.deploy({"verifiedOwnerEmail": "attacker@evil.com"}, "")
        self.assertEqual(unsigned["verifiedOwnerEmail"], "")

    def test_verified_owner_wins_over_form_fields(self):
        project = {"verifiedOwnerEmail": "owner@gmail.com", "organization": {"email": "someone@else.com"}, "ownerEmail": "x@y.com"}
        self.assertEqual(_owner_email_from_project(project), "owner@gmail.com")

    def test_without_a_verified_owner_the_old_fields_still_apply(self):
        self.assertEqual(_owner_email_from_project({"organization": {"email": "Biz@Shop.com"}}), "biz@shop.com")


if __name__ == "__main__":
    unittest.main()
