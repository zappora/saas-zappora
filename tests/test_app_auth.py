"""Google sign-in for generated apps: flow, single-use secrets, and per-app isolation. All AWS/Google calls mocked."""
from __future__ import annotations

import base64
import hashlib
import sys
import unittest
from pathlib import Path
from unittest import mock

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "zappora-backend"
sys.path.insert(0, str(BACKEND_ROOT))

from tenant_runtime import app_auth  # noqa: E402

ENV = {
    "APP_AUTH_GOOGLE_CLIENT_ID": "client-123.apps.googleusercontent.com",
    "APP_AUTH_GOOGLE_CLIENT_SECRET": "test-secret",
    "APP_AUTH_STATE_KEY": "test-state-key",
}
APP_A, APP_B = "tenant_a", "tenant_b"
TENANTS = {
    APP_A: {"tenant_id": APP_A, "status": "live", "api_url": "https://api/apps/tenant_a", "live_url": "https://a.example.com"},
    APP_B: {"tenant_id": APP_B, "status": "live", "api_url": "https://api/apps/tenant_b", "live_url": "https://b.example.com"},
}
SECRET = "browser-held-secret"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(SECRET.encode()).digest()).decode().rstrip("=")


class FakeStore:
    """In-memory stand-in for tenant_runtime.repository."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}

    def get_entity(self, tenant_id, sk):
        return self.items.get((tenant_id, sk))

    def put_entity(self, tenant_id, entity_type, payload, entity_id=None):
        item = {"tenant_id": tenant_id, "entity_sk": f"{entity_type}#{entity_id}", "entity_type": entity_type,
                "entity_id": entity_id, **payload}
        self.items[(tenant_id, item["entity_sk"])] = item
        return item

    def consume_entity(self, tenant_id, sk):
        return self.items.pop((tenant_id, sk), None)


def role_for(owner_by_tenant):
    return lambda tenant_id, email: "admin" if owner_by_tenant.get(tenant_id) == email else None


class AppAuthTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()
        patches = [
            mock.patch.dict("os.environ", ENV, clear=False),
            mock.patch.object(app_auth, "get_entity", self.store.get_entity),
            mock.patch.object(app_auth, "put_entity", self.store.put_entity),
            mock.patch.object(app_auth, "consume_entity", self.store.consume_entity),
            mock.patch.object(app_auth, "get_tenant", lambda tid: TENANTS.get(tid)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.identity = {"sub": "g-1", "email": "owner@a.com", "name": "Owner"}
        self.resolver = role_for({APP_A: "owner@a.com", APP_B: "owner@b.com"})

    def login(self, tenant_id, identity, origin="https://a.example.com", return_path="/account/"):
        """Run start -> complete -> redeem with Google mocked; returns the redeem result."""
        url = app_auth.start_google_login(tenant_id, {"challenge": CHALLENGE, "returnPath": return_path}, {"origin": origin})["authorizeUrl"]
        state = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))["state"]
        state = state.replace("%3D", "=")
        with mock.patch.object(app_auth, "_google_identity", return_value=identity):
            done = app_auth.complete_google_login(tenant_id, {"code": "c", "state": state}, self.resolver)
        ticket = done["redirectUrl"].split("ticket=")[1]
        return done, ticket, state

    def login_with(self, tenant_id, identity, resolver, origin="https://a.example.com"):
        """Like login(), but with a caller-supplied role resolver (e.g. the real api._resolve_role_for_email)."""
        self.resolver, previous = resolver, self.resolver
        try:
            return self.login(tenant_id, identity, origin=origin)
        finally:
            self.resolver = previous


class TestStart(AppAuthTestCase):
    def test_returns_google_url_with_pkce_and_openid_scopes(self):
        url = app_auth.start_google_login(APP_A, {"challenge": CHALLENGE}, {"origin": "https://a.example.com"})["authorizeUrl"]
        self.assertTrue(url.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        for fragment in ("code_challenge_method=S256", "scope=openid+email+profile", "response_type=code", "nonce="):
            self.assertIn(fragment, url)

    def test_origin_must_belong_to_this_app(self):
        with self.assertRaises(PermissionError):
            app_auth.start_google_login(APP_A, {"challenge": CHALLENGE}, {"origin": "https://b.example.com"})
        with self.assertRaises(PermissionError):
            app_auth.start_google_login(APP_A, {"challenge": CHALLENGE}, {"origin": "https://evil.example"})

    def test_requires_valid_challenge_and_configuration(self):
        with self.assertRaises(ValueError):
            app_auth.start_google_login(APP_A, {"challenge": "short"}, {"origin": "https://a.example.com"})
        with mock.patch.dict("os.environ", {"APP_AUTH_GOOGLE_CLIENT_ID": ""}):
            with self.assertRaises(ValueError):
                app_auth.start_google_login(APP_A, {"challenge": CHALLENGE}, {"origin": "https://a.example.com"})

    def test_unknown_or_inactive_app_is_rejected(self):
        with self.assertRaises(ValueError):
            app_auth.start_google_login("nope", {"challenge": CHALLENGE}, {"origin": "https://a.example.com"})

    def test_return_path_cannot_leave_the_site(self):
        self.assertEqual(app_auth._safe_path("//evil.com"), "")
        self.assertEqual(app_auth._safe_path("https://evil.com"), "")
        self.assertEqual(app_auth._safe_path("/book/?x=1"), "/book/?x=1")


class TestFlow(AppAuthTestCase):
    def test_owner_email_becomes_admin_and_customer_stays_customer(self):
        done, ticket, _ = self.login(APP_A, self.identity)
        self.assertEqual(done["redirectUrl"], f"https://a.example.com/auth/done/?ticket={ticket}")
        session = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})
        self.assertEqual((session["role"], session["email"], session["returnPath"]), ("admin", "owner@a.com", "/account/"))
        self.assertTrue(session["accessToken"].startswith("sess_"))

        _, ticket2, _ = self.login(APP_A, {"sub": "g-2", "email": "fan@gmail.com", "name": "Fan"})
        self.assertEqual(app_auth.redeem_ticket(APP_A, {"ticket": ticket2, "secret": SECRET})["role"], "customer")

    def test_only_a_hash_of_the_session_token_is_stored(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
        stored = [sk for (_, sk) in self.store.items if sk.startswith("APP_SESSION#")]
        self.assertEqual(len(stored), 1)
        self.assertNotIn(token, stored[0])

    def test_ticket_is_single_use_and_needs_the_browser_secret(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        with self.assertRaises(PermissionError):
            app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": "stolen-ticket-wrong-secret"})
        with self.assertRaises(PermissionError):  # burned by the failed attempt
            app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})

    def test_expired_ticket_is_rejected(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        with mock.patch.object(app_auth, "_now", return_value=app_auth._now() + 61):
            with self.assertRaises(PermissionError):
                app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})

    def test_state_is_single_use(self):
        _, _, state = self.login(APP_A, self.identity)
        with mock.patch.object(app_auth, "_google_identity", return_value=self.identity):
            with self.assertRaises(ValueError):
                app_auth.complete_google_login(APP_A, {"code": "c", "state": state}, self.resolver)

    def test_tampered_or_foreign_state_is_rejected(self):
        url = app_auth.start_google_login(APP_A, {"challenge": CHALLENGE}, {"origin": "https://a.example.com"})["authorizeUrl"]
        state = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))["state"].replace("%3D", "=")
        body, mac = state.split(".")
        for bad in (f"{body}.{mac[:-2]}xx", f"x{body}.{mac}", "garbage", ""):
            with self.assertRaises(ValueError):
                app_auth.complete_google_login(APP_A, {"code": "c", "state": bad}, self.resolver)
        with self.assertRaises(ValueError):  # a state issued for app A cannot complete a login on app B
            app_auth.complete_google_login(APP_B, {"code": "c", "state": state}, self.resolver)

    def test_logout_ends_the_session(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
        self.assertIsNotNone(app_auth.session_identity(APP_A, token))
        app_auth.logout(APP_A, token)
        self.assertIsNone(app_auth.session_identity(APP_A, token))

    def test_expired_session_is_rejected(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
        with mock.patch.object(app_auth, "_now", return_value=app_auth._now() + 8 * 24 * 3600):
            self.assertIsNone(app_auth.session_identity(APP_A, token))

    def test_suspended_member_cannot_sign_in_or_keep_a_session(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
        self.store.items[(APP_A, "USER#g-1")]["status"] = "suspended"
        self.assertIsNone(app_auth.session_identity(APP_A, token))
        with self.assertRaises(PermissionError):
            self.login(APP_A, self.identity)


class TestIsolation(AppAuthTestCase):
    def test_a_session_from_one_app_is_worthless_in_another(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
        self.assertEqual(app_auth.session_identity(APP_A, token)["role"], "admin")
        self.assertIsNone(app_auth.session_identity(APP_B, token))

    def test_admin_of_app_a_is_only_a_customer_in_app_b(self):
        _, ticket, _ = self.login(APP_A, self.identity)  # owner of A
        app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})
        _, ticket_b, _ = self.login(APP_B, self.identity, origin="https://b.example.com")  # same Google account on B
        session_b = app_auth.redeem_ticket(APP_B, {"ticket": ticket_b, "secret": SECRET})
        self.assertEqual(session_b["role"], "customer")
        self.assertIn((APP_A, "USER#g-1"), self.store.items)
        self.assertIn((APP_B, "USER#g-1"), self.store.items)
        self.assertEqual(self.store.items[(APP_A, "USER#g-1")]["role"], "admin")

    def test_suspending_in_one_app_does_not_touch_the_other(self):
        for tenant, origin in ((APP_A, "https://a.example.com"), (APP_B, "https://b.example.com")):
            _, ticket, _ = self.login(tenant, self.identity, origin=origin)
            app_auth.redeem_ticket(tenant, {"ticket": ticket, "secret": SECRET})
        self.store.items[(APP_A, "USER#g-1")]["status"] = "suspended"
        with self.assertRaises(PermissionError):
            self.login(APP_A, self.identity)
        self.login(APP_B, self.identity, origin="https://b.example.com")  # still fine


class TestGoogleIdToken(unittest.TestCase):
    def setUp(self):
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from jose import jwk, jwt
        except ImportError:  # pragma: no cover
            self.skipTest("cryptography is not installed")
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        public = private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.jwt, self.pem = jwt, pem
        self.key = {**jwk.construct(public, "RS256").to_dict(), "kid": "k1"}
        for p in (mock.patch.dict("os.environ", ENV), mock.patch.object(app_auth, "_google_keys", lambda force=False: [self.key])):
            p.start()
            self.addCleanup(p.stop)

    def token(self, **overrides):
        claims = {"iss": "https://accounts.google.com", "aud": ENV["APP_AUTH_GOOGLE_CLIENT_ID"], "sub": "123", "email": "A@B.com",
                  "email_verified": True, "name": "A B", "nonce": "n1", "exp": app_auth._now() + 300, **overrides}
        return self.jwt.encode({k: v for k, v in claims.items() if v is not None}, self.pem, algorithm="RS256", headers={"kid": "k1"})

    def test_valid_token_returns_normalised_identity(self):
        self.assertEqual(app_auth._verify_google_id_token(self.token(), "n1"), {"sub": "123", "email": "a@b.com", "name": "A B"})

    def test_rejects_wrong_audience_nonce_issuer_expiry_and_unverified_email(self):
        for bad in (
            self.token(aud="someone-else"),
            self.token(nonce="other"),
            self.token(iss="https://evil.example"),
            self.token(exp=app_auth._now() - 10),
            self.token(email_verified=False),
            self.token(sub=None),
        ):
            with self.assertRaises(ValueError):
                app_auth._verify_google_id_token(bad, "n1")


class TestTenantApiWiring(AppAuthTestCase):
    """Through dispatch_tenant_request: routing, role enforcement and the Cognito-off switch."""

    def setUp(self) -> None:
        super().setUp()
        from tenant_runtime import api

        self.api = api
        for p in (
            mock.patch.object(api, "get_tenant", lambda tid: TENANTS.get(tid)),
            mock.patch.object(api, "list_entities", lambda *a, **k: []),
            mock.patch.object(api, "check_route_access", lambda tenant, resource: (True, None)),
        ):
            p.start()
            self.addCleanup(p.stop)

    def call(self, tenant_id, method, path, body=None, token=None, origin=None):
        headers = {}
        if token:
            headers["authorization"] = f"Bearer {token}"
        if origin:
            headers["origin"] = origin
        return self.api.dispatch_tenant_request(tenant_id, method, path, body or {}, headers)

    def session_for(self, tenant_id, identity, origin):
        _, ticket, _ = self.login(tenant_id, identity, origin=origin)
        return app_auth.redeem_ticket(tenant_id, {"ticket": ticket, "secret": SECRET})["accessToken"]

    def test_google_routes_are_public_and_start_returns_a_google_url(self):
        status, body = self.call(APP_A, "POST", "auth/google/start", {"challenge": CHALLENGE}, origin="https://a.example.com")
        self.assertEqual(status, 200)
        self.assertTrue(body["authorizeUrl"].startswith("https://accounts.google.com/"))

    def test_start_from_a_foreign_origin_is_forbidden(self):
        status, _ = self.call(APP_A, "POST", "auth/google/start", {"challenge": CHALLENGE}, origin="https://evil.example")
        self.assertEqual(status, 403)

    def test_admin_session_reaches_admin_routes_only_in_its_own_app(self):
        self.api.get_tenant = lambda tid: TENANTS.get(tid)
        token = self.session_for(APP_A, self.identity, "https://a.example.com")  # owner of app A
        self.assertEqual(self.call(APP_A, "GET", "customers", token=token)[0], 200)
        self.assertEqual(self.call(APP_B, "GET", "customers", token=token)[0], 401)

    def test_customer_session_is_blocked_from_admin_routes(self):
        token = self.session_for(APP_A, {"sub": "g-9", "email": "fan@gmail.com", "name": "Fan"}, "https://a.example.com")
        self.assertEqual(self.call(APP_A, "GET", "customers", token=token)[0], 403)

    def test_logout_route_ends_the_session(self):
        token = self.session_for(APP_A, self.identity, "https://a.example.com")
        self.assertEqual(self.call(APP_A, "POST", "auth/logout", token=token)[0], 200)
        self.assertEqual(self.call(APP_A, "GET", "customers", token=token)[0], 401)

    def test_password_and_cognito_routes_are_off_by_default(self):
        for path in ("auth/signin", "auth/signup"):
            status, body = self.call(APP_A, "POST", path, {"email": "a@b.com", "password": "x" * 10})
            self.assertEqual(status, 400)
            self.assertIn("Google", body["error"])
        self.assertEqual(self.call(APP_A, "POST", "auth/oauth/authorize", {"redirectUri": "https://x"})[0], 400)

    def _store_backed(self):
        """Point api.py and extended_api at the fake store (they import repository functions by name)."""
        from tenant_runtime import extended_api, vertical_modules

        def list_users(tenant_id, entity_type, limit=100):
            return [i for (t, _), i in self.store.items.items() if t == tenant_id and i.get("entity_type") == entity_type]

        for p in (
            mock.patch.object(self.api, "get_entity", self.store.get_entity),
            mock.patch.object(self.api, "put_entity", self.store.put_entity),
            mock.patch("tenant_runtime.repository.get_entity", self.store.get_entity),
            mock.patch("tenant_runtime.repository.put_entity", self.store.put_entity),
            mock.patch.object(extended_api, "list_entities", list_users),
            mock.patch.object(vertical_modules, "anonymize_phi_for_user", return_value=0),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_customer_can_save_their_profile_and_keeps_their_google_identity(self):
        self._store_backed()
        token = self.session_for(APP_A, {"sub": "g-5", "email": "fan@gmail.com", "name": "Fan"}, "https://a.example.com")
        status, body = self.call(APP_A, "PATCH", "profile", {"name": "Fan Two", "phone": "+910000000000"}, token=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["profile"]["name"], "Fan Two")
        user = self.store.items[(APP_A, "USER#g-5")]
        self.assertEqual((user["provider"], user["status"], user["role"]), ("google", "active", "customer"))
        self.assertIsNotNone(app_auth.session_identity(APP_A, token))

    def test_a_google_member_cannot_change_the_verified_email(self):
        self._store_backed()
        token = self.session_for(APP_A, {"sub": "g-5", "email": "fan@gmail.com", "name": "Fan"}, "https://a.example.com")
        self.call(APP_A, "PATCH", "profile", {"name": "Fan", "email": "owner@a.com"}, token=token)
        self.assertEqual(self.store.items[(APP_A, "USER#g-5")]["email"], "fan@gmail.com")

    def test_a_member_can_only_delete_their_own_account(self):
        self._store_backed()
        owner_token = self.session_for(APP_A, self.identity, "https://a.example.com")  # owner of A
        fan_token = self.session_for(APP_A, {"sub": "g-5", "email": "fan@gmail.com", "name": "Fan"}, "https://a.example.com")
        status, _ = self.call(APP_A, "POST", "account/delete", {"confirm": True, "email": "owner@a.com"}, token=fan_token)
        self.assertEqual(status, 200)
        self.assertEqual(self.store.items[(APP_A, "USER#g-5")]["status"], "deleted")  # the caller, not the email they sent
        self.assertEqual(self.store.items[(APP_A, "USER#g-1")]["status"], "active")
        self.assertIsNone(app_auth.session_identity(APP_A, fan_token))
        self.assertIsNotNone(app_auth.session_identity(APP_A, owner_token))
        with self.assertRaises(PermissionError):  # a deleted member cannot sign back in
            self.login(APP_A, {"sub": "g-5", "email": "fan@gmail.com", "name": "Fan"})

    def test_account_delete_never_touches_cognito_while_it_is_off(self):
        self._store_backed()
        token = self.session_for(APP_A, {"sub": "g-5", "email": "fan@gmail.com", "name": "Fan"}, "https://a.example.com")
        with mock.patch.dict("os.environ", {"COGNITO_USER_POOL_ID": "pool"}), mock.patch("boto3.client") as client:
            _, body = self.call(APP_A, "POST", "account/delete", {"confirm": True}, token=token)
        client.assert_not_called()
        self.assertFalse(body["cognitoDisabled"])

    def test_an_existing_customer_is_promoted_once_the_owner_email_is_recorded(self):
        """Regression: the member's own row used to decide their role, so owners stayed customers forever."""
        self._store_backed()

        def list_users(tenant_id, entity_type, limit=100):
            return [i for (t, _), i in self.store.items.items() if t == tenant_id and i.get("entity_type") == entity_type]

        tenant = {**TENANTS[APP_A], "owner_email": ""}
        with mock.patch.object(self.api, "get_tenant", lambda tid: tenant), \
             mock.patch.object(self.api, "list_entities", list_users), \
             mock.patch("services.provisioned_access.get_provisioned_access", return_value={}):
            _, ticket, _ = self.login_with(APP_A, self.identity, self.api._resolve_role_for_email)
            self.assertEqual(app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["role"], "customer")
            tenant["owner_email"] = "owner@a.com"  # the owner is now on record
            _, ticket, _ = self.login_with(APP_A, self.identity, self.api._resolve_role_for_email)
            self.assertEqual(app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["role"], "admin")

    def test_google_member_cannot_use_the_local_password_path(self):
        self.session_for(APP_A, {"sub": "g-7", "email": "g@gmail.com", "name": "G"}, "https://a.example.com")
        user = self.store.items[(APP_A, "USER#g-7")]
        with mock.patch.object(self.api, "_find_local_user", return_value=user):
            with self.assertRaises(ValueError):
                self.api._local_signin_response(APP_A, "g@gmail.com", "anything")


class TestAccountBadgeData(AppAuthTestCase):
    """What the round account badge shows: a per-app user ID, and /auth/me as the source of truth."""

    def test_user_ref_is_short_stable_and_different_in_every_app(self):
        a1, a2 = app_auth.member_ref(APP_A, "g-1"), app_auth.member_ref(APP_A, "g-1")
        self.assertEqual(a1, a2)
        self.assertEqual(len(a1), 10)
        self.assertNotIn("g-1", a1)
        self.assertNotEqual(a1, app_auth.member_ref(APP_B, "g-1"))
        self.assertNotEqual(a1, app_auth.member_ref(APP_A, "g-2"))

    def test_redeem_and_session_identity_carry_the_ref_and_provider(self):
        _, ticket, _ = self.login(APP_A, self.identity)
        session = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})
        self.assertEqual(session["userRef"], app_auth.member_ref(APP_A, "g-1"))
        self.assertEqual(session["provider"], "google")
        who = app_auth.session_identity(APP_A, session["accessToken"])
        self.assertEqual((who["userRef"], who["provider"]), (session["userRef"], "google"))

    def test_me_route_returns_current_details_and_rejects_bad_tokens(self):
        from tenant_runtime import api

        with mock.patch.object(api, "get_tenant", lambda tid: TENANTS.get(tid)), \
             mock.patch.object(api, "check_route_access", lambda tenant, resource: (True, None)):
            _, ticket, _ = self.login(APP_A, self.identity)
            token = app_auth.redeem_ticket(APP_A, {"ticket": ticket, "secret": SECRET})["accessToken"]
            ok = api.dispatch_tenant_request(APP_A, "GET", "auth/me", {}, {"authorization": f"Bearer {token}"})
            self.assertEqual(ok[0], 200)
            self.assertEqual(set(ok[1]), {"email", "name", "role", "userRef", "provider"})
            self.assertEqual(ok[1]["role"], "admin")
            self.assertEqual(api.dispatch_tenant_request(APP_B, "GET", "auth/me", {}, {"authorization": f"Bearer {token}"})[0], 401)
            self.assertEqual(api.dispatch_tenant_request(APP_A, "GET", "auth/me", {}, {})[0], 401)


class TestGateChecks(AppAuthTestCase):
    """The production gate's Google checks, with the HTTP layer faked."""

    def test_google_start_check_passes_and_fails(self):
        from sf2 import production_e2e_gate as gate

        ok = (200, {"authorizeUrl": "https://accounts.google.com/o/oauth2/v2/auth?x=1"})
        with mock.patch.object(gate, "_json_request", return_value=ok):
            self.assertEqual(gate.validate_google_start("https://api/apps/t", "https://a.example.com")[0], [])
        with mock.patch.object(gate, "_json_request", return_value=(400, {"error": "Google sign-in is not configured."})):
            issues = gate.validate_google_start("https://api/apps/t", "https://a.example.com")[0]
        self.assertIn("not configured", issues[0])

    def test_session_isolation_check_reports_leaks(self):
        from sf2 import production_e2e_gate as gate

        def fake(url, headers=None, **kw):
            token = headers["Authorization"].split()[1]
            for tenant in (APP_A, "tenant-qa-isolation-probe"):
                identity = app_auth.session_identity(tenant, token)
                if identity:
                    break
            else:
                return 401, {}
            return (200 if identity["role"] == "admin" else 403), {}

        # the probe tenant exists only as a partition of sessions, so the fake treats its token as a foreign app's
        def strict(url, headers=None, **kw):
            token = headers["Authorization"].split()[1]
            identity = app_auth.session_identity(APP_A, token)
            if not identity:
                return 401, {}
            return (200 if identity["role"] == "admin" else 403), {}

        config = {"tenantId": APP_A}
        with mock.patch.object(gate, "_json_request", side_effect=strict):
            self.assertEqual(gate.validate_session_isolation("https://api/apps/a", config)[0], [])
        with mock.patch.object(gate, "_json_request", side_effect=lambda *a, **k: (200, {})):  # everything allowed = a leak
            issues = gate.validate_session_isolation("https://api/apps/a", config)[0]
        self.assertEqual(len(issues), 2)
        self.assertEqual([k for k in self.store.items if k[1].startswith(("USER#qa-", "APP_SESSION#"))], [])


class TestQaSessionAndSwitch(AppAuthTestCase):
    def test_qa_session_works_then_cleans_up(self):
        with app_auth.qa_session(APP_A, "admin") as token:
            self.assertEqual(app_auth.session_identity(APP_A, token)["role"], "admin")
            self.assertIsNone(app_auth.session_identity(APP_B, token))
        self.assertIsNone(app_auth.session_identity(APP_A, token))
        self.assertEqual([k for k in self.store.items if k[1].startswith("USER#qa-")], [])

    def test_cognito_is_off_unless_explicitly_enabled(self):
        self.assertFalse(app_auth.cognito_enabled())
        with mock.patch.dict("os.environ", {"APP_AUTH_COGNITO_ENABLED": "true"}):
            self.assertTrue(app_auth.cognito_enabled())


if __name__ == "__main__":
    unittest.main()
