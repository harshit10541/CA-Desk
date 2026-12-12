"""Partner Q&A (task 10): plain-language questions about the firm's own data,
answered with citations to the records the answer rests on.

Facts are gathered from this firm's rows only. With Gemini configured, the
model answers from those facts and must cite their ids; an answer that cites
nothing, or an id that is not a fact, is thrown away and the rules-based
fallback worker answers instead. Without Gemini the fallback answers.
"""

from __future__ import annotations

import json
import re
from datetime import date
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase
from cadesk.adapters.llm import GeminiClient, LlmError
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import (
    DOC_LABELS,
    Client,
    DocType,
    Escalation,
    EscalationStatus,
    Promise,
    PromiseState,
    RequirementStatus,
)
from cadesk.domain.principal import Principal, PrincipalKind

ASKERS = frozenset({PrincipalKind.PARTNER, PrincipalKind.APPROVER})
MAX_FACTS = 400


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    kind: str
    text: str


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True)
    answer: str
    citations: list[Fact]
    engine: str  # "gemini" or "rules"


_DOC_WORDS = {
    DocType.FORM_16: ("form 16", "form16", "f16"),
    DocType.GST_DATA: ("gst",),
    DocType.BANK_STATEMENT: ("bank", "statement"),
}

QA_PROMPT = """You answer a CA firm partner's question using ONLY the facts below.
Every sentence that states a fact must cite the fact ids it uses in square brackets, like [req_123].
If the facts do not answer the question, say so plainly. Never invent clients, documents or dates.
Today is {today}.

FACTS (JSON lines):
{facts}"""


class QaActions(ActionBase):
    ALLOWED = {"ask": ASKERS}

    def __init__(self, repo, audit, clock, *, llm: GeminiClient | None, firm_tz: ZoneInfo = ZoneInfo("Asia/Kolkata")) -> None:
        super().__init__(repo, audit, clock)
        self.llm, self.tz = llm, firm_tz

    def _today(self) -> date:
        return self.clock.now().astimezone(self.tz).date()

    def facts(self, firm_id: str) -> list[Fact]:
        today = self._today()
        clients = {c.id: c for c in self.repo.list(Client, firm_id)}
        out: list[Fact] = []
        for c in clients.values():
            for r in self.repo.list_requirements(firm_id, c.id):
                overdue = " (overdue)" if r.status is RequirementStatus.PENDING and r.due_date < today else ""
                out.append(Fact(id=r.id, kind="requirement",
                                text=f"{c.name}: {DOC_LABELS[r.doc_type]} for {r.period}, due {r.due_date}, "
                                     f"status {r.status.value}{overdue}"))
        for p in self.repo.list(Promise, firm_id):
            if p.state in (PromiseState.PROPOSED, PromiseState.VOID):
                continue
            req = self.repo.get_requirement(firm_id, p.requirement_id)
            name = clients[p.client_id].name if p.client_id in clients else p.client_id
            label = DOC_LABELS[req.doc_type] if req else p.requirement_id
            out.append(Fact(id=p.id, kind="promise",
                            text=f"{name} promised {label} by {p.promised_date}; promise is {p.state.value}"))
        for e in self.repo.list(Escalation, firm_id):
            name = clients[e.client_id].name if e.client_id in clients else e.client_id
            out.append(Fact(id=e.id, kind="escalation",
                            text=f"{name}: escalation {e.reason.value}, {e.status.value}: {e.summary}"))
        return out[:MAX_FACTS]

    def ask(self, principal: Principal, question: str) -> Answer:
        def run() -> Answer:
            self._authorize("ask", principal)
            q = question.strip()
            if not q:
                raise ActionError(ErrorCode.INVALID_ARGUMENT, "Please type a question.")
            facts = self.facts(principal.firm_id)
            if self.llm is not None:
                answer = self._ask_llm(q, facts)
                if answer is not None:
                    return answer
            return rules_answer(q, facts, self.repo.list(Client, principal.firm_id))
        return self._audited("ask", principal, {"question": question[:500]}, run,
                             lambda r: {"engine": r.engine, "citations": [f.id for f in r.citations]})

    def _ask_llm(self, question: str, facts: list[Fact]) -> Answer | None:
        lines = "\n".join(json.dumps(f.model_dump(), ensure_ascii=False) for f in facts)
        try:
            reply = self.llm.generate(system=QA_PROMPT.format(today=self._today(), facts=lines),
                                      contents=[{"role": "user", "parts": [{"text": question}]}])
        except LlmError:
            return None
        by_id = {f.id: f for f in facts}
        cited = re.findall(r"\[([A-Za-z0-9_\-]+)\]", reply.text)
        if not reply.text or not cited or any(c not in by_id for c in cited):
            return None  # uncited or made-up ids: let the fallback answer
        seen = list(dict.fromkeys(cited))
        return Answer(answer=reply.text, citations=[by_id[c] for c in seen], engine="gemini")


def rules_answer(question: str, facts: list[Fact], clients: list[Client]) -> Answer:
    """The fallback worker: a handful of question shapes, answered straight from facts."""
    q = question.lower()
    reqs = [f for f in facts if f.kind == "requirement"]

    def done(text: str, cites: list[Fact]) -> Answer:
        if not cites:
            return Answer(answer=text, citations=[], engine="rules")
        return Answer(answer=text + "\n" + "\n".join(f"- {f.text} [{f.id}]" for f in cites[:50]),
                      citations=cites[:50], engine="rules")

    named = [c for c in clients if c.name.lower() in q or c.name.lower().split()[0] in q.split()]
    if named:
        c = named[0]
        cites = [f for f in facts if f.text.startswith(c.name + ":") or f.text.startswith(c.name + " ")]
        return done(f"Here is what we have on {c.name}:", cites)
    if "broken" in q or "missed" in q:
        cites = [f for f in facts if f.kind == "promise" and f.text.endswith("BROKEN")]
        return done(f"{len(cites)} promise(s) were broken." if cites else "No promises are broken.", cites)
    if "promise" in q or "committed" in q:
        cites = [f for f in facts if f.kind == "promise" and f.text.endswith("CONFIRMED")]
        return done(f"{len(cites)} open promise(s) from clients:" if cites else "No open promises.", cites)
    if "escalat" in q or "complain" in q:
        cites = [f for f in facts if f.kind == "escalation" and "OPEN" in f.text]
        return done(f"{len(cites)} open escalation(s):" if cites else "No open escalations.", cites)
    pending = [f for f in reqs if "status PENDING" in f.text]
    for doc, words in _DOC_WORDS.items():
        if any(w in q for w in words):
            label = DOC_LABELS[doc]
            cites = [f for f in pending if f": {label} for" in f.text]
            return done(f"{len(cites)} client(s) have not sent their {label}:" if cites
                        else f"Every {label} on the tracker has been received.", cites)
    if "overdue" in q or "late" in q:
        cites = [f for f in pending if f.text.endswith("(overdue)")]
        return done(f"{len(cites)} document(s) are overdue:" if cites else "Nothing is overdue.", cites)
    if "pending" in q or "not sent" in q or "waiting" in q or "baaki" in q:
        return done(f"{len(pending)} document(s) are pending:", pending)
    return done("I can answer questions about pending or overdue documents, Form 16 / GST / bank statements, "
                "promises, broken promises, escalations, or a named client. Try: 'Who hasn't sent Form 16?'", [])
