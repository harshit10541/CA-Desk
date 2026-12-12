"""Every action is logged, failures included, and tampering is detectable."""

from __future__ import annotations

import pytest

from cadesk.domain.errors import ActionError
from cadesk.domain.guard import CommitEvidence
from cadesk.domain.models import TurnLabel

from .conftest import FIRM, OTHER_FIRM, THURSDAY


def _full_call(world, anita):
    world.actions.get_pending(anita)
    ticket = world.actions.propose_promise(anita, "req_f16_c1", THURSDAY)
    rb = world.agent("call_1", "Form 16 by Thursday, 19 November 2026. Is that right?")
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))


def test_every_call_is_logged_with_who_and_which_call(world, anita):
    _full_call(world, anita)
    events = world.audit.events(FIRM)
    assert [e.tool for e in events] == ["get_pending", "propose_promise", "commit_promise"]
    assert all(e.outcome == "ok" and e.principal_id == "cli_anita" and e.call_id == "call_1" for e in events)
    assert events[2].args["evidence"]["affirm_turn_id"].startswith("turn_")


def test_failures_are_logged_too(world, anita):
    with pytest.raises(ActionError):
        world.actions.propose_promise(anita, "req_f16_c2", THURSDAY)
    [event] = world.audit.events(FIRM)
    assert event.outcome == "error" and event.result["code"] == "NOT_FOUND"


def test_chain_is_intact_and_per_firm(world, anita):
    _full_call(world, anita)
    assert world.audit.verify(FIRM) is None
    assert world.audit.events(OTHER_FIRM) == []


def _memory_only(world):
    if world.backend != "memory":
        pytest.skip("tampers with the in-memory chain directly; SQL tampering is covered in test_sql.py")


def test_editing_a_past_event_is_detected(world, anita):
    _memory_only(world)
    _full_call(world, anita)
    chain = world.audit._events[FIRM]
    chain[1] = chain[1].model_copy(update={"args": {"requirement_id": "req_f16_c1", "promised_date": "2026-12-31"}})
    assert world.audit.verify(FIRM) == 2


def test_deleting_a_past_event_is_detected(world, anita):
    _memory_only(world)
    _full_call(world, anita)
    del world.audit._events[FIRM][0]
    assert world.audit.verify(FIRM) == 1
