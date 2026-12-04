"""Customer search used by machine clients.

Phone matching reuses the same keys as import and call ingestion, so a number
typed in any documented Iranian form finds the customer that stores it in any
other form.
"""

from __future__ import annotations

import re
from typing import Any

from django.db.models import Q

from ..models import Customer
from ..phones import phone_match_key

MAX_LIMIT = 25
_PHONE_TAIL = 7


def _phone_tail(query: str) -> str:
    digits = re.sub(r"\D", "", query)
    if len(digits) < _PHONE_TAIL:
        return ""
    return digits[-_PHONE_TAIL:]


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
        | Q(phone__icontains=text)
        | Q(phone_secondary__icontains=text)
        | Q(phone_tertiary__icontains=text)
    )
    tail = _phone_tail(text)
    if tail:
        condition |= (
            Q(phone__icontains=tail)
            | Q(phone_secondary__icontains=tail)
            | Q(phone_tertiary__icontains=tail)
        )

    matches = list(
        Customer.objects.select_related("assignee").filter(condition).order_by(
            "-updated_at", "-pk"
        )[: size * 4]
    )
    wanted = phone_match_key(text)
    if wanted:
        matches = [
            customer
            for customer in matches
            if any(
                phone_match_key(value) == wanted
                for value in (customer.phone, customer.phone_secondary, customer.phone_tertiary)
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
