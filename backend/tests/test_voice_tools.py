"""send_upload_link, list_callback_slots, book_callback, escalate, uploads (task 5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadesk.adapters.calendar import Busy
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import CallbackBooking, Escalation, OutboxEmail, OutboxStatus, RequirementStatus, UploadLink

IST = ZoneInfo("Asia/Kolkata")


def test_upload_link_is_emailed_to_the_address_on_file(app):
    p, _ = app.open_call()
    r = app.c.voice.send_upload_link(p, "req_anita_f16")
    assert r.sent_to == "a***@example.com" and r.doc_label == "Form 16"
    [mail] = app.c.mailer.sent
    assert mail.to == "anita@example.com" and "http://test/u/" in mail.body
    [row] = app.c.repo.list(OutboxEmail, app.firm)
    assert row.status is OutboxStatus.SENT and row.draft_id is None


def test_upload_link_for_someone_elses_document_is_not_found(app):
    p, _ = app.open_call()
    with pytest.raises(ActionError) as e:
        app.c.voice.send_upload_link(p, "req_ravi_f16")
    assert e.value.code is ErrorCode.NOT_FOUND and not app.c.mailer.sent


def test_upload_marks_received_and_link_is_single_use(app):
    p, _ = app.open_call()
    app.c.voice.send_upload_link(p, "req_anita_f16")
    token = app.c.mailer.sent[0].body.split("/u/")[1].split()[0]
    r = app.c.voice.receive_upload(token, "form16.pdf", b"%PDF-1.4 demo")
    assert r.requirement_id == "req_anita_f16"
    assert app.c.repo.get_requirement(app.firm, "req_anita_f16").status is RequirementStatus.RECEIVED
    with pytest.raises(ActionError, match="already been used"):
        app.c.voice.receive_upload(token, "again.pdf", b"x")


def test_upload_link_expires(app):
    p, _ = app.open_call()
    app.c.voice.send_upload_link(p, "req_anita_f16")
    token = app.c.mailer.sent[0].body.split("/u/")[1].split()[0]
    app.clock.advance(timedelta(days=8))
    with pytest.raises(ActionError) as e:
        app.c.voice.receive_upload(token, "late.pdf", b"x")
    assert e.value.code is ErrorCode.FORBIDDEN


def test_tampered_upload_token_is_refused(app):
    with pytest.raises(ActionError) as e:
        app.c.voice.receive_upload("not.a.token", "x.pdf", b"x")
    assert e.value.code is ErrorCode.FORBIDDEN


def test_slots_are_weekday_office_hours_and_skip_busy_and_lunch(app):
    p, _ = app.open_call()  # Sunday 15 Nov 2026, 11:30 IST
    app.c.calendar.blocked.append(Busy(datetime(2026, 11, 16, 10, 0, tzinfo=IST), datetime(2026, 11, 16, 11, 0, tzinfo=IST)))
    slots = app.c.voice.list_callback_slots(p).slots
    assert len(slots) == 6
    for s in slots:
        local = s.start.astimezone(IST)
        assert local.weekday() < 5 and 10 <= local.hour < 17 and local.hour != 13
    assert slots[0].start.astimezone(IST) == datetime(2026, 11, 16, 11, 0, tzinfo=IST)


def test_booking_takes_the_slot_and_only_offered_slots_book(app):
    p, _ = app.open_call()
    first = app.c.voice.list_callback_slots(p).slots[0]
    booked = app.c.voice.book_callback(p, first.start)
    [b] = app.c.repo.list(CallbackBooking, app.firm)
    assert b.id == booked.booking_id and b.calendar_event_id in app.c.calendar.events
    assert first.start not in [s.start for s in app.c.voice.list_callback_slots(p).slots]
    with pytest.raises(ActionError) as e:
        app.c.voice.book_callback(p, first.start)  # taken now
    assert e.value.code is ErrorCode.INVALID_ARGUMENT
    with pytest.raises(ActionError):
        app.c.voice.book_callback(p, datetime(2026, 11, 22, 3, 0, tzinfo=UTC))  # a Sunday


def test_escalation_is_recorded_for_staff(app):
    p, _ = app.open_call()
    r = app.c.voice.escalate(p, "TAX_ADVICE", "Asked which regime saves more tax")
    [e] = app.c.repo.list(Escalation, app.firm)
    assert e.id == r.escalation_id and e.reason.value == "TAX_ADVICE" and e.call_id == p.call_id
    r = app.c.voice.escalate(p, "made-up", "")
    assert app.c.repo.get(Escalation, app.firm, r.escalation_id).reason.value == "OTHER"


@pytest.mark.parametrize("tool,args", [
    ("send_upload_link", ("req_anita_f16",)), ("list_callback_slots", ()), ("escalate", ("OTHER", "x")),
])
def test_voice_tools_are_client_only(app, tool, args):
    with pytest.raises(ActionError) as e:
        getattr(app.c.voice, tool)(app.staff(), *args)
    assert e.value.code is ErrorCode.FORBIDDEN


def test_every_voice_tool_call_is_audited(app):
    p, _ = app.open_call()
    app.c.voice.list_callback_slots(p)
    with pytest.raises(ActionError):
        app.c.voice.send_upload_link(p, "req_nope")
    tools = [e.tool for e in app.c.audit.events(app.firm)]
    assert "list_callback_slots" in tools and "send_upload_link" in tools
    assert app.c.audit.verify(app.firm) is None
    assert not app.c.repo.list(UploadLink, app.firm)
