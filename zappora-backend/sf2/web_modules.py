"""Reusable tenant-web feature modules and sub-vertical profiles (docs/specs/web-app-generation.md).

One registry serves every domain: a profile picks labels, home sections and design defaults; plan features
decide which modules are switched on. The tenant API still enforces plan gates and RBAC server-side.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from tenant_runtime.site_design import DESIGN_OPTIONS, normalize_copy, normalize_design

# module id -> plan feature that must be enabled (None = always on)
MODULES: Dict[str, Optional[str]] = {
    "services": None,
    "booking": "booking",
    "packages": "payments",
    "team": None,
    "reviews": "booking",  # reviews are tied to verified bookings
    "location": None,
    "account": None,
    "admin_bookings": "booking",
    "admin_customers": "crm",
    "admin_analytics": "analytics",
    "admin_reviews": "booking",
    "admin_website": None,
}

_BASE_SECTIONS = ["highlights", "services", "packages", "team", "reviews", "about", "gallery", "faq", "location"]


def _profile(keywords: tuple, staff: str, booking: str, design: Dict[str, str], subtitle: str, **extra: Any) -> Dict[str, Any]:
    return {
        "keywords": keywords,
        "labels": {
            "staffSingular": staff,
            "staffPlural": extra.get("staffPlural", f"{staff}s"),
            "bookingSingular": booking,
            "catalogTitle": extra.get("catalogTitle", "Services"),
            "packagesTitle": extra.get("packagesTitle", "Packages & memberships"),
        },
        "design": design,
        "sections": extra.get("sections", _BASE_SECTIONS),
        "subtitle": subtitle,
    }


# Order matters: the first profile whose keyword appears in the business text wins.
PROFILES: Dict[str, Dict[str, Dict[str, Any]]] = {
    "beauty": {
        "barber": _profile(("barber", "grooming", "men's salon", "beard"), "Barber", "Appointment",
                           {"typography": "bold", "tone": "dark", "shape": "sharp", "density": "compact"},
                           "Sharp cuts, clean fades and beard work. Pick your barber and your time.",
                           catalogTitle="Cuts & grooming"),
        "bridal": _profile(("bridal", "makeup", "mua", "wedding"), "Makeup artist", "Consultation",
                           {"typography": "elegant", "tone": "warm", "shape": "soft", "density": "airy"},
                           "Bridal and occasion makeup, planned around your day.",
                           catalogTitle="Looks & packages",
                           sections=["highlights", "gallery", "reviews", "services", "packages", "team", "about", "faq", "location"]),
        "nail": _profile(("nail", "manicure", "pedicure"), "Nail artist", "Appointment",
                         {"typography": "friendly", "tone": "light", "shape": "round", "density": "airy"},
                         "Manicures, pedicures and nail art. Book a chair in a minute.",
                         sections=["highlights", "services", "gallery", "reviews", "packages", "team", "about", "faq", "location"]),
        "salon": _profile(("salon", "hair", "unisex", "parlour", "parlor"), "Stylist", "Appointment",
                          {"typography": "modern", "tone": "light", "shape": "round"},
                          "Cuts, colour and care from stylists who listen. Book the stylist you like."),
        "spa": _profile(("spa", "massage", "therapy", "wellness"), "Therapist", "Treatment",
                        {"typography": "elegant", "tone": "warm", "shape": "soft", "density": "airy"},
                        "Massages and treatments in a quiet space. Choose your therapist and slot.",
                        catalogTitle="Treatments"),
    },
    "fitness": {
        "yoga": _profile(("yoga", "pilates", "meditation", "breathwork"), "Instructor", "Class",
                         {"typography": "friendly", "tone": "light", "shape": "round", "density": "airy"},
                         "Small-group yoga and pilates classes. Reserve your mat ahead of time.",
                         catalogTitle="Classes"),
        "crossfit": _profile(("crossfit", "functional", "hiit", "boxing", "mma", "strength"), "Coach", "Class",
                             {"typography": "bold", "tone": "dark", "shape": "sharp", "density": "compact"},
                             "Coached strength and conditioning classes. Book your spot in the next session.",
                             catalogTitle="Classes"),
        "dance": _profile(("dance", "zumba", "bollywood", "salsa"), "Instructor", "Class",
                          {"typography": "friendly", "tone": "warm", "shape": "round"},
                          "Dance and Zumba batches for every level. Pick a class and join in.",
                          catalogTitle="Classes"),
        "gym": _profile(("gym", "fitness", "workout", "personal training"), "Trainer", "Session",
                        {"typography": "bold", "tone": "dark", "shape": "sharp", "density": "compact"},
                        "Gym floor, group classes and personal training. Book a session or a membership.",
                        packagesTitle="Memberships"),
    },
    "default": {
        "general": _profile((), "Staff member", "Booking", {"typography": "modern", "tone": "light", "shape": "soft"},
                            "Book our services online and manage everything from your account.",
                            staffPlural="Team"),
    },
}

_DEFAULT_SUBVERTICAL = {"beauty": "salon", "fitness": "gym", "default": "general"}


def detect_subvertical(vertical_key: str, text: str) -> str:
    """Pick the sub-vertical from business text (prompt, name). Never from the broad category label."""
    profiles = PROFILES.get(vertical_key) or PROFILES["default"]
    haystack = (text or "").lower()
    for sub, profile in profiles.items():
        if any(k in haystack for k in profile["keywords"]):
            return sub
    return _DEFAULT_SUBVERTICAL.get(vertical_key, "general")


def get_profile(vertical_key: str, subvertical: str) -> Dict[str, Any]:
    profiles = PROFILES.get(vertical_key) or PROFILES["default"]
    return profiles.get(subvertical) or profiles[_DEFAULT_SUBVERTICAL.get(vertical_key, "general")]


def resolve_modules(features: List[str]) -> List[str]:
    """Modules allowed by plan features. Empty feature list means no plan info, so enable all."""
    enabled = set(features or [])
    return [m for m, feature in MODULES.items() if not enabled or feature is None or feature in enabled]


def _seeded_choice(seed: str, key: str) -> str:
    options = DESIGN_OPTIONS[key]
    digest = hashlib.sha256(f"{seed}:{key}".encode()).digest()
    return options[digest[0] % len(options)]


def build_design(seed: str, profile: Dict[str, Any], brief_design: Any, primary: str) -> Dict[str, Any]:
    """Profile defaults, then per-tenant seeded picks for unset dimensions, then validated AI brief overrides."""
    base: Dict[str, Any] = dict(profile["design"])
    for key in DESIGN_OPTIONS:
        base.setdefault(key, _seeded_choice(seed, key))
    base["sectionOrder"] = list(profile["sections"])
    base["primary"] = primary
    return normalize_design(brief_design, base)


def build_copy(app_name: str, city: str, profile: Dict[str, Any], brief_copy: Any) -> Dict[str, Any]:
    labels = profile["labels"]
    fallback = {
        "heroTitle": app_name,
        "heroSubtitle": profile["subtitle"],
        "tagline": f"{app_name}{' · ' + city if city else ''}",
        "about": "",
        "highlights": [
            f"Book your {labels['bookingSingular'].lower()} online, any time",
            f"Choose your {labels['staffSingular'].lower()}",
            "Pay securely with UPI or card",
        ],
        "faq": [],
    }
    return normalize_copy(brief_copy, fallback)
