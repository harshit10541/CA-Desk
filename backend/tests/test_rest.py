"""The REST door end to end: sign in, a whole client call over HTTP, upload,
approvals and audit. Identity only ever comes from a verified token."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cadesk.doors.rest import create_app


@pytest.fixture
def http(app):
    with TestClient(create_app(app.c, run_scheduler=False)) as client:
        yield client


def _login(http, email, password="demo1234"):
    r = http.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"authorization": f"Bearer {r.json()['token']}"}


def test_health_reports_backends(http):
    body = http.get("/api/health").json()
    assert body["ok"] and body["backends"]["mail"] == "console"


def test_wrong_password_is_refused_and_audited(http, app):
    r = http.post("/api/auth/login", json={"email": "meera@demo.cadesk", "password": "nope"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    last = app.c.audit.events(app.firm)[-1]
    assert last.tool == "login" and last.outcome == "error" and "nope" not in str(last.model_dump())


def test_staff_endpoints_need_a_staff_token(http, app):
    assert http.get("/api/overview").status_code == 403
    p, _ = app.open_call()
    client_token = app.c.signer.client_session_token(p.firm_id, p.subject_id, p.call_id)
    assert http.get("/api/overview", headers={"authorization": f"Bearer {client_token}"}).status_code == 403


def test_client_token_cannot_be_forged_from_a_staff_token(http):
    staff = _login(http, "meera@demo.cadesk")
    assert http.post("/api/client/say", headers=staff, json={"text": "yes"}).status_code == 403


def test_whole_call_over_http(http, app):
    staff = _login(http, "meera@demo.cadesk")
    link = http.post("/api/clients/cli_anita/call-link", headers=staff).json()
    token = link["url"].rsplit("/c/", 1)[1]
    opened = http.post("/api/client/open", json={"link_token": token}).json()
    assert opened["client_name"] == "Anita Verma" and "By when" in opened["turn"]["agent"][-1]
    me = {"authorization": f"Bearer {opened['session_token']}"}
    r = http.post("/api/client/say", headers=me, json={"text": "Thursday"}).json()
    assert "19 November 2026" in r["agent"][-1]
    r = http.post("/api/client/say", headers=me, json={"text": "haan ji"}).json()
    assert r["events"][0]["tool"] == "commit_promise" and r["events"][0]["ok"]
    # Re-opening the same link resumes the call without a second greeting.
    again = http.post("/api/client/open", json={"link_token": token}).json()
    assert again["turn"]["agent"] == [] and len(again["transcript"]) > 3
    detail = http.get("/api/clients/cli_anita", headers=staff).json()
    assert detail["promises"][0]["state"] == "CONFIRMED" and detail["calls"][0]["transcript"]
    assert http.post("/api/client/end", headers=me).json()["status"] == "ENDED"
    assert http.post("/api/client/open", json={"link_token": token}).status_code == 403


def test_upload_page_flow(http, app):
    p, _ = app.open_call()
    app.c.voice.send_upload_link(p, "req_anita_f16")
    token = app.c.mailer.sent[-1].body.split("/u/")[1].split()[0]
    info = http.get(f"/api/upload/{token}").json()
    assert info["doc_label"] == "Form 16" and not info["used"]
    r = http.post(f"/api/upload/{token}", files={"file": ("form16.pdf", b"%PDF demo", "application/pdf")})
    assert r.status_code == 200 and r.json()["requirement_id"] == "req_anita_f16"
    assert http.get(f"/api/upload/{token}").json()["used"]


def test_sweep_approve_and_audit_over_http(http, app):
    approver = _login(http, "rajesh@demo.cadesk")
    staff = _login(http, "meera@demo.cadesk")
    assert http.post("/api/sweep", headers=staff).status_code == 403
    assert http.post("/api/sweep", headers=approver).json()["drafts_created"] == 3
    draft = http.get("/api/drafts", headers=staff).json()["drafts"][0]
    assert http.post(f"/api/drafts/{draft['id']}/approve", headers=staff).status_code == 403
    assert http.post(f"/api/drafts/{draft['id']}/approve", headers=approver).json()["status"] == "APPROVED"
    assert http.get("/api/outbox", headers=staff).json()["emails"][0]["status"] == "SENT"
    assert http.get("/api/dev/mailbox", headers=staff).json()[0]["to"] == draft["to_email"]
    page = http.get("/api/audit", headers=approver, params={"tool": "approve_draft"}).json()
    assert page["chain_ok"] and page["events"][0]["principal_id"] == "usr_rajesh"
    assert http.get("/api/audit", headers=staff).status_code == 403


def test_escalations_and_callbacks_for_staff(http, app):
    p, _ = app.open_call()
    app.c.voice.escalate(p, "DISPUTE", "Unhappy with the fee")
    slot = app.c.voice.list_callback_slots(p).slots[0]
    app.c.voice.book_callback(p, slot.start)
    staff = _login(http, "meera@demo.cadesk")
    [esc] = http.get("/api/escalations", headers=staff).json()
    assert http.post(f"/api/escalations/{esc['id']}/resolve", headers=staff, json={"note": "Called back"}).json()["status"] == "RESOLVED"
    [cb] = http.get("/api/callbacks", headers=staff).json()
    assert http.post(f"/api/callbacks/{cb['id']}/status", headers=staff, json={"status": "DONE"}).json()["status"] == "DONE"
    ov = http.get("/api/overview", headers=staff).json()
    assert ov["counts"]["open_escalations"] == 0 and ov["counts"]["clients"] == 5


def test_partner_qa_over_http(http):
    partner = _login(http, "anil@demo.cadesk")
    r = http.post("/api/qa", headers=partner, json={"question": "Who hasn't sent Form 16?"}).json()
    assert r["engine"] == "rules" and len(r["citations"]) == 2
