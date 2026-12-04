"""Short-lived import proposals.

A proposal lives only inside the MCP server process. The agent shows its rows in
Telegram, the owner approves them, and the agent commits the same proposal by
id. The content hash makes the approval specific: a commit only succeeds for the
exact rows the owner was shown, and a stored result makes a retried commit
idempotent instead of creating the batch twice.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from crm.services.customer_import import ImportPlan, PlannedRow

TTL_SECONDS = 30 * 60


def content_hash_for(rows: tuple[PlannedRow, ...] | list[PlannedRow]) -> str:
    """Stable digest of the rows that will actually be created."""
    payload = [row.customer_kwargs() for row in rows]
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Proposal:
    proposal_id: str
    plan: ImportPlan
    content_hash: str
    created_at: float
    result: dict[str, Any] | None = field(default=None)


class ProposalStore:
    """In-memory proposal storage with a time-to-live."""

    def __init__(
        self,
        *,
        ttl_seconds: float = TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, Proposal] = {}

    def create(self, plan: ImportPlan) -> Proposal:
        proposal = Proposal(
            proposal_id=secrets.token_urlsafe(16),
            plan=plan,
            content_hash=content_hash_for(plan.rows),
            created_at=self._clock(),
        )
        with self._lock:
            self._purge_expired_locked()
            self._items[proposal.proposal_id] = proposal
        return proposal

    def get(self, proposal_id: str) -> Proposal | None:
        with self._lock:
            self._purge_expired_locked()
            return self._items.get(str(proposal_id))

    def record_result(self, proposal_id: str, result: dict[str, Any]) -> None:
        with self._lock:
            proposal = self._items.get(str(proposal_id))
            if proposal is not None:
                proposal.result = result

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _purge_expired_locked(self) -> None:
        cutoff = self._clock() - self.ttl_seconds
        expired = [key for key, item in self._items.items() if item.created_at <= cutoff]
        for key in expired:
            del self._items[key]
