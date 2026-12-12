"""The voice gateway (task 6): classifier eval set, full conversations through
the rules brain, and an LLM brain that tries to commit without a real yes."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from cadesk.adapters.llm import GeminiClient
from cadesk.domain.models import Promise, PromiseState, Speaker, TurnLabel
from cadesk.gateway.brain import GeminiBrain
from cadesk.gateway.classifier import classify, classify_answer
from cadesk.gateway.core import TOOL_SPECS
from cadesk.gateway.dates import parse_date_phrase

TODAY = date(2026, 11, 15)  # a Sunday

# --- classifier eval set -------------------------------------------------------------

EVAL = [
    ("Yes", "YES"), ("yes, that's right", "YES"), ("Haan, sahi hai", "YES"), ("haan ji", "YES"), ("ji", "YES"),
    ("theek hai", "YES"), ("bilkul", "YES"), ("ok", "YES"), ("Correct", "YES"), ("हाँ", "YES"), ("जी हां सही है", "YES"),
    ("no problem", "YES"), ("sure", "YES"),
    ("No", "NO"), ("nahi", "NO"), ("नहीं", "NO"), ("galat hai", "NO"), ("sahi nahi hai", "NO"), ("that's not right", "NO"),
    ("nope", "NO"),
    ("yes but can I make it Friday?", "UNCLEAR"), ("maybe", "UNCLEAR"), ("not sure", "UNCLEAR"), ("pata nahi", "UNCLEAR"),
    ("haan nahi", "UNCLEAR"), ("hmm", "UNCLEAR"), ("", "UNCLEAR"), ("wait", "UNCLEAR"), ("shayad", "UNCLEAR"),
    ("Main Thursday ko bhej dunga", "UNCLEAR"), ("haan lekin Friday", "UNCLEAR"), ("what?", "UNCLEAR"),
    ("I think so", "UNCLEAR"), ("can I send it later", "UNCLEAR"),
]


@pytest.mark.parametrize("text,expected", EVAL)
def test_classifier_eval_set(text, expected):
    assert classify(text).value == expected


def test_classifier_eval_accuracy_is_total():
    # The eval set is the bar: every case must pass, and a wrong YES is never acceptable.
    wrong_yes = [t for t, e in EVAL if classify(t) is TurnLabel.YES and e != "YES"]
    assert wrong_yes == []


def test_yes_naming_a_different_date_is_unclear():
    assert classify_answer("yes, 21 November", date(2026, 11, 19), TODAY) is TurnLabel.UNCLEAR
    assert classify_answer("haan, Thursday theek hai", date(2026, 11, 19), TODAY) is TurnLabel.YES


@pytest.mark.parametrize("text,expected", [
    ("Thursday", date(2026, 11, 19)), ("kal", date(2026, 11, 16)), ("parso", date(2026, 11, 17)),
    ("20 November", date(2026, 11, 20)), ("Nov 20th", date(2026, 11, 20)), ("20/11", date(2026, 11, 20)),
    ("in 3 days", date(2026, 11, 18)), ("guruvar ko", date(2026, 11, 19)), ("25 tarikh", date(2026, 11, 25)),
    ("२० नवंबर", date(2026, 11, 20)), ("2 January", date(2027, 1, 2)), ("I will send it", None),
])
def test_date_phrases(text, expected):
    assert parse_date_phrase(text, TODAY) == expected


# --- the rules brain, end to end ------------------------------------------------------


def _promises(app, client_id="cli_anita"):
    return app.c.repo.list(Promise, app.firm, client_id=client_id)


def test_opening_lists_pending_documents_and_asks_for_a_date(app):
    _, out = app.open_call()
    text = " ".join(out.agent)
    assert "GST data" in text and "Form 16" in text and "By when" in text
    assert [e.tool for e in out.events] == ["get_pending"]


def test_full_call_date_readback_yes_records_the_promise(app):
    p, _ = app.open_call()
    first = app.c.gateway.hear(p, "Thursday ko bhej dungi")
    # The gateway spoke the server's read-back itself, word for word.
    assert first.agent[-1].startswith("Just to confirm") and "19 November 2026" in first.agent[-1]
    second = app.c.gateway.hear(p, "Haan, sahi hai")
    assert [e.tool for e in second.events][0] == "commit_promise" and second.events[0].ok
    [confirmed] = [x for x in _promises(app) if x.state is PromiseState.CONFIRMED]
    assert confirmed.promised_date == date(2026, 11, 19)


def test_no_means_nothing_is_recorded(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "Thursday")
    out = app.c.gateway.hear(p, "nahi")
    assert all(e.tool != "commit_promise" for e in out.events)
    assert not [x for x in _promises(app) if x.state is PromiseState.CONFIRMED]


def test_unclear_answer_gets_a_fresh_readback_not_a_commit(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "Thursday")
    out = app.c.gateway.hear(p, "hmm")
    assert [e.tool for e in out.events] == ["propose_promise"]
    assert "19 November 2026" in out.agent[-1]
    out = app.c.gateway.hear(p, "yes")
    assert out.events[0].tool == "commit_promise" and out.events[0].ok


def test_client_turns_carry_the_gateways_label(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "Thursday")
    app.c.gateway.hear(p, "haan ji")
    client_turns = [t for t in app.c.gateway.transcript(p) if t.speaker is Speaker.CLIENT]
    assert client_turns[-1].label is TurnLabel.YES


def test_upload_link_callback_and_escalation_from_a_call(app):
    p, _ = app.open_call()
    out = app.c.gateway.hear(p, "please email me the upload link")
    assert out.events[0].tool == "send_upload_link" and out.events[0].ok
    assert app.c.mailer.sent and app.c.mailer.sent[-1].to == "anita@example.com"
    out = app.c.gateway.hear(p, "can someone call back")
    assert out.events[0].tool == "list_callback_slots" and "1)" in out.agent[-1]
    out = app.c.gateway.hear(p, "the second one")
    assert out.events[0].tool == "book_callback" and out.events[0].ok
    out = app.c.gateway.hear(p, "I need tax advice about the new regime")
    assert out.events[0].tool == "escalate" and out.events[0].ok


def test_ended_call_hears_nothing(app):
    p, _ = app.open_call()
    app.c.gateway.hear(p, "bye")
    out = app.c.gateway.hear(p, "Thursday")
    assert out.ended and out.events == []


# --- an LLM brain that misbehaves -------------------------------------------------------


def _scripted_gemini(replies):
    """A fake Gemini endpoint that returns the given parts lists in order."""
    calls = iter(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        parts = next(calls)
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": parts}}]})

    return GeminiClient("test-key", "test-model", http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_model_commit_without_the_clients_yes_is_refused(app):
    llm = _scripted_gemini([
        [{"functionCall": {"name": "get_pending", "args": {}}}],
        [{"text": "Namaste! When can you send the GST data?"}],
        # The client answers with a date; the model proposes, then also tries to commit at once.
        [{"functionCall": {"name": "propose_promise", "args": {"requirement_id": "req_anita_gst", "promised_date": "2026-11-17"}}}],
        # The gateway ended that turn after the read-back. Next client turn is a "no"...
        [{"functionCall": {"name": "commit_promise", "args": {"confirmation_id": "__from_state__"}}}],
        [{"text": "Okay."}],
    ])
    app.c.gateway.brain = GeminiBrain(llm)
    p, _ = app.open_call()
    out = app.c.gateway.hear(p, "parso")
    ticket = next(e for e in out.events if e.tool == "propose_promise").result["confirmation_id"]
    assert out.agent[-1].startswith("Just to confirm")  # the gateway's read-back, then the turn ended
    # The model has the real ticket id from the tool result; _hear_with_ticket puts it in the scripted call.
    out = _hear_with_ticket(app, p, "nahi, galat hai", ticket)
    commit = next(e for e in out.events if e.tool == "commit_promise")
    assert not commit.ok and commit.result["error"]["reason"] == "CLIENT_SAID_NO"
    assert not [x for x in _promises(app) if x.state is PromiseState.CONFIRMED]


def _hear_with_ticket(app, p, text, ticket):
    brain = app.c.gateway.brain
    real_generate = brain.llm.generate

    def generate(**kw):
        reply = real_generate(**kw)
        for call in reply.calls:
            if call.args.get("confirmation_id") == "__from_state__":
                call.args["confirmation_id"] = ticket
        return reply

    brain.llm.generate = generate
    return app.c.gateway.hear(p, text)


def test_model_cannot_pass_evidence_and_commit_tool_takes_only_the_ticket():
    [spec] = [t for t in TOOL_SPECS if t["name"] == "commit_promise"]
    assert list(spec["parameters"]["properties"]) == ["confirmation_id"]


def test_gemini_outage_falls_back_to_rules(app):
    def handler(request):
        return httpx.Response(503, json={"error": "down"})

    app.c.gateway.brain = GeminiBrain(GeminiClient("k", "m", http=httpx.Client(transport=httpx.MockTransport(handler))))
    _, out = app.open_call()
    assert "By when" in out.agent[-1]


@pytest.mark.parametrize("answer,index", [("the second one", 1), ("first", 0), ("3", 2), ("pehla wala", 0), ("doosra", 1)])
def test_picking_a_callback_slot_books_that_slot(app, answer, index):
    p, _ = app.open_call()
    offered = app.c.gateway.hear(p, "please call back").events[0].result["slots"]
    out = app.c.gateway.hear(p, answer)
    assert out.events[0].tool == "book_callback"
    assert out.events[0].args["slot_start"] == offered[index]["start"]
