"""Verified customer reviews for tenant websites.

Rules: a signed-in customer may review only their own past, non-cancelled booking, once per booking.
Reviews start as `pending`; the owner publishes or hides them and may reply, but cannot edit the text.
Public reads return published reviews only, with no customer email.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from tenant_runtime.repository import get_entity, list_entities, put_entity

logger = logging.getLogger(__name__)

REVIEW = "REVIEW"
STATUSES = ("pending", "published", "hidden")
_MAX_LIST = 200  # shortcut: newest 200 reviews only (no pagination); paginate when a tenant passes that


def _clean(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>]", "", str(value or ""))).strip()[:limit]


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _public(item: Dict[str, Any], *, owner_view: bool) -> Dict[str, Any]:
    out = {
        "id": item.get("entity_id"),
        "rating": int(item.get("rating") or 0),
        "text": item.get("text", ""),
        "authorName": item.get("authorName", ""),
        "serviceName": item.get("serviceName", ""),
        "reply": item.get("reply", ""),
        "createdAt": item.get("created_at"),
        "status": item.get("status", "pending"),
    }
    if not owner_view:
        out.pop("status")
    return out


def list_reviews(tenant_id: str, *, owner_view: bool = False) -> Dict[str, Any]:
    items = list_entities(tenant_id, REVIEW, limit=_MAX_LIST)
    published = [i for i in items if i.get("status") == "published"]
    shown = items if owner_view else published
    ratings = [int(i.get("rating") or 0) for i in published]
    return {
        "reviews": [_public(i, owner_view=owner_view) for i in shown],
        "summary": {
            "count": len(ratings),
            "average": round(sum(ratings) / len(ratings), 1) if ratings else None,
        },
    }


def _verified_booking(tenant_id: str, booking_id: str, actor_email: str) -> Dict[str, Any]:
    booking = get_entity(tenant_id, f"BOOKING#{booking_id}") if booking_id else None
    if not booking or (booking.get("customerEmail") or "").lower() != actor_email:
        raise PermissionError("You can only review your own bookings.")
    if booking.get("status") == "cancelled":
        raise ValueError("Cancelled bookings cannot be reviewed.")
    try:
        start = _parse_time(booking.get("start") or "")
    except (TypeError, ValueError) as exc:
        raise ValueError("This booking has no valid date.") from exc
    if start > datetime.now(timezone.utc):
        raise ValueError("You can review a booking after it has taken place.")
    return booking


def create_review(tenant_id: str, body: Dict[str, Any], actor_email: str) -> Dict[str, Any]:
    actor = (actor_email or "").strip().lower()
    if "@" not in actor:
        raise PermissionError("Please sign in with your customer account to leave a review.")
    try:
        rating = int(body.get("rating"))
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ValueError("Rating must be a whole number from 1 to 5.")
    text = _clean(body.get("text"), 600)
    if len(text) < 10:
        raise ValueError("Please write at least 10 characters.")
    booking_id = str(body.get("bookingId") or "")
    booking = _verified_booking(tenant_id, booking_id, actor)
    review_id = f"rev_{booking_id}"
    if get_entity(tenant_id, f"{REVIEW}#{review_id}"):
        raise ValueError("You have already reviewed this booking.")
    item = put_entity(
        tenant_id,
        REVIEW,
        {
            "rating": rating,
            "text": text,
            "authorName": _clean(body.get("authorName"), 40) or "Verified customer",
            "customerEmail": actor,
            "bookingId": booking_id,
            "serviceName": booking.get("serviceName", ""),
            "status": "pending",
            "reply": "",
        },
        entity_id=review_id,
    )
    logger.info("Review submitted tenant=%s review=%s", tenant_id, review_id)
    return _public(item, owner_view=True)


def moderate_review(tenant_id: str, review_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Owner action: publish/hide and reply. The customer's rating and text are never changed."""
    item = get_entity(tenant_id, f"{REVIEW}#{review_id}")
    if not item:
        raise KeyError("Review not found.")
    status = body.get("status", item.get("status"))
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}.")
    data = {k: v for k, v in item.items() if k not in ("tenant_id", "entity_sk", "entity_type", "entity_id", "updated_at")}
    data["status"] = status
    if "reply" in body:
        data["reply"] = _clean(body.get("reply"), 400)
    return _public(put_entity(tenant_id, REVIEW, data, entity_id=review_id), owner_view=True)


def booking_ids_reviewed(tenant_id: str, actor_email: str) -> List[str]:
    actor = (actor_email or "").lower()
    return [i.get("bookingId", "") for i in list_entities(tenant_id, REVIEW, limit=_MAX_LIST)
            if (i.get("customerEmail") or "").lower() == actor]
