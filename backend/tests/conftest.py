"""A small synthetic firm and a helper that plays the voice gateway's part."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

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
    repo: InMemoryRepository
    audit: AuditLog
    clock: FixedClock
    actions: PromiseActions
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


@pytest.fixture
def world() -> World:
    repo = InMemoryRepository()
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
    audit = AuditLog()
    return World(repo=repo, audit=audit, clock=clock, actions=PromiseActions(repo, audit, clock))


@pytest.fixture
def anita() -> Principal:
    return Principal.client(FIRM, "cli_anita", "call_1")
