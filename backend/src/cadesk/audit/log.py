"""Append-only audit log with a per-firm hash chain.

Each event stores the hash of the firm's previous event, and its own hash
covers every field including that link. Editing or deleting any past event
breaks every hash after it, which verify() detects. This makes tampering
evident, not impossible: task 2 adds database grants that forbid UPDATE and
DELETE, and a daily export to locked storage.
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


def _hash_of(event: AuditEvent) -> str:
    return _digest(event.model_dump(mode="json", exclude={"hash"}))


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
            fields: dict[str, Any] = {
                "seq": len(chain) + 1,
                "firm_id": principal.firm_id,
                "at": at,
                "principal_kind": principal.kind.value,
                "principal_id": principal.subject_id,
                "call_id": principal.call_id,
                "tool": tool,
                "args": args,
                "outcome": outcome,
                "result": result,
                "prev_hash": chain[-1].hash if chain else GENESIS,
            }
            draft = AuditEvent(**fields, hash="")
            event = draft.model_copy(update={"hash": _hash_of(draft)})
            chain.append(event)
            return event

    def events(self, firm_id: str) -> list[AuditEvent]:
        with self._lock:
            return list(self._events.get(firm_id, []))

    def verify(self, firm_id: str) -> int | None:
        """Return None if the firm's chain is intact, else the first bad seq."""
        prev = GENESIS
        for expected_seq, event in enumerate(self.events(firm_id), start=1):
            if event.seq != expected_seq or event.prev_hash != prev or event.hash != _hash_of(event):
                return expected_seq
            prev = event.hash
        return None
