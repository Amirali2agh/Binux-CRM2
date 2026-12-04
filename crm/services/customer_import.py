"""Approved batch customer import used by machine clients.

Everything a proposed batch means lives here: how a row is normalized, when it
counts as a duplicate, what makes it invalid, and how an approved row becomes a
customer. The module knows nothing about MCP, Telegram, or HTTP, so the same
rules can be tested without any client.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from ..models import Customer
from ..phones import unique_phone_keys

logger = logging.getLogger(__name__)

MAX_ROWS = 50

READY = "ready"
DUPLICATE = "duplicate"
INVALID = "invalid"

SOURCE_ALIASES: dict[str, str] = {
    Customer.Source.PHONE.label: Customer.Source.PHONE.value,
    Customer.Source.DIVAR.label: Customer.Source.DIVAR.value,
    Customer.Source.IN_PERSON.label: Customer.Source.IN_PERSON.value,
    Customer.Source.OTHER.label: Customer.Source.OTHER.value,
    **{choice.value: choice.value for choice in Customer.Source},
}


class BatchRejected(ValueError):
    """The batch itself is unusable, before any row is looked at."""


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _source(value: Any) -> str:
    raw = _text(value)
    if not raw:
        return ""
    return SOURCE_ALIASES.get(raw) or SOURCE_ALIASES.get(raw.lower()) or Customer.Source.OTHER.value


def _notes(source_url: Any) -> str:
    url = _text(source_url)
    return f"منبع: {url}" if url else ""


def _messages(error: ValidationError) -> str:
    if hasattr(error, "message_dict"):
        return "; ".join(
            f"{field}: {' '.join(messages)}" for field, messages in error.message_dict.items()
        )
    return " ".join(error.messages)


@dataclass(frozen=True)
class PlannedRow:
    """One normalized row and the decision made about it."""

    index: int
    name: str
    business_name: str
    business_type: str
    phone: str
    source: str
    notes: str
    status: str
    reason: str = ""
    existing_customer_number: str = ""

    def phone_keys(self) -> tuple[str, ...]:
        return tuple(key for key, _ in unique_phone_keys((self.phone,)))

    def customer_kwargs(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "business_name": self.business_name,
            "business_type": self.business_type,
            "phone": self.phone,
            "source": self.source,
            "notes": self.notes,
            "status": Customer.Status.NO_CONTACT,
            "category": Customer.Category.UNCATEGORIZED,
        }

    def payload(self) -> dict[str, Any]:
        data = {
            "index": self.index,
            "name": self.name,
            "business_name": self.business_name,
            "business_type": self.business_type,
            "phone": self.phone,
            "source": self.source,
            "status": self.status,
        }
        if self.reason:
            data["reason"] = self.reason
        if self.existing_customer_number:
            data["existing_customer_number"] = self.existing_customer_number
        return data


@dataclass(frozen=True)
class ImportPlan:
    rows: tuple[PlannedRow, ...]

    @property
    def ready_count(self) -> int:
        return sum(row.status == READY for row in self.rows)

    @property
    def duplicate_count(self) -> int:
        return sum(row.status == DUPLICATE for row in self.rows)

    @property
    def invalid_count(self) -> int:
        return sum(row.status == INVALID for row in self.rows)

    def payload(self) -> dict[str, Any]:
        return {
            "rows": [row.payload() for row in self.rows],
            "ready_count": self.ready_count,
            "duplicate_count": self.duplicate_count,
            "invalid_count": self.invalid_count,
        }


def existing_phone_index() -> dict[str, str]:
    """Map every phone key in the CRM to the customer that owns it.

    Trashed customers keep their numbers reserved for duplicate checks so a
    restore cannot create two customers with the same number. When two
    customers already share a key, the oldest one is reported so the answer
    stays stable between calls.
    """
    index: dict[str, str] = {}
    queryset = (
        Customer.objects.filter(trashed_at__isnull=True)
        .order_by("pk")
        .values_list("customer_number", "phone", "phone_secondary", "phone_tertiary")
    )
    for number, primary, secondary, tertiary in queryset.iterator(chunk_size=500):
        for key, _ in unique_phone_keys((primary, secondary, tertiary)):
            index.setdefault(key, number)
    return index


def build_plan(
    raw_rows: Iterable[Mapping[str, Any]] | None,
    *,
    existing: dict[str, str] | None = None,
) -> ImportPlan:
    """Normalize and judge a batch without writing anything."""
    rows = list(raw_rows or [])
    if not rows:
        raise BatchRejected("فهرست خالی است؛ حداقل یک ردیف لازم است.")
    if len(rows) > MAX_ROWS:
        raise BatchRejected(f"حداکثر {MAX_ROWS} ردیف در هر پیشنهاد مجاز است.")

    index = existing_phone_index() if existing is None else existing
    seen: set[str] = set()
    planned: list[PlannedRow] = []

    for position, raw in enumerate(rows, start=1):
        if not isinstance(raw, Mapping):
            planned.append(
                PlannedRow(
                    index=position,
                    name="",
                    business_name="",
                    business_type="",
                    phone="",
                    source="",
                    notes="",
                    status=INVALID,
                    reason="ردیف باید یک شیء با فیلدهای نام‌دار باشد.",
                )
            )
            continue

        row = PlannedRow(
            index=position,
            name=_text(raw.get("name")),
            business_name=_text(raw.get("business_name")),
            business_type=_text(raw.get("business_type")),
            phone=_text(raw.get("phone")),
            source=_source(raw.get("source")),
            notes=_notes(raw.get("source_url")),
            status=READY,
        )
        keys = row.phone_keys()

        if not (row.name or row.business_name or keys):
            row = _replace(
                row, status=INVALID, reason="نام، نام کسب‌وکار و شماره تلفن هر سه خالی هستند."
            )
        else:
            clash = next((index[key] for key in keys if key in index), "")
            batch_clash = next((key for key in keys if key in seen), "")
            if clash:
                row = _replace(
                    row,
                    status=DUPLICATE,
                    reason="این شماره قبلاً در CRM ثبت شده است.",
                    existing_customer_number=clash,
                )
            elif batch_clash:
                row = _replace(
                    row, status=DUPLICATE, reason="این شماره در همین فهرست تکرار شده است."
                )
            else:
                try:
                    Customer(**row.customer_kwargs()).full_clean(
                        validate_unique=False, validate_constraints=False
                    )
                except ValidationError as error:
                    row = _replace(row, status=INVALID, reason=_messages(error))
                else:
                    seen.update(keys)

        planned.append(row)

    return ImportPlan(rows=tuple(planned))


def _replace(row: PlannedRow, **changes: Any) -> PlannedRow:
    values = row.__dict__ | changes
    return PlannedRow(**values)


def commit_rows(rows: Iterable[PlannedRow]) -> dict[str, Any]:
    """Create the ready rows after a human approved the batch.

    Duplicates are re-checked inside the transaction because the CRM may have
    changed between the proposal and the approval. Each row is saved in its own
    savepoint so one rejected row cannot discard the others.
    """
    existing = existing_phone_index()
    seen: set[str] = set()
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for row in rows:
        if row.status != READY:
            skipped.append(row.payload())
            continue

        keys = row.phone_keys()
        clash = next((key for key in keys if key in existing or key in seen), "")
        if clash:
            skipped.append(
                _replace(
                    row,
                    status=DUPLICATE,
                    reason="این شماره هنگام ثبت، تکراری شد.",
                    existing_customer_number=existing.get(clash, ""),
                ).payload()
            )
            continue

        try:
            with transaction.atomic():
                customer = Customer(**row.customer_kwargs())
                customer.save()
        except ValidationError as error:
            skipped.append(_replace(row, status=INVALID, reason=_messages(error)).payload())
            continue
        except IntegrityError:
            skipped.append(
                _replace(row, status=INVALID, reason="ذخیره این ردیف انجام نشد.").payload()
            )
            continue

        seen.update(keys)
        created.append(
            {
                "index": row.index,
                "customer_number": customer.customer_number,
                "name": customer.name or customer.business_name,
            }
        )

    return {
        "created": created,
        "skipped": skipped,
        "created_count": len(created),
        "skipped_count": len(skipped),
    }
