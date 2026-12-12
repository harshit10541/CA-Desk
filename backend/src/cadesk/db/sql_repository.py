"""SQL implementation of the Repository contract, for SQLite (local) and Postgres.

Every method takes firm_id first and filters on it in SQL. On Postgres each
query also sets app.firm_id for the transaction, so row-level security
blocks another firm's rows even if a WHERE clause were wrong.

Transactions: the outermost transaction() opens a connection and a database
transaction; nested ones are SAVEPOINTs. On SQLite the outer transaction
starts with BEGIN IMMEDIATE so two writers serialise, like SELECT ... FOR
UPDATE does on Postgres.
"""

from __future__ import annotations

import contextvars
import enum
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.engine import Connection, Engine

from cadesk.audit.log import GENESIS, AuditEvent, build_event, search_events, verify_chain
from cadesk.domain.models import Confirmation, DocumentRequirement, Promise, PromiseState, TranscriptTurn
from cadesk.domain.principal import Principal
from cadesk.domain.state import check_transition

from .schema import TABLES, audit_event, tracker_state

R = TypeVar("R", bound=BaseModel)


def make_engine(url: str, **kwargs: Any) -> Engine:
    if url.startswith("sqlite"):
        engine = sa.create_engine(url, connect_args={"check_same_thread": False, "timeout": 30}, **kwargs)

        @sa.event.listens_for(engine, "connect")
        def _no_pysqlite_begin(dbapi_conn, _record):
            dbapi_conn.isolation_level = None  # we issue BEGIN ourselves
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
            dbapi_conn.execute("PRAGMA journal_mode=WAL")

        @sa.event.listens_for(engine, "begin")
        def _begin_immediate(conn):
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return engine
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return sa.create_engine(url, pool_pre_ping=True, **kwargs)


def _to_row(record: BaseModel) -> dict[str, Any]:
    row = {}
    for key, value in record.model_dump(mode="python").items():
        row[key] = value.value if isinstance(value, enum.Enum) else value
    return row


class SqlRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._is_pg = engine.dialect.name == "postgresql"
        self._conn: contextvars.ContextVar[Connection | None] = contextvars.ContextVar(
            f"cadesk_conn_{id(self)}", default=None
        )

    # -- connections and transactions --------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[None]:
        conn = self._conn.get()
        if conn is not None:
            with conn.begin_nested():
                yield
            return
        with self.engine.connect() as conn, conn.begin():
            token = self._conn.set(conn)
            try:
                yield
            finally:
                self._conn.reset(token)

    @contextmanager
    def _use(self, firm_id: str) -> Iterator[Connection]:
        conn = self._conn.get()
        if conn is None:
            with self.transaction():
                with self._use(firm_id) as inner:
                    yield inner
            return
        if self._is_pg:
            conn.execute(sa.text("SELECT set_config('app.firm_id', :f, true)"), {"f": firm_id})
        yield conn

    # -- generic records -----------------------------------------------------

    def get(self, kind: type[R], firm_id: str, record_id: str, for_update: bool = False) -> R | None:
        t = TABLES[kind]
        q = sa.select(t).where(t.c.firm_id == firm_id, t.c.id == record_id)
        if for_update and self._is_pg:
            q = q.with_for_update()
        with self._use(firm_id) as c:
            row = c.execute(q).mappings().first()
        return kind.model_validate(dict(row)) if row else None

    def list(self, kind: type[R], firm_id: str, **equals: Any) -> list[R]:
        t = TABLES[kind]
        q = sa.select(t).where(t.c.firm_id == firm_id)
        for key, value in equals.items():
            q = q.where(t.c[key] == (value.value if isinstance(value, enum.Enum) else value))
        with self._use(firm_id) as c:
            rows = c.execute(q).mappings().all()
        return [kind.model_validate(dict(r)) for r in rows]

    def put(self, record: BaseModel) -> None:
        if isinstance(record, Promise):
            self.save_promise(record)
            return
        self._upsert(record)

    def _upsert(self, record: BaseModel) -> None:
        t = TABLES[type(record)]
        row = _to_row(record)
        firm_id, record_id = row["firm_id"], row["id"]
        with self._use(firm_id) as c:
            existing = c.execute(
                sa.select(t.c.id).where(t.c.firm_id == firm_id, t.c.id == record_id)
            ).first()
            if existing:
                c.execute(t.update().where(t.c.firm_id == firm_id, t.c.id == record_id).values(**row))
            else:
                c.execute(t.insert().values(**row))

    # -- tracker mirror --------------------------------------------------------

    def load_tracker(self, firm_id: str, rows: list[DocumentRequirement], as_of: datetime) -> None:
        for row in rows:
            if row.firm_id != firm_id:
                raise ValueError("row belongs to another firm")
        t = TABLES[DocumentRequirement]
        with self.transaction(), self._use(firm_id) as c:
            c.execute(t.delete().where(t.c.firm_id == firm_id))
            if rows:
                c.execute(t.insert(), [_to_row(r) for r in rows])
            c.execute(tracker_state.delete().where(tracker_state.c.firm_id == firm_id))
            c.execute(tracker_state.insert().values(firm_id=firm_id, as_of=as_of))

    def get_requirement(self, firm_id: str, requirement_id: str) -> DocumentRequirement | None:
        return self.get(DocumentRequirement, firm_id, requirement_id)

    def list_requirements(self, firm_id: str, client_id: str) -> list[DocumentRequirement]:
        return self.list(DocumentRequirement, firm_id, client_id=client_id)

    def tracker_as_of(self, firm_id: str) -> datetime | None:
        with self._use(firm_id) as c:
            return c.execute(
                sa.select(tracker_state.c.as_of).where(tracker_state.c.firm_id == firm_id)
            ).scalar_one_or_none()

    # -- promises and tickets --------------------------------------------------

    def get_promise(self, firm_id: str, promise_id: str) -> Promise | None:
        return self.get(Promise, firm_id, promise_id)

    def save_promise(self, promise: Promise) -> None:
        with self.transaction():
            old = self.get(Promise, promise.firm_id, promise.id, for_update=True)
            check_transition(old.state if old else None, promise.state)
            self._upsert(promise)

    def open_promises_for(self, firm_id: str, requirement_id: str, call_id: str) -> list[Promise]:
        return self.list(Promise, firm_id, requirement_id=requirement_id, call_id=call_id,
                         state=PromiseState.PROPOSED)

    def get_confirmation(self, firm_id: str, confirmation_id: str, for_update: bool = False) -> Confirmation | None:
        return self.get(Confirmation, firm_id, confirmation_id, for_update=for_update)

    def save_confirmation(self, confirmation: Confirmation) -> None:
        self._upsert(confirmation)

    # -- transcript --------------------------------------------------------------

    def add_turn(self, turn: TranscriptTurn) -> None:
        with self.transaction():
            if turn.seq <= self.last_seq(turn.firm_id, turn.call_id):
                raise ValueError("transcript turns must be appended in order")
            self._upsert(turn)

    def turns_for_call(self, firm_id: str, call_id: str) -> list[TranscriptTurn]:
        return sorted(self.list(TranscriptTurn, firm_id, call_id=call_id), key=lambda t: t.seq)

    def last_seq(self, firm_id: str, call_id: str) -> int:
        t = TABLES[TranscriptTurn]
        with self._use(firm_id) as c:
            value = c.execute(
                sa.select(sa.func.max(t.c.seq)).where(t.c.firm_id == firm_id, t.c.call_id == call_id)
            ).scalar_one_or_none()
        return -1 if value is None else int(value)


class SqlAuditLog:
    """The audit chain in the audit_event table, written in the caller's transaction."""

    def __init__(self, repo: SqlRepository) -> None:
        self.repo = repo

    def append(self, *, principal: Principal, tool: str, args: dict[str, Any], outcome: str,
               result: dict[str, Any], at: datetime) -> AuditEvent:
        firm_id = principal.firm_id
        with self.repo.transaction(), self.repo._use(firm_id) as c:
            if self.repo._is_pg:
                # Serialise appends per firm so two actions never take the same seq.
                c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:f))"), {"f": "audit:" + firm_id})
            tail = c.execute(
                sa.select(audit_event.c.seq, audit_event.c.hash)
                .where(audit_event.c.firm_id == firm_id)
                .order_by(audit_event.c.seq.desc())
                .limit(1)
            ).first()
            event = build_event(
                seq=(tail.seq + 1) if tail else 1,
                prev_hash=tail.hash if tail else GENESIS,
                principal=principal, tool=tool, args=args, outcome=outcome, result=result, at=at,
            )
            c.execute(audit_event.insert().values(**event.model_dump(mode="python")))
        return event

    def events(self, firm_id: str) -> list[AuditEvent]:
        with self.repo._use(firm_id) as c:
            rows = c.execute(
                sa.select(audit_event).where(audit_event.c.firm_id == firm_id).order_by(audit_event.c.seq)
            ).mappings().all()
        return [AuditEvent.model_validate(dict(r)) for r in rows]

    def verify(self, firm_id: str) -> int | None:
        return verify_chain(self.events(firm_id))

    def search(self, firm_id: str, **filters: Any) -> list[AuditEvent]:
        return search_events(self.events(firm_id), **filters)
