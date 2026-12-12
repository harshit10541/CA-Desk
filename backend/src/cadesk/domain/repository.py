"""Storage interface and an in-memory implementation.

Every method takes firm_id first and only ever sees that firm's rows. The SQL
implementation (cadesk.db.sql_repository) keeps the same contract and adds
Postgres row-level security underneath it.

transaction() gives all-or-nothing writes: if the block raises, every write
inside it is undone. Transactions nest like savepoints: an inner block that
raises undoes only its own writes.

Besides the named methods for the promise flow, records of any other kind
are stored with get/list/put, keyed by (firm_id, id).
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from .models import Confirmation, DocumentRequirement, Promise, PromiseState, TranscriptTurn
from .state import check_transition

R = TypeVar("R", bound=BaseModel)


class Repository(Protocol):
    def transaction(self) -> Iterator[None]: ...

    # generic records (clients, calls, escalations, drafts, outbox, ...)
    def get(self, kind: type[R], firm_id: str, record_id: str) -> R | None: ...
    def list(self, kind: type[R], firm_id: str, **equals: Any) -> list[R]: ...
    def put(self, record: BaseModel) -> None: ...

    # tracker mirror
    def get_requirement(self, firm_id: str, requirement_id: str) -> DocumentRequirement | None: ...
    def list_requirements(self, firm_id: str, client_id: str) -> list[DocumentRequirement]: ...
    def tracker_as_of(self, firm_id: str) -> datetime | None: ...
    def load_tracker(self, firm_id: str, rows: list[DocumentRequirement], as_of: datetime) -> None: ...

    # promises and tickets
    def get_promise(self, firm_id: str, promise_id: str) -> Promise | None: ...
    def save_promise(self, promise: Promise) -> None: ...
    def open_promises_for(self, firm_id: str, requirement_id: str, call_id: str) -> list[Promise]: ...
    def get_confirmation(self, firm_id: str, confirmation_id: str, for_update: bool = False) -> Confirmation | None: ...
    def save_confirmation(self, confirmation: Confirmation) -> None: ...

    # transcript (written by the voice gateway)
    def add_turn(self, turn: TranscriptTurn) -> None: ...
    def turns_for_call(self, firm_id: str, call_id: str) -> list[TranscriptTurn]: ...
    def last_seq(self, firm_id: str, call_id: str) -> int: ...


def matches(record: BaseModel, equals: dict[str, Any]) -> bool:
    return all(getattr(record, k) == v for k, v in equals.items())


class InMemoryRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._requirements: dict[tuple[str, str], DocumentRequirement] = {}
        self._tracker_as_of: dict[str, datetime] = {}
        self._promises: dict[tuple[str, str], Promise] = {}
        self._confirmations: dict[tuple[str, str], Confirmation] = {}
        self._turns: dict[tuple[str, str], list[TranscriptTurn]] = {}
        self._records: dict[type, dict[tuple[str, str], BaseModel]] = {}

    # -- transactions ----------------------------------------------------

    def _tables(self) -> tuple[dict, ...]:
        return (
            self._requirements,
            self._tracker_as_of,
            self._promises,
            self._confirmations,
            self._turns,
            self._records,
        )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            snapshot = copy.deepcopy(self._tables())
            try:
                yield
            except BaseException:
                for live, saved in zip(self._tables(), snapshot):
                    live.clear()
                    live.update(saved)
                raise

    # -- generic records ---------------------------------------------------

    def _table(self, kind: type) -> dict[tuple[str, str], Any]:
        if kind is Promise:
            return self._promises
        if kind is Confirmation:
            return self._confirmations
        if kind is DocumentRequirement:
            return self._requirements
        return self._records.setdefault(kind, {})

    def get(self, kind: type[R], firm_id: str, record_id: str) -> R | None:
        with self._lock:
            return self._table(kind).get((firm_id, record_id))

    def list(self, kind: type[R], firm_id: str, **equals: Any) -> list[R]:
        with self._lock:
            return [r for (f, _), r in self._table(kind).items() if f == firm_id and matches(r, equals)]

    def put(self, record: BaseModel) -> None:
        if isinstance(record, Promise):
            self.save_promise(record)
            return
        with self._lock:
            self._table(type(record))[(record.firm_id, record.id)] = record  # type: ignore[attr-defined]

    # -- tracker mirror ----------------------------------------------------

    def load_tracker(self, firm_id: str, rows: list[DocumentRequirement], as_of: datetime) -> None:
        """Replace the firm's tracker mirror with these rows."""
        with self._lock:
            for row in rows:
                if row.firm_id != firm_id:
                    raise ValueError("row belongs to another firm")
            for key in [k for k in self._requirements if k[0] == firm_id]:
                del self._requirements[key]
            for row in rows:
                self._requirements[(firm_id, row.id)] = row
            self._tracker_as_of[firm_id] = as_of

    def get_requirement(self, firm_id: str, requirement_id: str) -> DocumentRequirement | None:
        with self._lock:
            return self._requirements.get((firm_id, requirement_id))

    def list_requirements(self, firm_id: str, client_id: str) -> list[DocumentRequirement]:
        with self._lock:
            return [r for (f, _), r in self._requirements.items() if f == firm_id and r.client_id == client_id]

    def tracker_as_of(self, firm_id: str) -> datetime | None:
        with self._lock:
            return self._tracker_as_of.get(firm_id)

    # -- promises and tickets -------------------------------------------

    def get_promise(self, firm_id: str, promise_id: str) -> Promise | None:
        with self._lock:
            return self._promises.get((firm_id, promise_id))

    def save_promise(self, promise: Promise) -> None:
        with self._lock:
            key = (promise.firm_id, promise.id)
            old = self._promises.get(key)
            check_transition(old.state if old else None, promise.state)
            self._promises[key] = promise

    def open_promises_for(self, firm_id: str, requirement_id: str, call_id: str) -> list[Promise]:
        with self._lock:
            return [
                p
                for (f, _), p in self._promises.items()
                if f == firm_id
                and p.requirement_id == requirement_id
                and p.call_id == call_id
                and p.state is PromiseState.PROPOSED
            ]

    def get_confirmation(self, firm_id: str, confirmation_id: str, for_update: bool = False) -> Confirmation | None:
        # for_update matters for the SQL store; here the transaction lock already serialises.
        with self._lock:
            return self._confirmations.get((firm_id, confirmation_id))

    def save_confirmation(self, confirmation: Confirmation) -> None:
        with self._lock:
            self._confirmations[(confirmation.firm_id, confirmation.id)] = confirmation

    # -- transcript --------------------------------------------------------

    def add_turn(self, turn: TranscriptTurn) -> None:
        with self._lock:
            turns = self._turns.setdefault((turn.firm_id, turn.call_id), [])
            if turns and turn.seq <= turns[-1].seq:
                raise ValueError("transcript turns must be appended in order")
            turns.append(turn)

    def turns_for_call(self, firm_id: str, call_id: str) -> list[TranscriptTurn]:
        with self._lock:
            return list(self._turns.get((firm_id, call_id), []))

    def last_seq(self, firm_id: str, call_id: str) -> int:
        with self._lock:
            turns = self._turns.get((firm_id, call_id))
            return turns[-1].seq if turns else -1
