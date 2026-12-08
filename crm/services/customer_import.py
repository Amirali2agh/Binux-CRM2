"""Approved batch customer import used by machine clients.

This module normalizes a proposed batch, classifies each row, and writes the
approved rows. It knows nothing about MCP, Telegram, or HTTP, so the rules can be
tested without any client.

Phone uniqueness is a domain rule owned by the model (`Customer.clean()`, per
`docs/domain-glossary.md`). The batch pre-computes one index so it can report a
duplicate per row with the customer that already holds the number, and the
model's own check still runs as the final guard when an approved row is saved.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from ..models import Customer
from ..phones import unique_phone_keys

MAX_ROWS = 50

READY = "ready"
DUPLICATE = "duplicate"
INVALID = "invalid"

# Only these fields come from a proposal row. Status, category, and assignment
# are fixed by the import path, so they are not validated here.
VALIDATED_FIELDS = ("name", "business_name", "business_type", "phone", "source", "notes", "category", "email", "website")

SOURCE_ALIASES: dict[str, str] = {
    Customer.Source.PHONE.label: Customer.Source.PHONE.value,
    Customer.Source.DIVAR.label: Customer.Source.DIVAR.value,
    Customer.Source.IN_PERSON.label: Customer.Source.IN_PERSON.value,
    Customer.Source.OTHER.label: Customer.Source.OTHER.value,
    **{choice.value: choice.value for choice in Customer.Source},
}

CATEGORY_ALIASES: dict[str, str] = {
    Customer.Category.MICRO_BUSINESS.label: Customer.Category.MICRO_BUSINESS.value,
    Customer.Category.COMPANY.label: Customer.Category.COMPANY.value,
    Customer.Category.CRM.label: Customer.Category.CRM.value,
    Customer.Category.ERP.label: Customer.Category.ERP.value,
    Customer.Category.UNCATEGORIZED.label: Customer.Category.UNCATEGORIZED.value,
    **{choice.value: choice.value for choice in Customer.Category},
    "micro_business": Customer.Category.MICRO_BUSINESS.value,
    "company": Customer.Category.COMPANY.value,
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


def _category(value: Any) -> str:
    raw = _text(value)
    if not raw:
        return Customer.Category.UNCATEGORIZED.value
    return CATEGORY_ALIASES.get(raw) or CATEGORY_ALIASES.get(raw.lower()) or Customer.Category.UNCATEGORIZED.value


def _notes(source_url: Any) -> str:
    url = _text(source_url)
    return f"منبع: {url}" if url else ""


def _messages(error: ValidationError) -> str:
    if hasattr(error, "message_dict"):
        return "; ".join(
            f"{field}: {' '.join(messages)}" for field, messages in error.message_dict.items()
        )
    return " ".join(error.messages)


def _field_errors(kwargs: Mapping[str, Any]) -> str:
    """Field-level checks for one row, without the cross-record phone scan.

    The batch already looked every number up once in `existing_phone_index()`,
    so repeating `Customer.clean()` here would rescan the customer table for
    every row. `Customer.save()` still runs the full validation when the row is
    written.
    """
    customer = Customer(**kwargs)
    messages: list[str] = []
    for field_name in VALIDATED_FIELDS:
        field = Customer._meta.get_field(field_name)
        try:
            field.clean(getattr(customer, field.attname), customer)
        except ValidationError as error:
            messages.extend(error.messages)
    return "; ".join(messages)


def _first_clash(keys: Iterable[str], existing: Mapping[str, str], seen: set[str]) -> str:
    """Return the first key already used by a stored customer or this batch."""
    return next((key for key in keys if key in existing or key in seen), "")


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
    email: str = ""
    website: str = ""
    category: str = ""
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
            "category": self.category or Customer.Category.UNCATEGORIZED.value,
            "email": self.email,
            "website": self.website,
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

    The rule covers every lifecycle state, including Trash, because the number
    stays registered until the record is purged (see the phone-uniqueness rule
    in `docs/domain-glossary.md`). When two legacy customers share a key, the
    oldest one is reported so the answer stays stable between calls.
    """
    index: dict[str, str] = {}
    queryset = (
        Customer.objects.order_by("pk").values_list(
            "customer_number", *Customer.PHONE_FIELDS
        )
    )
    for number, *phones in queryset.iterator(chunk_size=500):
        for key, _ in unique_phone_keys(phones):
            index.setdefault(key, number)
    return index


def build_plan(raw_rows: Iterable[Mapping[str, Any]] | None) -> ImportPlan:
    """Normalize and judge a batch without writing anything."""
    rows = list(raw_rows or [])
    if not rows:
        raise BatchRejected("فهرست خالی است؛ حداقل یک ردیف لازم است.")
    if len(rows) > MAX_ROWS:
        raise BatchRejected(f"حداکثر {MAX_ROWS} ردیف در هر پیشنهاد مجاز است.")

    index = existing_phone_index()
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
            email=_text(raw.get("email")),
            website=_text(raw.get("website")),
            category=_category(raw.get("category")),
        )
        keys = row.phone_keys()

        if not (row.name or row.business_name or keys):
            row = replace(
                row, status=INVALID, reason="نام، نام کسب‌وکار و شماره تلفن هر سه خالی هستند."
            )
        else:
            clash = _first_clash(keys, index, seen)
            if clash and clash in index:
                row = replace(
                    row,
                    status=DUPLICATE,
                    reason="این شماره قبلاً در CRM ثبت شده است.",
                    existing_customer_number=index[clash],
                )
            elif clash:
                row = replace(
                    row, status=DUPLICATE, reason="این شماره در همین فهرست تکرار شده است."
                )
            else:
                problem = _field_errors(row.customer_kwargs())
                if problem:
                    row = replace(row, status=INVALID, reason=problem)
                else:
                    seen.update(keys)

        planned.append(row)

    return ImportPlan(rows=tuple(planned))


def commit_rows(rows: Iterable[PlannedRow]) -> dict[str, Any]:
    """Create the ready rows after a human approved the batch.

    The duplicate index is read once, before any row is written, and then each
    row is checked against it plus the batch. `Customer.save()` re-validates the
    row — including the model's own phone-uniqueness check — inside its own
    savepoint, so one rejected row cannot discard the others.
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
        clash = _first_clash(keys, existing, seen)
        if clash:
            skipped.append(
                replace(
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
            skipped.append(replace(row, status=INVALID, reason=_messages(error)).payload())
            continue
        except IntegrityError:
            skipped.append(
                replace(row, status=INVALID, reason="ذخیره این ردیف انجام نشد.").payload()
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
