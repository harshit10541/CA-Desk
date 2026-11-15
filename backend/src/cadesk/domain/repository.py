"""Storage interface and an in-memory implementation.

Every method takes firm_id first and only ever sees that firm's rows. This is
the in-code twin of the Postgres row-level security planned for task 2: no
method can return another firm's data, whatever id it is given.

transaction() gives all-or-nothing writes: if the block raises, every write
inside it is undone. The Postgres version (task 2) keeps this exact contract.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Protocol

from .models import Confirmation, DocumentRequirement, Promise, PromiseState, TranscriptTurn
from .state import check_transition


class Repository(Protocol):
    def transaction(self) -> Iterator[None]: ...

    # tracker mirror
    def get_requirement(self, firm_id: str, requirement_id: str) -> DocumentRequirement | None: ...
    def list_requirements(self, firm_id: str, client_id: str) -> list[DocumentRequirement]: ...
    def tracker_as_of(self, firm_id: str) -> datetime | None: ...

    # promises and tickets
    def get_promise(self, firm_id: str, promise_id: str) -> Promise | None: ...
    def save_promise(self, promise: Promise) -> None: ...
    def open_promises_for(self, firm_id: str, requirement_id: str, call_id: str) -> list[Promise]: ...
    def get_confirmation(self, firm_id: str, confirmation_id: str) -> Confirmation | None: ...
    def save_confirmation(self, confirmation: Confirmation) -> None: ...

    # transcript (written by the voice gateway)
    def add_turn(self, turn: TranscriptTurn) -> None: ...
    def turns_for_call(self, firm_id: str, call_id: str) -> list[TranscriptTurn]: ...
    def last_seq(self, firm_id: str, call_id: str) -> int: ...


class InMemoryRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._depth = 0
        self._requirements: dict[tuple[str, str], DocumentRequirement] = {}
        self._tracker_as_of: dict[str, datetime] = {}
        self._promises: dict[tuple[str, str], Promise] = {}
        self._confirmations: dict[tuple[str, str], Confirmation] = {}
        self._turns: dict[tuple[str, str], list[TranscriptTurn]] = {}

    # -- transactions ----------------------------------------------------

    def _tables(self) -> tuple[dict, ...]:
        return (self._requirements, self._tracker_as_of, self._promises, self._confirmations, self._turns)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            snapshot = copy.deepcopy(self._tables()) if self._depth == 0 else None
            self._depth += 1
            try:
                yield
            except BaseException:
                if snapshot is not None:
                    for live, saved in zip(self._tables(), snapshot):
                        live.clear()
                        live.update(saved)
                raise
            finally:
                self._depth -= 1

    # -- tracker mirror (task 4 replaces this loader with the Sheets sync) --

    def load_tracker(self, firm_id: str, rows: list[DocumentRequirement], as_of: datetime) -> None:
        with self._lock:
            for row in rows:
                if row.firm_id != firm_id:
                    raise ValueError("row belongs to another firm")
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

    def get_confirmation(self, firm_id: str, confirmation_id: str) -> Confirmation | None:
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
