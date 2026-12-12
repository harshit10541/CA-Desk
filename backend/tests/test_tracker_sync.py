"""Tracker sync (task 4): strict columns, malformed sheets, all-or-nothing,
and the staleness limit."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cadesk.adapters.sheets import CLIENT_COLUMNS, TRACKER_COLUMNS, SheetUnavailable
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import Promise, PromiseState, RequirementStatus


def _sync_fails(app, code):
    with pytest.raises(ActionError) as e:
        app.c.tracker.sync_tracker(app.staff())
    assert e.value.code is code
    return e.value.message


def test_sync_loads_clients_and_requirements(app):
    result = app.c.tracker.sync_tracker(app.staff())
    assert result.clients == 5 and result.requirements == 10
    assert app.c.repo.get_requirement(app.firm, "req_ravi_f16").status is RequirementStatus.PENDING


def test_renamed_column_fails_the_whole_sync(app):
    app.source.data.tracker[0] = ["requirement_id", "client", "doc_type", "period", "due_date", "status"]
    assert "columns must be exactly" in _sync_fails(app, ErrorCode.INVALID_ARGUMENT)


def test_extra_column_with_values_fails(app):
    app.source.data.tracker[1] = app.source.data.tracker[1] + ["surprise"]
    assert "beyond" in _sync_fails(app, ErrorCode.INVALID_ARGUMENT)


@pytest.mark.parametrize("col,value,needle", [
    (2, "FORM_99", "FORM_99"),
    (4, "31-02-2026", "bad date"),
    (4, "next week", "bad date"),
    (5, "DONE", "DONE"),
    (1, "cli_ghost", "unknown client_id"),
])
def test_malformed_rows_are_reported_and_nothing_changes(app, col, value, needle):
    before = app.c.repo.list_requirements(app.firm, "cli_anita")
    as_of = app.c.repo.tracker_as_of(app.firm)
    app.source.data.tracker[1][col] = value
    msg = _sync_fails(app, ErrorCode.INVALID_ARGUMENT)
    assert needle in msg and "Tracker row 2" in msg
    assert app.c.repo.list_requirements(app.firm, "cli_anita") == before
    assert app.c.repo.tracker_as_of(app.firm) == as_of


def test_duplicate_ids_and_bad_client_rows_fail(app):
    app.source.data.tracker.append(list(app.source.data.tracker[1]))
    assert "duplicate requirement_id" in _sync_fails(app, ErrorCode.INVALID_ARGUMENT)


def test_bad_client_email_fails(app):
    app.source.data.clients[1][3] = "not-an-email"
    assert "bad email" in _sync_fails(app, ErrorCode.INVALID_ARGUMENT)


def test_sheet_unreachable_is_upstream_unavailable(app):
    app.source.fail = SheetUnavailable("Google Sheets unavailable: timeout")
    _sync_fails(app, ErrorCode.UPSTREAM_UNAVAILABLE)


def test_stale_mirror_makes_get_pending_refuse(app):
    p, _ = app.open_call()
    app.clock.advance(timedelta(hours=27))
    with pytest.raises(ActionError) as e:
        app.c.promises.get_pending(p)
    assert e.value.code is ErrorCode.UPSTREAM_UNAVAILABLE and "out of date" in e.value.message
    app.c.tracker.sync_tracker(app.system())
    assert app.c.promises.get_pending(p).items


def test_received_in_sheet_fulfils_a_confirmed_promise(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "Thursday")
    app.c.gateway.hear(p, "yes")
    for row in app.source.data.tracker:
        if row[0] == "req_anita_gst":
            row[5] = "RECEIVED"
    result = app.c.tracker.sync_tracker(app.staff())
    assert result.promises_fulfilled == 1
    [prom] = app.c.repo.list(Promise, app.firm, client_id="cli_anita")
    assert prom.state is PromiseState.FULFILLED


def test_staff_and_system_may_sync_but_clients_may_not(app):
    p, _ = app.open_call()
    with pytest.raises(ActionError) as e:
        app.c.tracker.sync_tracker(p)
    assert e.value.code is ErrorCode.FORBIDDEN


def test_header_constants_are_what_the_sheet_template_documents():
    assert CLIENT_COLUMNS == ["client_id", "name", "phone", "email", "language"]
    assert TRACKER_COLUMNS == ["requirement_id", "client_id", "doc_type", "period", "due_date", "status"]
