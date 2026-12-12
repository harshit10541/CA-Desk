"""Partner Q&A (task 10): cited answers, partner-only, and the fallback."""

from __future__ import annotations

import httpx
import pytest

from cadesk.adapters.llm import GeminiClient
from cadesk.domain.errors import ActionError, ErrorCode


def _ask(app, q, role="PARTNER"):
    return app.c.qa.ask(app.staff(role, "usr_anil"), q)


def test_who_has_not_sent_form_16(app):
    a = _ask(app, "Who hasn't sent Form 16?")
    assert a.engine == "rules"
    assert {f.id for f in a.citations} == {"req_anita_f16", "req_ravi_f16"}
    assert "[req_ravi_f16]" in a.answer


def test_named_client_and_overdue(app):
    assert {f.id for f in _ask(app, "What is pending from Ravi?").citations} >= {"req_ravi_f16", "req_ravi_bank"}
    assert [f.id for f in _ask(app, "anything overdue?").citations] == ["req_ravi_f16"]


def test_staff_cannot_ask(app):
    with pytest.raises(ActionError) as e:
        _ask(app, "Who is pending?", role="STAFF")
    assert e.value.code is ErrorCode.FORBIDDEN


def _gemini(text):
    def handler(request):
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}]})
    return GeminiClient("k", "m", http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_gemini_answer_with_valid_citations_is_used(app):
    app.c.qa.llm = _gemini("Ravi Kumar's Form 16 is overdue [req_ravi_f16].")
    a = _ask(app, "anything overdue?")
    assert a.engine == "gemini" and [f.id for f in a.citations] == ["req_ravi_f16"]


@pytest.mark.parametrize("text", ["Everyone has sent everything.", "Sunil owes a GST return [req_sunil_gst]."])
def test_uncited_or_invented_gemini_answer_falls_back(app, text):
    app.c.qa.llm = _gemini(text)
    a = _ask(app, "Who hasn't sent Form 16?")
    assert a.engine == "rules" and {f.id for f in a.citations} == {"req_anita_f16", "req_ravi_f16"}
