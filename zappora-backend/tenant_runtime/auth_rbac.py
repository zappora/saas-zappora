"""Role-based access control for tenant API routes."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

# Routes requiring authentication and allowed roles (industry-standard staff portals)
ROUTE_ROLES: Dict[str, Set[str]] = {
    "analytics": {"admin", "owner"},
    "customers": {"admin", "owner", "trainer", "staff", "employee"},
    "payments": {"admin", "owner", "customer", "trainer", "staff"},
    "inventory": {"admin", "owner", "trainer", "staff"},
    "crm": {"admin", "owner"},
    "api-keys": {"admin", "owner"},
    "branding": {"admin", "owner"},
    "site": {"admin", "owner"},
    # Customers write reviews; owners moderate. Handlers in api._reviews_route enforce which method each may use.
    "reviews": {"admin", "owner", "customer"},
    "media": {"admin", "owner", "customer", "trainer", "staff"},
    "admin": {"admin", "owner"},
    "email": {"admin", "owner", "trainer", "staff"},
    "whatsapp": {"admin", "owner", "trainer", "staff"},
    "push": {"admin", "owner"},
    "maps": {"admin", "owner", "trainer", "staff", "customer"},
    "ai": {"admin", "owner", "trainer", "staff", "employee", "customer"},
    "roles": {"admin", "owner"},
    "cart": {"admin", "owner", "customer"},
    "orders": {"admin", "owner", "trainer", "staff", "customer"},
    "kitchen": {"admin", "owner", "trainer", "staff"},
    "enrollments": {"admin", "owner", "trainer", "customer"},
    "jobs": {"admin", "owner", "trainer", "staff"},
    "consent": {"admin", "owner", "trainer"},
    "patients": {"admin", "owner", "trainer"},
    "encounters": {"admin", "owner", "trainer"},
    "baa": {"admin", "owner"},
    "bookings": {"admin", "owner", "trainer", "staff", "employee", "customer"},
    "profile": {"admin", "owner", "trainer", "staff", "employee", "customer"},
}

READ_ONLY_CUSTOMER_RESOURCES = {"bookings", "orders"}


def normalize_role(role: str) -> str:
    role = (role or "customer").lower()
    if role in ("owner", "manager"):
        return "admin"
    if role in ("stylist", "staff", "employee", "coach", "doctor", "host", "associate"):
        return "trainer"
    if role in ("member", "client", "guest", "shopper"):
        return "customer"
    return role


def role_allows(resource: str, method: str, role: str) -> Tuple[bool, Optional[str]]:
    """Return whether the caller role may access resource/method."""
    normalized = normalize_role(role)
    allowed = ROUTE_ROLES.get(resource)
    if not allowed:
        return True, None
    if normalized not in allowed and normalized != "admin":
        return False, f"Role '{role}' cannot access {resource}."
    if resource in READ_ONLY_CUSTOMER_RESOURCES and normalized == "customer" and method != "GET":
        if method == "POST" and resource == "bookings":
            return True, None
        return False, f"Customers have read-only access to {resource}."
    if resource == "payments" and normalized == "customer" and method == "GET":
        return False, "Payment history is available to business admins only."
    if resource == "media" and normalized == "customer" and method == "GET":
        return False, "Media library is available to business admins only."
    return True, None


def admin_only_resources() -> List[str]:
    return [k for k, roles in ROUTE_ROLES.items() if roles <= {"admin", "owner"}]
