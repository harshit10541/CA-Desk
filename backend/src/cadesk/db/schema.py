"""Tables, built from the domain models, plus the Postgres-only safety net.

Each domain record becomes one table whose columns mirror the model's fields
and whose primary key is (firm_id, id). On Postgres, install_postgres_extras
adds what the code alone cannot promise:

- row-level security on every table: a session only sees rows whose firm_id
  equals current_setting('app.firm_id'), which SqlRepository sets per query;
- a trigger that refuses illegal promise transitions (twin of domain/state.py);
- a trigger that refuses UPDATE and DELETE on audit_event.

The app must connect as a role that is not a superuser (superusers bypass
row-level security). create_schema grants that role what it needs.
"""

from __future__ import annotations

import enum
import types
import typing
from datetime import UTC, date, datetime

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.engine import Engine

from cadesk.audit.log import AuditEvent
from cadesk.domain import models as m


class UTCDateTime(sa.TypeDecorator):
    """Timezone-aware in, timezone-aware out, on SQLite as well as Postgres."""

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not stored")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


TABLE_NAMES: dict[type[BaseModel], str] = {
    m.DocumentRequirement: "document_requirement",
    m.Promise: "promise",
    m.Confirmation: "confirmation",
    m.TranscriptTurn: "transcript_turn",
    m.Client: "client",
    m.StaffUser: "staff_user",
    m.Call: "call",
    m.UploadLink: "upload_link",
    m.CallbackBooking: "callback_booking",
    m.Escalation: "escalation",
    m.Draft: "draft",
    m.OutboxEmail: "outbox_email",
    m.SweepRun: "sweep_run",
}

metadata = sa.MetaData()


def _column_type(annotation) -> tuple[sa.types.TypeEngine, bool]:
    """Return (sqlalchemy type, nullable) for a pydantic field annotation."""
    nullable = False
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        nullable = len(args) != len(typing.get_args(annotation))
        annotation = args[0]
        origin = typing.get_origin(annotation)
    if origin in (list, dict) or annotation in (list, dict) or annotation is typing.Any:
        return sa.JSON(), nullable
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return sa.String(32), nullable
    if annotation is datetime:
        return UTCDateTime(), nullable
    if annotation is date:
        return sa.Date(), nullable
    if annotation is int:
        return sa.Integer(), nullable
    if annotation is bool:
        return sa.Boolean(), nullable
    if annotation is str:
        return sa.Text(), nullable
    raise TypeError(f"no column type for {annotation!r}")


def _table_for(model: type[BaseModel], name: str, pk: tuple[str, ...]) -> sa.Table:
    cols = []
    for field_name, field in model.model_fields.items():
        col_type, nullable = _column_type(field.annotation)
        cols.append(sa.Column(field_name, col_type, primary_key=field_name in pk, nullable=nullable))
    return sa.Table(name, metadata, *cols)


TABLES: dict[type[BaseModel], sa.Table] = {
    model: _table_for(model, name, ("firm_id", "id")) for model, name in TABLE_NAMES.items()
}
sa.Index("ix_requirement_client", TABLES[m.DocumentRequirement].c.firm_id, TABLES[m.DocumentRequirement].c.client_id)
sa.Index("ix_turn_call_seq", TABLES[m.TranscriptTurn].c.firm_id, TABLES[m.TranscriptTurn].c.call_id,
         TABLES[m.TranscriptTurn].c.seq, unique=True)
sa.Index("ix_promise_req", TABLES[m.Promise].c.firm_id, TABLES[m.Promise].c.requirement_id)

tracker_state = sa.Table(
    "tracker_state",
    metadata,
    sa.Column("firm_id", sa.Text, primary_key=True),
    sa.Column("as_of", UTCDateTime(), nullable=False),
)

audit_event = _table_for(AuditEvent, "audit_event", ("firm_id", "seq"))

FIRM_TABLES = [t.name for t in metadata.sorted_tables]

_PROMISE_TRIGGER = """
CREATE OR REPLACE FUNCTION cadesk_check_promise_transition() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'PROPOSED' THEN
      RAISE EXCEPTION 'promise must start as PROPOSED, got %', NEW.state;
    END IF;
  ELSIF NEW.state IS DISTINCT FROM OLD.state AND NOT (
       (OLD.state = 'PROPOSED' AND NEW.state IN ('CONFIRMED', 'VOID'))
    OR (OLD.state = 'CONFIRMED' AND NEW.state IN ('FULFILLED', 'BROKEN'))
  ) THEN
    RAISE EXCEPTION 'promise cannot move from % to %', OLD.state, NEW.state;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS promise_transition ON promise;
CREATE TRIGGER promise_transition BEFORE INSERT OR UPDATE ON promise
  FOR EACH ROW EXECUTE FUNCTION cadesk_check_promise_transition();
"""

_AUDIT_TRIGGER = """
CREATE OR REPLACE FUNCTION cadesk_audit_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_event is append-only';
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS audit_append_only ON audit_event;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_event
  FOR EACH ROW EXECUTE FUNCTION cadesk_audit_append_only();
"""


def install_postgres_extras(conn: sa.Connection, app_role: str | None = None) -> None:
    for name in FIRM_TABLES:
        conn.exec_driver_sql(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        conn.exec_driver_sql(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
        conn.exec_driver_sql(f"DROP POLICY IF EXISTS firm_isolation ON {name}")
        conn.exec_driver_sql(
            f"CREATE POLICY firm_isolation ON {name} "
            f"USING (firm_id = current_setting('app.firm_id', true)) "
            f"WITH CHECK (firm_id = current_setting('app.firm_id', true))"
        )
    conn.execute(sa.text(_PROMISE_TRIGGER))
    conn.execute(sa.text(_AUDIT_TRIGGER))
    if app_role:
        role = sa.sql.quoted_name(app_role, quote=True)
        for name in FIRM_TABLES:
            privs = "SELECT, INSERT" if name == "audit_event" else "SELECT, INSERT, UPDATE, DELETE"
            conn.exec_driver_sql(f'GRANT {privs} ON {name} TO "{role}"')


def create_schema(engine: Engine, app_role: str | None = None) -> None:
    """Create all tables (idempotent). Run as the schema owner, not the app role."""
    with engine.begin() as conn:
        metadata.create_all(conn)
        if conn.dialect.name == "postgresql":
            install_postgres_extras(conn, app_role)
