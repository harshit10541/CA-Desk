"""Append-only audit log with a per-firm hash chain.

Each event stores the hash of the firm's previous event, and its own hash
covers every field including that link. Editing or deleting any past event
breaks every hash after it, which verify() detects. In Postgres a trigger
also refuses UPDATE and DELETE on the table (cadesk.db.schema).

AuditLog keeps events in memory. SqlAuditLog (cadesk.db.sql_repository)
stores them in the same database transaction as the action they describe.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from cadesk.domain.principal import Principal

GENESIS = "0" * 64


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seq: int
    firm_id: str
    at: datetime
    principal_kind: str
    principal_id: str
    call_id: str | None
    tool: str
    args: dict[str, Any]
    outcome: str  # "ok" or "error"
    result: dict[str, Any]
    prev_hash: str
    hash: str


def _digest(fields: dict[str, Any]) -> str:
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def hash_of(event: AuditEvent) -> str:
    return _digest(event.model_dump(mode="json", exclude={"hash"}))


def build_event(
    *, seq: int, prev_hash: str, principal: Principal, tool: str, args: dict[str, Any], outcome: str,
    result: dict[str, Any], at: datetime,
) -> AuditEvent:
    draft = AuditEvent(
        seq=seq,
        firm_id=principal.firm_id,
        at=at,
        principal_kind=principal.kind.value,
        principal_id=principal.subject_id,
        call_id=principal.call_id,
        tool=tool,
        args=args,
        outcome=outcome,
        result=result,
        prev_hash=prev_hash,
        hash="",
    )
    return draft.model_copy(update={"hash": hash_of(draft)})


def verify_chain(events: list[AuditEvent]) -> int | None:
    prev = GENESIS
    for expected_seq, event in enumerate(events, start=1):
        if event.seq != expected_seq or event.prev_hash != prev or event.hash != hash_of(event):
            return expected_seq
        prev = event.hash
    return None


def search_events(
    events: list[AuditEvent],
    *,
    tool: str | None = None,
    principal_id: str | None = None,
    call_id: str | None = None,
    outcome: str | None = None,
    text: str | None = None,
    limit: int = 200,
) -> list[AuditEvent]:
    """Newest first."""
    out: list[AuditEvent] = []
    needle = text.lower() if text else None
    for e in reversed(events):
        if tool and e.tool != tool:
            continue
        if principal_id and e.principal_id != principal_id:
            continue
        if call_id and e.call_id != call_id:
            continue
        if outcome and e.outcome != outcome:
            continue
        if needle and needle not in json.dumps(e.model_dump(mode="json"), ensure_ascii=False).lower():
            continue
        out.append(e)
        if len(out) >= limit:
            break
    return out


class AuditLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, list[AuditEvent]] = {}

    def append(
        self,
        *,
        principal: Principal,
        tool: str,
        args: dict[str, Any],
        outcome: str,
        result: dict[str, Any],
        at: datetime,
    ) -> AuditEvent:
        with self._lock:
            chain = self._events.setdefault(principal.firm_id, [])
            event = build_event(
                seq=len(chain) + 1,
                prev_hash=chain[-1].hash if chain else GENESIS,
                principal=principal,
                tool=tool,
                args=args,
                outcome=outcome,
                result=result,
                at=at,
            )
            chain.append(event)
            return event

    def events(self, firm_id: str) -> list[AuditEvent]:
        with self._lock:
            return list(self._events.get(firm_id, []))

    def verify(self, firm_id: str) -> int | None:
        """Return None if the firm's chain is intact, else the first bad seq."""
        return verify_chain(self.events(firm_id))

    def search(self, firm_id: str, **filters: Any) -> list[AuditEvent]:
        return search_events(self.events(firm_id), **filters)
