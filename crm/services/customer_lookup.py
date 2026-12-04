"""Customer search used by machine clients.

Iranian phone numbers match in every documented spelling, so a number typed as
`+98…`, `989…`, `09…`, or in Persian digits finds the customer that stores it in
any other form. Any other text is matched literally against the customer and
business names.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q

from ..models import Customer
from ..phones import normalize_phone, phone_match_key

MAX_LIMIT = 25
PHONE_TAIL = 7
CANDIDATE_MULTIPLIER = 4


def _phone_search(text: str) -> str:
    """Return the number's digit tail when the text is an Iranian number."""
    canonical = normalize_phone(text)
    if not canonical:
        return ""
    return canonical[-PHONE_TAIL:]


def search_customers(query: str, *, limit: int = 10) -> list[dict[str, Any]]:
    """Return matching customers, newest first. An empty query matches nothing."""
    text = (query or "").strip()
    if not text:
        return []

    try:
        size = int(limit)
    except (TypeError, ValueError):
        size = 10
    size = max(1, min(size, MAX_LIMIT))

    condition = (
        Q(customer_number__iexact=text)
        | Q(name__icontains=text)
        | Q(business_name__icontains=text)
    )
    for field_name in Customer.PHONE_FIELDS:
        condition |= Q(**{f"{field_name}__icontains": text})

    wanted = normalize_phone(text)
    tail = _phone_search(text)
    if tail:
        for field_name in Customer.PHONE_FIELDS:
            condition |= Q(**{f"{field_name}__icontains": tail})

    matches = list(
        Customer.objects.select_related("assignee")
        .filter(condition)
        .order_by("-updated_at", "-pk")[: size * CANDIDATE_MULTIPLIER]
    )
    if wanted:
        matches = [
            customer
            for customer in matches
            if any(
                phone_match_key(getattr(customer, field_name)) == wanted
                for field_name in Customer.PHONE_FIELDS
            )
        ]

    return [_payload(customer) for customer in matches[:size]]


def _payload(customer: Customer) -> dict[str, Any]:
    return {
        "customer_number": customer.customer_number,
        "name": customer.name,
        "business_name": customer.business_name,
        "business_type": customer.business_type,
        "category": customer.category,
        "status": customer.status,
        "phone": customer.phone,
        "phone_secondary": customer.phone_secondary,
        "phone_tertiary": customer.phone_tertiary,
        "assignee": customer.assignee.get_username() if customer.assignee_id else "",
        "archived": bool(customer.archived_at),
        "trashed": bool(customer.trashed_at),
    }
