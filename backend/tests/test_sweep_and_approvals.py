"""Weekly sweep, drafts, approvals and the outbox (task 8).
The proof that nothing is emailed without an approver's approval."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cadesk.actions.base import new_id
from cadesk.actions.outbox import dispatch
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import Draft, DraftStatus, OutboxEmail, OutboxStatus, Promise, PromiseState


def _sweep(app):
    return app.c.sweep.run_sweep(app.staff("APPROVER", "usr_rajesh"))


def test_sweep_only_drafts_and_sends_nothing(app):
    result = _sweep(app)
    assert result.drafts_created == 3  # anita, ravi, priya have documents due within 14 days or overdue
    assert app.c.mailer.sent == []
    assert app.c.repo.list(OutboxEmail, app.firm) == []
    drafts = app.c.repo.list(Draft, app.firm)
    assert {d.client_id for d in drafts} == {"cli_anita", "cli_ravi", "cli_priya"}
    ravi = next(d for d in drafts if d.client_id == "cli_ravi")
    assert "Form 16" in ravi.body and "(overdue)" in ravi.body


def test_sweep_does_not_redraft_while_a_draft_is_undecided(app):
    _sweep(app)
    assert _sweep(app).drafts_created == 0


def test_only_approvers_approve_and_approval_sends_exactly_once(app):
    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_ravi")[0]
    with pytest.raises(ActionError) as e:
        app.c.sweep.approve_draft(app.staff("STAFF"), draft.id)
    assert e.value.code is ErrorCode.FORBIDDEN and app.c.mailer.sent == []
    app.c.sweep.approve_draft(app.staff("APPROVER", "usr_rajesh"), draft.id)
    assert [m.to for m in app.c.mailer.sent] == ["ravi@example.com"]
    app.c.sweep.dispatch_outbox(app.system())
    assert len(app.c.mailer.sent) == 1
    with pytest.raises(ActionError):
        app.c.sweep.approve_draft(app.staff("APPROVER", "usr_rajesh"), draft.id)


def test_rejected_draft_is_never_sent(app):
    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_priya")[0]
    app.c.sweep.reject_draft(app.staff("PARTNER", "usr_anil"), draft.id)
    app.c.sweep.dispatch_outbox(app.system())
    assert app.c.mailer.sent == []


def test_outbox_holds_a_row_whose_draft_is_not_approved(app):
    """Even a row slipped into the outbox by a bug is held until its draft is approved."""
    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_anita")[0]
    app.c.repo.put(OutboxEmail(id=new_id("out"), firm_id=app.firm, draft_id=draft.id, to_email=draft.to_email,
                               subject="s", body="b", status=OutboxStatus.QUEUED, created_at=app.clock.now()))
    assert dispatch(app.c.repo, app.c.mailer, app.firm, app.clock.now()) == {"sent": 0, "failed": 0, "held": 1}
    assert app.c.mailer.sent == []


def test_outbox_holds_a_row_sent_to_a_different_address_than_approved(app):
    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_anita")[0]
    app.c.sweep.approve_draft(app.staff("APPROVER", "usr_rajesh"), draft.id)
    app.c.mailer.sent.clear()
    app.c.repo.put(OutboxEmail(id=new_id("out"), firm_id=app.firm, draft_id=draft.id, to_email="attacker@evil.test",
                               subject="s", body="b", status=OutboxStatus.QUEUED, created_at=app.clock.now()))
    dispatch(app.c.repo, app.c.mailer, app.firm, app.clock.now())
    assert app.c.mailer.sent == []


def test_approved_text_cannot_be_edited_afterwards(app):
    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_anita")[0]
    app.c.sweep.edit_draft(app.staff(), draft.id, "New subject", "New body")
    app.c.sweep.approve_draft(app.staff("APPROVER", "usr_rajesh"), draft.id)
    assert app.c.mailer.sent[0].subject == "New subject"
    with pytest.raises(ActionError):
        app.c.sweep.edit_draft(app.staff(), draft.id, "x", "y")


def test_failed_send_is_retried_then_marked_failed(app):
    class Down:
        def send(self, *a):
            raise ConnectionError("smtp down")

    _sweep(app)
    draft = app.c.repo.list(Draft, app.firm, client_id="cli_anita")[0]
    app.c.sweep.mailer = Down()
    app.c.sweep.approve_draft(app.staff("APPROVER", "usr_rajesh"), draft.id)
    for _ in range(3):
        app.c.sweep.dispatch_outbox(app.system())
    [row] = app.c.repo.list(OutboxEmail, app.firm)
    assert row.status is OutboxStatus.FAILED and row.attempts == 3 and "smtp down" in row.last_error


def test_sweep_marks_overdue_promises_broken_and_skips_live_promises(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "kal")  # GST data by Monday 16 Nov
    app.c.gateway.hear(p, "haan")
    app.clock.advance(timedelta(days=3))
    app.c.tracker.sync_tracker(app.system())
    result = _sweep(app)
    assert result.promises_broken == 1
    [prom] = app.c.repo.list(Promise, app.firm, client_id="cli_anita", state=PromiseState.BROKEN)
    anita = app.c.repo.list(Draft, app.firm, client_id="cli_anita")[0]
    assert "planned to send this earlier" in anita.body


def test_drafts_status_filter(app):
    _sweep(app)
    assert len(app.c.sweep.list_drafts(app.staff(), "DRAFT").drafts) == 3
    assert app.c.sweep.list_drafts(app.staff(), "APPROVED").drafts == []
    assert all(d.status is DraftStatus.DRAFT for d in app.c.sweep.list_drafts(app.staff()).drafts)
