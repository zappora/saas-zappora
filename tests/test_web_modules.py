"""Tests for reusable web modules, sub-vertical profiles, design/copy validation and the owner-editable site."""

from __future__ import annotations

import contextlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "zappora-backend"))

from sf2 import bedrock_production  # noqa: E402
from sf2.monorepo_codegen import build_tenant_web_config  # noqa: E402
from sf2.web_modules import build_design, detect_subvertical, get_profile, resolve_modules  # noqa: E402
from tenant_runtime.site_design import DESIGN_OPTIONS, normalize_copy, normalize_design, public_site, update_site  # noqa: E402

TENANT = {"tenantId": "t1", "apiUrl": "https://api.example.com/t1", "features": ["booking", "payments"]}


class TestSubverticals(unittest.TestCase):
    def test_detects_from_owner_text(self):
        self.assertEqual(detect_subvertical("beauty", "Fade Factory barber and beard studio"), "barber")
        self.assertEqual(detect_subvertical("beauty", "luxury spa with massage"), "spa")
        self.assertEqual(detect_subvertical("fitness", "sunrise yoga and pilates"), "yoga")
        self.assertEqual(detect_subvertical("fitness", "CrossFit box in Pune"), "crossfit")

    def test_category_label_alone_does_not_force_spa(self):
        # "Beauty & Wellness" is the category, not owner text; "create app for salon" must stay salon.
        self.assertEqual(detect_subvertical("beauty", "create app for salon"), "salon")
        self.assertEqual(detect_subvertical("beauty", ""), "salon")

    def test_profiles_change_labels(self):
        self.assertEqual(get_profile("beauty", "spa")["labels"]["staffSingular"], "Therapist")
        self.assertEqual(get_profile("fitness", "yoga")["labels"]["bookingSingular"], "Class")
        self.assertEqual(get_profile("retail", "anything")["labels"]["staffSingular"], "Staff member")


class TestModules(unittest.TestCase):
    def test_plan_features_gate_modules(self):
        mods = resolve_modules(["booking", "payments"])
        self.assertIn("booking", mods)
        self.assertIn("packages", mods)
        self.assertNotIn("admin_customers", mods)  # needs crm
        self.assertNotIn("admin_analytics", mods)  # needs analytics
        self.assertIn("admin_website", mods)

    def test_no_feature_info_enables_all(self):
        self.assertIn("admin_analytics", resolve_modules([]))

    def test_config_uses_modules(self):
        cfg = build_tenant_web_config({"appName": "Glow", "vertical": "beauty"}, TENANT, {"prompt": "nail studio"})
        self.assertEqual(cfg["subvertical"], "nail")
        self.assertNotIn("admin_analytics", cfg["modules"])


class TestDesignVariation(unittest.TestCase):
    def test_two_tenants_same_subvertical_differ(self):
        profile = get_profile("beauty", "salon")
        designs = {json.dumps(build_design(f"tenant_{i}", profile, None, "#7c3aed"), sort_keys=True) for i in range(8)}
        self.assertGreater(len(designs), 1)

    def test_same_tenant_is_stable(self):
        profile = get_profile("fitness", "gym")
        self.assertEqual(build_design("t1", profile, None, "#111111"), build_design("t1", profile, None, "#111111"))

    def test_profile_defaults_win_over_seed(self):
        design = build_design("any", get_profile("beauty", "barber"), None, "#222222")
        self.assertEqual((design["tone"], design["typography"]), ("dark", "bold"))

    def test_brief_overrides_are_validated(self):
        design = build_design("t1", get_profile("beauty", "salon"),
                              {"layout": "banner", "tone": "neon", "sectionOrder": ["faq", "bogus", "faq", "team"]}, "#7c3aed")
        self.assertEqual(design["layout"], "banner")
        self.assertIn(design["tone"], DESIGN_OPTIONS["tone"])
        self.assertEqual(design["sectionOrder"], ["faq", "team"])

    def test_bad_colour_rejected(self):
        self.assertEqual(normalize_design({"primary": "red;background:url(x)"}, {"primary": "#000000"})["primary"], "#000000")


class TestCopy(unittest.TestCase):
    def test_slop_falls_back_per_field(self):
        copy = normalize_copy(
            {"heroTitle": "Elevate your look", "heroSubtitle": "Walk-ins welcome near FC Road.", "highlights": ["Unlock beauty", "Open Sundays"]},
            {"heroTitle": "Glow Salon"},
        )
        self.assertEqual(copy["heroTitle"], "Glow Salon")
        self.assertEqual(copy["heroSubtitle"], "Walk-ins welcome near FC Road.")
        self.assertEqual(copy["highlights"], ["Open Sundays"])

    def test_owner_copy_kept_as_written(self):
        self.assertEqual(normalize_copy({"heroTitle": "Elevate with us"}, owner=True)["heroTitle"], "Elevate with us")

    def test_owner_can_clear_fields(self):
        prior = {"about": "Old story", "heroSubtitle": "Keep me", "highlights": ["a"], "faq": [{"q": "q?", "a": "a."}]}
        copy = normalize_copy({"about": "", "highlights": [], "faq": []}, prior, owner=True)
        self.assertEqual(copy["about"], "")
        self.assertEqual(copy["heroSubtitle"], "Keep me")  # not sent, so unchanged
        self.assertEqual((copy["highlights"], copy["faq"]), ([], []))

    def test_ai_empty_values_keep_fallback(self):
        self.assertEqual(normalize_copy({"about": ""}, {"about": "Curated"})["about"], "Curated")

    def test_strips_markup_and_limits_length(self):
        copy = normalize_copy({"tagline": "<script>x</script>" + "a" * 200})
        self.assertNotIn("<", copy["tagline"])
        self.assertLessEqual(len(copy["tagline"]), 60)


class FakeRepo:
    """In-memory stand-in for tenant_runtime.repository (tenant_id + entity_sk keys)."""

    def __init__(self):
        self.items = {}

    def put_entity(self, tenant_id, entity_type, payload, entity_id=None):
        item = {"tenant_id": tenant_id, "entity_sk": f"{entity_type}#{entity_id}", "entity_type": entity_type,
                "entity_id": entity_id, "created_at": "2026-01-01T00:00:00+00:00", **payload}
        self.items[(tenant_id, item["entity_sk"])] = item
        return item

    def get_entity(self, tenant_id, entity_sk):
        return self.items.get((tenant_id, entity_sk))

    def list_entities(self, tenant_id, entity_type, limit=100):
        return [v for (t, _), v in self.items.items() if t == tenant_id and v["entity_type"] == entity_type][:limit]

    def patch(self, *modules):
        patches = []
        for module in modules:
            for name in ("put_entity", "get_entity", "list_entities"):
                if hasattr(module, name):
                    patches.append(mock.patch.object(module, name, side_effect=getattr(self, name)))
        return patches


class TestOwnerSite(unittest.TestCase):
    def test_public_site_drops_unsafe_urls(self):
        site = public_site({"heroImageUrl": 'https://x.com/a.jpg") ;', "logoUrl": "http://x.com/l.png",
                            "galleryImages": ["https://cdn.x.com/1.jpg", "javascript:alert(1)"]})
        self.assertEqual(site["heroImageUrl"], "")
        self.assertEqual(site["logoUrl"], "")
        self.assertEqual(site["galleryImages"], ["https://cdn.x.com/1.jpg"])

    def test_images_fall_back_to_branding_until_site_sets_them(self):
        branding = {"heroImageUrl": "https://cdn.x.com/old.jpg"}
        self.assertEqual(public_site({}, branding)["heroImageUrl"], "https://cdn.x.com/old.jpg")
        self.assertEqual(public_site({"heroImageUrl": ""}, branding)["heroImageUrl"], "")

    def test_update_site_validates_merges_and_clears(self):
        from tenant_runtime import repository

        repo = FakeRepo()
        with contextlib.ExitStack() as stack:
            for p in repo.patch(repository):
                stack.enter_context(p)
            update_site("t1", {"design": {"layout": "split"}, "copy": {"heroTitle": "Old", "about": "Story"},
                               "heroImageUrl": "https://cdn.x.com/h.jpg", "galleryImages": ["https://cdn.x.com/1.jpg"]})
            site = update_site("t1", {"design": {"tone": "dark", "layout": "nope"}, "copy": {"about": ""}, "heroImageUrl": ""})
            with self.assertRaises(ValueError):
                update_site("t1", {"logoUrl": "javascript:alert(1)"})
        self.assertEqual(site["design"], {"layout": "split", "tone": "dark"})
        self.assertEqual(site["copy"], {"heroTitle": "Old", "about": ""})
        self.assertEqual(site["heroImageUrl"], "")
        self.assertEqual(site["galleryImages"], ["https://cdn.x.com/1.jpg"])  # not sent, so kept


class TestReviews(unittest.TestCase):
    def setUp(self):
        from tenant_runtime import reviews

        self.reviews = reviews
        self.repo = FakeRepo()
        self.stack = contextlib.ExitStack()
        for p in self.repo.patch(reviews):
            self.stack.enter_context(p)
        self.repo.put_entity("t1", "BOOKING", {"customerEmail": "asha@x.in", "start": "2026-01-02T10:00:00Z",
                                               "status": "confirmed", "serviceName": "Haircut"}, entity_id="b1")
        self.repo.put_entity("t1", "BOOKING", {"customerEmail": "asha@x.in", "start": "2999-01-01T10:00:00Z",
                                               "status": "confirmed"}, entity_id="future")
        self.repo.put_entity("t1", "BOOKING", {"customerEmail": "ravi@x.in", "start": "2026-01-02T10:00:00Z",
                                               "status": "confirmed"}, entity_id="other")

    def tearDown(self):
        self.stack.close()

    def _review(self, actor="asha@x.in", **overrides):
        body = {"bookingId": "b1", "rating": 5, "text": "Great cut, on time.", "authorName": "Asha", **overrides}
        return self.reviews.create_review("t1", body, actor)

    def test_verified_review_starts_pending_and_is_not_public(self):
        review = self._review()
        self.assertEqual((review["status"], review["serviceName"]), ("pending", "Haircut"))
        public = self.reviews.list_reviews("t1")
        self.assertEqual((public["reviews"], public["summary"]["count"]), ([], 0))
        self.assertEqual(len(self.reviews.list_reviews("t1", owner_view=True)["reviews"]), 1)

    def test_rejects_unverified_or_invalid_reviews(self):
        with self.assertRaises(PermissionError):
            self.reviews.create_review("t1", {"bookingId": "other", "rating": 5, "text": "Not my booking at all"}, "asha@x.in")
        with self.assertRaises(PermissionError):
            self.reviews.create_review("t1", {"bookingId": "b1", "rating": 5, "text": "Anonymous review"}, "anonymous")
        for bad in ({"bookingId": "future"}, {"rating": 0}, {"rating": "six"}, {"text": "short"}):
            with self.assertRaises(ValueError, msg=bad):
                self._review(**bad)

    def test_one_review_per_booking(self):
        self._review()
        with self.assertRaises(ValueError):
            self._review()

    def test_moderation_publishes_and_replies_without_editing_text(self):
        review = self._review(rating=4)
        moderated = self.reviews.moderate_review("t1", review["id"], {"status": "published", "reply": "Thank you!", "text": "edited"})
        self.assertEqual((moderated["text"], moderated["reply"]), ("Great cut, on time.", "Thank you!"))
        public = self.reviews.list_reviews("t1")
        self.assertEqual(public["summary"], {"count": 1, "average": 4.0})
        self.assertNotIn("customerEmail", json.dumps(public))
        with self.assertRaises(ValueError):
            self.reviews.moderate_review("t1", review["id"], {"status": "deleted"})


class TestReviewRoutes(unittest.TestCase):
    def _call(self, method, path, role, body=None, auth=True):
        from tenant_runtime import api

        headers = {"Authorization": "Bearer tok"} if auth else {}
        with mock.patch.object(api, "_validate_tenant_access", return_value=({"status": "live"}, None, role)), \
             mock.patch.object(api, "get_tenant", return_value={"status": "live"}), \
             mock.patch.object(api, "_resolve_actor", return_value="asha@x.in"), \
             mock.patch.object(api.reviews_api, "create_review", return_value={"id": "r1"}) as create, \
             mock.patch.object(api.reviews_api, "moderate_review", return_value={"id": "r1"}) as moderate, \
             mock.patch.object(api.reviews_api, "list_reviews", side_effect=lambda t, owner_view=False: {"ownerView": owner_view}):
            status, payload = api.dispatch_tenant_request("t1", method, path, body or {}, headers)
        return status, payload, create, moderate

    def test_public_get_is_published_only_and_owner_sees_queue(self):
        self.assertEqual(self._call("GET", "/reviews", None, auth=False)[:2], (200, {"ownerView": False}))
        self.assertEqual(self._call("GET", "/reviews", "owner")[:2], (200, {"ownerView": True}))
        self.assertEqual(self._call("GET", "/reviews", "customer")[:2], (200, {"ownerView": False}))

    def test_only_customers_post_and_only_owners_moderate(self):
        self.assertEqual(self._call("POST", "/reviews", "customer", {"bookingId": "b1"})[0], 201)
        self.assertEqual(self._call("POST", "/reviews", "owner", {"bookingId": "b1"})[0], 403)
        self.assertEqual(self._call("POST", "/reviews", "stylist")[0], 403)
        self.assertEqual(self._call("PATCH", "/reviews/r1", "customer", {"status": "published"})[0], 403)
        self.assertEqual(self._call("PATCH", "/reviews/r1", "owner", {"status": "published"})[0], 200)

    def test_site_edit_is_owner_only(self):
        from tenant_runtime import api

        with mock.patch.object(api, "update_site", return_value={}):
            self.assertEqual(self._call("PATCH", "/site", "customer", {})[0], 403)
            self.assertEqual(self._call("PATCH", "/site", "stylist", {})[0], 403)
            self.assertEqual(self._call("PATCH", "/site", "owner", {})[0], 200)


class TestPublicConfigRoute(unittest.TestCase):
    def test_get_config_includes_site_without_private_branding(self):
        from tenant_runtime import api, repository

        repo = FakeRepo()
        repo.put_entity("t1", "SITE", {"design": {"layout": "banner"}, "copy": {"heroTitle": "Kesh"}}, entity_id="site")
        repo.put_entity("t1", "BRANDING", {"customDomain": "kesh.in", "domainProvisioning": {"certArn": "arn:secret"}},
                        entity_id="branding")
        with contextlib.ExitStack() as stack, \
             mock.patch.object(api, "get_tenant", return_value={"app_name": "Kesh", "api_url": "https://a"}):
            for p in repo.patch(repository):
                stack.enter_context(p)
            site = api.get_config("t1")["site"]
        self.assertEqual(site["design"], {"layout": "banner"})
        self.assertEqual(site["copy"]["heroTitle"], "Kesh")
        self.assertNotIn("arn:secret", json.dumps(site))


class TestWebBrief(unittest.TestCase):
    def test_brief_parsed_from_bedrock_json(self):
        raw = '```json\n{"copy": {"heroTitle": "Kesh Studio"}, "design": {"layout": "editorial"}}\n```'
        with mock.patch.object(bedrock_production, "bedrock_enabled", return_value=True), \
             mock.patch.object(bedrock_production, "converse_execution", return_value=raw):
            brief = bedrock_production.generate_web_brief({"appName": "Kesh", "businessCategory": "Beauty & Wellness"})
        self.assertEqual(brief["design"]["layout"], "editorial")
        self.assertEqual(brief["source"], "bedrock")

    def test_brief_failure_returns_empty(self):
        with mock.patch.object(bedrock_production, "bedrock_enabled", return_value=True), \
             mock.patch.object(bedrock_production, "converse_execution", side_effect=RuntimeError("throttled")):
            self.assertEqual(bedrock_production.generate_web_brief({"appName": "X"}), {})

    def test_brief_feeds_config(self):
        cfg = build_tenant_web_config(
            {"appName": "Kesh", "vertical": "beauty", "webBrief": {"copy": {"heroTitle": "Kesh Studio, Baner"}, "design": {"layout": "centered"}}},
            TENANT, {"prompt": "hair salon"},
        )
        self.assertEqual(cfg["copy"]["heroTitle"], "Kesh Studio, Baner")
        self.assertEqual(cfg["design"]["layout"], "centered")


if __name__ == "__main__":
    unittest.main()
