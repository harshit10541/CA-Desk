"""What the SQL store adds: row-level security, the promise trigger, an
append-only audit table, and tamper detection on stored events."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa

from cadesk.db.schema import create_schema
from cadesk.db.sql_repository import SqlAuditLog, SqlRepository, make_engine
from cadesk.domain.models import Client, DocType, Promise, PromiseState
from cadesk.domain.principal import Principal

from .conftest import FIRM, OTHER_FIRM, PG_ADMIN_URL, req

pg_only = pytest.mark.skipif(not PG_ADMIN_URL, reason="set CADESK_TEST_PG_ADMIN_URL to run Postgres tests")
AT = datetime(2026, 11, 15, 6, 0, tzinfo=UTC)


def _promise(state=PromiseState.PROPOSED, firm=FIRM):
    return Promise(id="prm_1", firm_id=firm, client_id="cli_anita", requirement_id="req_f16_c1",
                   promised_date=date(2026, 11, 19), state=state, call_id="call_1", created_at=AT)


@pytest.fixture
def sqlite_repo(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'x.db'}")
    create_schema(engine)
    return SqlRepository(engine)


def test_datetimes_round_trip_as_utc(sqlite_repo):
    ist = datetime(2026, 11, 15, 11, 30, tzinfo=__import__("zoneinfo").ZoneInfo("Asia/Kolkata"))
    sqlite_repo.put(Client(id="cli_a", firm_id=FIRM, name="A", phone="1", email="a@x.in"))
    sqlite_repo.load_tracker(FIRM, [req("r1", "cli_a", DocType.FORM_16, date(2026, 11, 30))], as_of=ist)
    assert sqlite_repo.tracker_as_of(FIRM) == ist and sqlite_repo.tracker_as_of(FIRM).tzinfo is not None


def test_nested_transaction_rolls_back_only_itself(sqlite_repo):
    with sqlite_repo.transaction():
        sqlite_repo.put(Client(id="cli_a", firm_id=FIRM, name="A", phone="1", email="a@x.in"))
        with pytest.raises(RuntimeError):
            with sqlite_repo.transaction():
                sqlite_repo.put(Client(id="cli_b", firm_id=FIRM, name="B", phone="2", email="b@x.in"))
                raise RuntimeError
    assert [c.id for c in sqlite_repo.list(Client, FIRM)] == ["cli_a"]


def test_editing_a_stored_audit_row_is_detected(sqlite_repo):
    audit = SqlAuditLog(sqlite_repo)
    who = Principal.client(FIRM, "cli_anita", "call_1")
    for tool in ("get_pending", "propose_promise", "commit_promise"):
        audit.append(principal=who, tool=tool, args={}, outcome="ok", result={}, at=AT)
    assert audit.verify(FIRM) is None
    with sqlite_repo.engine.begin() as c:
        c.exec_driver_sql("UPDATE audit_event SET outcome='error' WHERE seq=2")
    assert audit.verify(FIRM) == 2


# --- Postgres only ----------------------------------------------------------------


@pg_only
def test_rls_hides_other_firms_rows_even_without_a_where_clause(pg_engines):
    admin, app = pg_engines
    with admin.begin() as c:
        c.exec_driver_sql("TRUNCATE client")
    repo = SqlRepository(app)
    repo.put(Client(id="cli_a", firm_id=FIRM, name="A", phone="1", email="a@x.in"))
    repo.put(Client(id="cli_b", firm_id=OTHER_FIRM, name="B", phone="2", email="b@x.in"))
    with app.begin() as c:
        c.execute(sa.text("SELECT set_config('app.firm_id', :f, true)"), {"f": FIRM})
        assert [r.id for r in c.execute(sa.text("SELECT id FROM client"))] == ["cli_a"]
    with app.begin() as c:  # no firm set at all: nothing visible
        assert c.execute(sa.text("SELECT count(*) FROM client")).scalar() == 0


@pg_only
def test_rls_refuses_writing_a_row_for_another_firm(pg_engines):
    _, app = pg_engines
    with app.begin() as c:
        c.execute(sa.text("SELECT set_config('app.firm_id', :f, true)"), {"f": FIRM})
        with pytest.raises(sa.exc.ProgrammingError, match="row-level security"):
            c.execute(sa.text("INSERT INTO client (id, firm_id, name, phone, email, language) "
                              "VALUES ('x', :o, 'X', '0', 'x@x', 'hi')"), {"o": OTHER_FIRM})


@pg_only
def test_database_trigger_refuses_illegal_promise_transition(pg_engines):
    admin, app = pg_engines
    with admin.begin() as c:
        c.exec_driver_sql("TRUNCATE promise")
    SqlRepository(app).put(_promise())
    with app.begin() as c:  # bypass the code's check: straight to FULFILLED
        c.execute(sa.text("SELECT set_config('app.firm_id', :f, true)"), {"f": FIRM})
        with pytest.raises(sa.exc.DBAPIError, match="cannot move from PROPOSED to FULFILLED"):
            c.execute(sa.text("UPDATE promise SET state='FULFILLED' WHERE id='prm_1'"))


@pg_only
def test_audit_rows_cannot_be_updated_or_deleted(pg_engines):
    admin, app = pg_engines
    with admin.begin() as c:
        c.exec_driver_sql("TRUNCATE audit_event")
    repo = SqlRepository(app)
    SqlAuditLog(repo).append(principal=Principal.client(FIRM, "cli_anita", "call_1"), tool="get_pending",
                             args={}, outcome="ok", result={}, at=AT)
    for stmt in ("UPDATE audit_event SET outcome='error'", "DELETE FROM audit_event"):
        with app.begin() as c:
            c.execute(sa.text("SELECT set_config('app.firm_id', :f, true)"), {"f": FIRM})
            with pytest.raises(sa.exc.DBAPIError):
                c.execute(sa.text(stmt))
    # Even the schema owner cannot: the trigger is not a grant.
    with admin.begin() as c, pytest.raises(sa.exc.DBAPIError, match="append-only"):
        c.exec_driver_sql("DELETE FROM audit_event")


@pg_only
def test_tracker_staleness_survives_round_trip(pg_engines):
    _, app = pg_engines
    repo = SqlRepository(app)
    repo.load_tracker(FIRM, [], as_of=AT - timedelta(days=3))
    assert repo.tracker_as_of(FIRM) == AT - timedelta(days=3)
