"""A small synthetic firm and a helper that plays the voice gateway's part."""

from __future__ import annotations

import itertools
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import pytest

from cadesk.actions.promises import PromiseActions
from cadesk.audit.log import AuditLog
from cadesk.domain.clock import FixedClock
from cadesk.domain.models import (
    DocType,
    DocumentRequirement,
    RequirementStatus,
    Speaker,
    TranscriptTurn,
    TurnLabel,
)
from cadesk.domain.principal import Principal
from cadesk.domain.repository import InMemoryRepository

# Backends every `world` test runs against. Postgres joins when
# CADESK_TEST_PG_ADMIN_URL points at a server we may create a database on,
# e.g. postgresql://postgres@127.0.0.1:5433/postgres
PG_ADMIN_URL = os.environ.get("CADESK_TEST_PG_ADMIN_URL")
BACKENDS = ["memory", "sqlite"] + (["postgres"] if PG_ADMIN_URL else [])

FIRM = "firm_sharma"
OTHER_FIRM = "firm_gupta"
# Sunday 15 Nov 2026, 11:30 in India.
NOW = datetime(2026, 11, 15, 6, 0, tzinfo=UTC)
THURSDAY = date(2026, 11, 19)


def req(rid: str, client: str, doc: DocType, due: date, status=RequirementStatus.PENDING, firm=FIRM):
    return DocumentRequirement(
        id=rid, firm_id=firm, client_id=client, doc_type=doc, period="FY 2025-26", due_date=due, status=status
    )


@dataclass
class World:
    repo: Any
    audit: Any
    clock: FixedClock
    actions: PromiseActions
    backend: str = "memory"
    _seq: itertools.count = field(default_factory=lambda: itertools.count(0))
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def say(self, call_id: str, speaker: Speaker, text: str, label: TurnLabel | None = None, firm: str = FIRM):
        """Record a transcript turn exactly as the gateway would."""
        turn = TranscriptTurn(
            id=f"turn_{next(self._ids)}",
            firm_id=firm,
            call_id=call_id,
            seq=next(self._seq),
            speaker=speaker,
            text=text,
            label=label,
            at=self.clock.now(),
        )
        self.repo.add_turn(turn)
        return turn

    def agent(self, call_id: str, text: str):
        return self.say(call_id, Speaker.AGENT, text)

    def client(self, call_id: str, text: str, label: TurnLabel):
        return self.say(call_id, Speaker.CLIENT, text, label)


@pytest.fixture(scope="session")
def pg_engines():
    """(admin engine, app engine) on a fresh database whose app role is not a superuser."""
    import sqlalchemy as sa

    from cadesk.db.schema import create_schema
    from cadesk.db.sql_repository import make_engine

    root = make_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")
    with root.connect() as c:
        c.exec_driver_sql("DROP DATABASE IF EXISTS cadesk_test WITH (FORCE)")
        c.exec_driver_sql("CREATE DATABASE cadesk_test")
        if not c.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname='cadesk_test_app'")).first():
            c.exec_driver_sql("CREATE ROLE cadesk_test_app LOGIN PASSWORD 'test' NOSUPERUSER NOBYPASSRLS")
    root.dispose()
    base = sa.make_url(make_engine(PG_ADMIN_URL).url)
    admin = sa.create_engine(base.set(database="cadesk_test"))
    create_schema(admin, app_role="cadesk_test_app")
    app = sa.create_engine(base.set(database="cadesk_test", username="cadesk_test_app", password="test"))
    yield admin, app
    admin.dispose()
    app.dispose()


def make_repo(backend: str, request, tmp_path):
    """Return (repo, audit) for a backend, empty."""
    if backend == "memory":
        return InMemoryRepository(), AuditLog()
    from cadesk.db.schema import FIRM_TABLES, create_schema
    from cadesk.db.sql_repository import SqlAuditLog, SqlRepository, make_engine

    if backend == "sqlite":
        engine = make_engine(f"sqlite:///{tmp_path / 'cadesk.db'}")
        create_schema(engine)
    else:
        admin, engine = request.getfixturevalue("pg_engines")
        with admin.begin() as c:
            c.exec_driver_sql("TRUNCATE " + ", ".join(FIRM_TABLES))
    repo = SqlRepository(engine)
    return repo, SqlAuditLog(repo)


@pytest.fixture(params=BACKENDS)
def world(request, tmp_path) -> World:
    repo, audit = make_repo(request.param, request, tmp_path)
    repo.load_tracker(
        FIRM,
        [
            req("req_f16_c1", "cli_anita", DocType.FORM_16, date(2026, 11, 30)),
            req("req_gst_c1", "cli_anita", DocType.GST_DATA, date(2026, 11, 20)),
            req("req_bank_c1", "cli_anita", DocType.BANK_STATEMENT, date(2026, 11, 10), RequirementStatus.RECEIVED),
            req("req_f16_c2", "cli_ravi", DocType.FORM_16, date(2026, 11, 25)),
        ],
        as_of=datetime(2026, 11, 15, 5, 55, tzinfo=UTC),
    )
    repo.load_tracker(
        OTHER_FIRM,
        [req("req_x", "cli_anita", DocType.FORM_16, date(2026, 11, 30), firm=OTHER_FIRM)],
        as_of=datetime(2026, 11, 15, 5, 55, tzinfo=UTC),
    )
    clock = FixedClock(NOW)
    return World(repo=repo, audit=audit, clock=clock, actions=PromiseActions(repo, audit, clock),
                 backend=request.param)


@pytest.fixture
def anita() -> Principal:
    return Principal.client(FIRM, "cli_anita", "call_1")


# --- the whole app, wired with fakes (tasks 3-10) --------------------------------


@dataclass
class App:
    c: Any  # cadesk.container.Container
    clock: FixedClock
    source: Any
    backend: str

    @property
    def firm(self) -> str:
        return self.c.settings.firm_id

    def staff(self, role: str = "STAFF", user: str = "usr_meera") -> Principal:
        from cadesk.domain.principal import PrincipalKind

        return Principal(kind=PrincipalKind(role), firm_id=self.firm, subject_id=user)

    def system(self) -> Principal:
        from cadesk.domain.principal import PrincipalKind

        return Principal(kind=PrincipalKind.SYSTEM, firm_id=self.firm, subject_id="test")

    def open_call(self, client_id: str = "cli_anita"):
        """Staff send a link; the client opens it. Returns (client principal, opening TurnOutput)."""
        link = self.c.calls.create_call_link(self.staff(), client_id)
        token = link.url.rsplit("/c/", 1)[1]
        opened = self.c.calls.open_call(token)
        principal = self.c.signer.client_principal(opened.session_token)
        return principal, self.c.gateway.start(principal)


@pytest.fixture(params=BACKENDS)
def app(request, tmp_path) -> App:
    from cadesk.adapters.calendar import LocalCalendar
    from cadesk.adapters.mail import ConsoleMailer
    from cadesk.adapters.sheets import CLIENT_COLUMNS, TRACKER_COLUMNS, FakeTrackerSource
    from cadesk.adapters.storage import LocalStorage
    from cadesk.config import Settings
    from cadesk.container import build_container
    from cadesk.seed import DEMO_CLIENTS, demo_tracker_rows, seed_demo

    repo, audit = make_repo(request.param, request, tmp_path)
    clock = FixedClock(NOW)
    today = NOW.date()
    source = FakeTrackerSource([CLIENT_COLUMNS, *map(list, DEMO_CLIENTS)], [TRACKER_COLUMNS, *demo_tracker_rows(today)])
    settings = Settings(firm_id=FIRM, upload_dir=str(tmp_path / "uploads"), tracker_csv_dir=str(tmp_path / "csv"),
                        public_base_url="http://test")
    c = build_container(settings, repo=repo, audit=audit, clock=clock, mailer=ConsoleMailer(),
                        calendar=LocalCalendar(), storage=LocalStorage("http://test", str(tmp_path / "uploads")),
                        tracker_source=source)
    seed_demo(c)
    return App(c=c, clock=clock, source=source, backend=request.param)
