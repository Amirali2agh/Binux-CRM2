"""MCP tool surface for the CRM.

The MCP server runs tools inside an event loop, while Django's ORM is
synchronous. Each tool therefore delegates the real work to a synchronous
implementation on one dedicated thread (`thread_sensitive=True`), which also
keeps the single SQLite writer serialized.

The implementations below only validate arguments and delegate to the customer
services; they never touch the ORM themselves.
"""

from __future__ import annotations

import hmac
import logging
from typing import Any

from asgiref.sync import sync_to_async

from crm.services.customer_import import BatchRejected, build_plan, commit_rows
from crm.services.customer_lookup import search_customers as search_customer_records

from .proposals import ProposalStore

logger = logging.getLogger("crm.mcp")

store = ProposalStore()


def _search_sync(query: str, limit: int) -> dict[str, Any]:
    results = search_customer_records(query, limit=limit)
    return {"query": query, "count": len(results), "results": results}


def _propose_sync(rows: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        plan = build_plan(rows)
    except BatchRejected as error:
        return {"error": "batch_rejected", "message": str(error)}

    proposal = store.create(plan)
    logger.info(
        "mcp_proposal_created ready=%s duplicate=%s invalid=%s",
        plan.ready_count,
        plan.duplicate_count,
        plan.invalid_count,
    )

    payload = plan.payload()
    payload.update(
        {
            "proposal_id": proposal.proposal_id,
            "content_hash": proposal.content_hash,
            "expires_in_seconds": int(store.ttl_seconds),
            "next_step": (
                "Show every row to the owner. Call commit_customer_import with "
                "this proposal_id and content_hash only after they approve."
            ),
        }
    )
    return payload


def _commit_sync(proposal_id: str, content_hash: str) -> dict[str, Any]:
    proposal = store.get(proposal_id)
    if proposal is None:
        return {
            "error": "proposal_not_found",
            "message": "این پیشنهاد وجود ندارد یا منقضی شده است؛ دوباره پیشنهاد بساز.",
        }
    if not hmac.compare_digest(proposal.content_hash, str(content_hash)):
        return {
            "error": "content_changed",
            "message": "محتوای پیشنهاد با چیزی که تأیید شد یکی نیست؛ دوباره پیشنهاد بساز.",
        }
    if proposal.result is not None:
        return {**proposal.result, "already_committed": True}

    result = {**commit_rows(proposal.plan.rows), "proposal_id": proposal_id}
    store.record_result(proposal_id, result)
    logger.info(
        "mcp_import_committed proposal=%s created=%s skipped=%s",
        proposal_id,
        result["created_count"],
        result["skipped_count"],
    )
    return {**result, "already_committed": False}


async def search_customers(query: str, limit: int = 10) -> dict[str, Any]:
    """Find CRM customers before proposing new ones.

    Args:
        query: A name, business name, customer number, or phone number. Iranian
            numbers match regardless of the form they were stored in.
        limit: Maximum number of customers to return (1-25).
    """
    return await sync_to_async(_search_sync, thread_sensitive=True)(query, limit)


async def propose_customer_import(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Check a batch of customers without saving anything.

    Each row may contain name, business_name, business_type, phone, source, and
    source_url. Rows come back as ready, duplicate (with the existing
    customer_number), or invalid (with a reason). Show the rows to the owner and
    only call commit_customer_import after explicit approval.

    Args:
        rows: At most 50 rows.
    """
    return await sync_to_async(_propose_sync, thread_sensitive=True)(rows)


async def commit_customer_import(proposal_id: str, content_hash: str) -> dict[str, Any]:
    """Create the approved rows. Requires the id and hash from the proposal.

    Args:
        proposal_id: The proposal to commit.
        content_hash: The hash returned with that same proposal.
    """
    return await sync_to_async(_commit_sync, thread_sensitive=True)(
        proposal_id, content_hash
    )
