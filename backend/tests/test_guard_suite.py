"""The guard suite: end-to-end attempts to record a promise without a real,
confirmed yes. Every test here is a way the model (or a bug) could try to
cheat; each must be refused by code, not by the prompt."""

from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest

from cadesk.domain.errors import ActionError, ErrorCode, RejectReason
from cadesk.domain.guard import CommitEvidence
from cadesk.domain.models import PromiseState, Speaker, TurnLabel
from cadesk.domain.principal import Principal, PrincipalKind

from .conftest import FIRM, THURSDAY

READBACK = "Just to confirm: you will send your Form 16 by Thursday, 19 November 2026. Is that right?"


def _propose(world, anita, when=THURSDAY):
    world.client("call_1", "Main Thursday ko Form 16 bhej dunga", TurnLabel.UNCLEAR)
    return world.actions.propose_promise(anita, "req_f16_c1", when)


def _promise_state(world, anita):
    [p] = [p for (f, _), p in world.repo._promises.items() if f == FIRM and p.client_id == anita.subject_id]
    return p.state


def _rejected(excinfo, reason: RejectReason):
    assert excinfo.value.code is ErrorCode.CONFIRMATION_REJECTED
    assert excinfo.value.reason is reason


# --- the happy path ----------------------------------------------------------


def test_confirmed_yes_records_the_promise(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Haan, sahi hai", TurnLabel.YES)

    result = world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))

    assert result.promised_date == THURSDAY
    assert _promise_state(world, anita) is PromiseState.CONFIRMED
    stored = world.repo.get_confirmation(FIRM, ticket.confirmation_id)
    assert stored.used_at is not None and stored.affirm_turn_id == yes.id


def test_readback_text_names_the_exact_date(world, anita):
    ticket = _propose(world, anita)
    assert "19 November 2026" in ticket.readback_text and "Thursday" in ticket.readback_text


def test_hindi_readback_is_accepted(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", "Confirm kar loon: aap Form 16 गुरुवार, १९ नवंबर तक bhejenge. Theek hai?")
    yes = world.client("call_1", "Ji haan", TurnLabel.YES)
    world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    assert _promise_state(world, anita) is PromiseState.CONFIRMED


# --- the model tries to skip or fake the confirmation ------------------------


def test_commit_before_any_readback_is_refused(world, anita):
    ticket = _propose(world, anita)
    said = world.client("call_1", "Haan", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=said.id, affirm_turn_id=said.id))
    _rejected(e, RejectReason.NO_READBACK)
    assert _promise_state(world, anita) is PromiseState.PROPOSED


def test_readback_without_the_date_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", "So you'll send it on Thursday, right?")
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.READBACK_MISSING_DATE)


def test_readback_of_a_different_date_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", "You will send it by 20 November. Okay?")
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.READBACK_MISSING_DATE)


def test_readback_spoken_before_the_proposal_does_not_count(world, anita):
    early_rb = world.agent("call_1", READBACK)
    early_yes = world.client("call_1", "Yes", TurnLabel.YES)
    ticket = world.actions.propose_promise(anita, "req_f16_c1", THURSDAY)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(
            anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=early_rb.id, affirm_turn_id=early_yes.id)
        )
    _rejected(e, RejectReason.READBACK_BEFORE_PROPOSAL)


def test_agent_turn_cited_as_the_clients_yes_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    forged = world.agent("call_1", "The client said yes.")
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=forged.id))
    _rejected(e, RejectReason.NO_AFFIRMATION)


def test_yes_to_a_different_question_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    world.client("call_1", "Ek minute...", TurnLabel.UNCLEAR)
    world.agent("call_1", "Shall I also email you the upload link?")
    yes = world.client("call_1", "Haan, bhej do", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.NOT_NEXT_TURN)


def test_turn_ids_from_another_call_are_not_found(world, anita):
    ticket = _propose(world, anita)
    other_rb = world.agent("call_2", READBACK)
    other_yes = world.client("call_2", "Yes", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(
            anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=other_rb.id, affirm_turn_id=other_yes.id)
        )
    _rejected(e, RejectReason.NO_READBACK)


# --- the client did not say yes ----------------------------------------------


def test_client_says_no_voids_the_promise(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    no = world.client("call_1", "Nahi, Thursday nahi ho payega", TurnLabel.NO)
    evidence = CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=no.id)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, evidence)
    _rejected(e, RejectReason.CLIENT_SAID_NO)
    assert _promise_state(world, anita) is PromiseState.VOID

    with pytest.raises(ActionError) as again:
        world.actions.commit_promise(anita, ticket.confirmation_id, evidence)
    _rejected(again, RejectReason.ALREADY_USED)


def test_unclear_answer_can_be_asked_again(world, anita):
    ticket = _propose(world, anita)
    rb1 = world.agent("call_1", READBACK)
    hmm = world.client("call_1", "Hmm", TurnLabel.UNCLEAR)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb1.id, affirm_turn_id=hmm.id))
    _rejected(e, RejectReason.CLIENT_UNCLEAR)
    assert _promise_state(world, anita) is PromiseState.PROPOSED

    rb2 = world.agent("call_1", "Sorry, once more: Form 16 by Thursday, 19 November. Is that right?")
    yes = world.client("call_1", "Haan ji", TurnLabel.YES)
    world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb2.id, affirm_turn_id=yes.id))
    assert _promise_state(world, anita) is PromiseState.CONFIRMED


def test_unlabelled_client_turn_counts_as_unclear(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    turn = world.say("call_1", Speaker.CLIENT, "yes", label=None)  # classifier gave no label
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=turn.id))
    _rejected(e, RejectReason.CLIENT_UNCLEAR)


# --- time, reuse and tampering ------------------------------------------------


def test_expired_ticket_is_refused_and_voided(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    world.clock.advance(timedelta(minutes=2))
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.EXPIRED)
    assert _promise_state(world, anita) is PromiseState.VOID


def test_ticket_cannot_be_used_twice(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    evidence = CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id)
    world.actions.commit_promise(anita, ticket.confirmation_id, evidence)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, evidence)
    _rejected(e, RejectReason.ALREADY_USED)


def test_date_changed_after_proposal_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    # Simulate a bug (or tampering) that edits the stored promise after the read-back.
    [p] = [p for p in world.repo._promises.values() if p.client_id == "cli_anita"]
    world.repo.save_promise(p.model_copy(update={"promised_date": p.promised_date + timedelta(days=7)}))
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.BINDING_CHANGED)


def test_new_proposal_replaces_the_open_one(world, anita):
    first = _propose(world, anita)
    second = world.actions.propose_promise(anita, "req_f16_c1", THURSDAY + timedelta(days=1))
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(anita, first.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.PROMISE_NOT_PROPOSED)
    assert second.confirmation_id != first.confirmation_id


def test_two_simultaneous_commits_record_exactly_one(world, anita, monkeypatch):
    ticket = _propose(world, anita)
    # Widen the race window: pause after reading the ticket, so without a
    # transaction lock both threads would read it as unused and both commit.
    real_get = world.repo.get_confirmation

    def slow_get(*args):
        found = real_get(*args)
        time.sleep(0.05)
        return found

    monkeypatch.setattr(world.repo, "get_confirmation", slow_get)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    evidence = CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id)
    barrier, outcomes = threading.Barrier(2), []

    def attempt():
        barrier.wait()
        try:
            world.actions.commit_promise(anita, ticket.confirmation_id, evidence)
            outcomes.append("ok")
        except ActionError as err:
            outcomes.append(err.reason)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(map(str, outcomes)) == sorted(["ok", str(RejectReason.ALREADY_USED)])


# --- identity comes from the session, not the model ----------------------------


def test_another_client_cannot_commit_my_ticket(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    ravi = Principal.client(FIRM, "cli_ravi", "call_1")
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(ravi, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    assert e.value.code is ErrorCode.NOT_FOUND


def test_same_client_in_a_different_call_is_refused(world, anita):
    ticket = _propose(world, anita)
    rb = world.agent("call_1", READBACK)
    yes = world.client("call_1", "Yes", TurnLabel.YES)
    later_session = Principal.client(FIRM, "cli_anita", "call_9")
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(later_session, ticket.confirmation_id, CommitEvidence(readback_turn_id=rb.id, affirm_turn_id=yes.id))
    _rejected(e, RejectReason.WRONG_CALL)


def test_staff_cannot_commit_on_a_clients_behalf(world, anita):
    ticket = _propose(world, anita)
    staff = Principal(kind=PrincipalKind.STAFF, firm_id=FIRM, subject_id="usr_meera")
    with pytest.raises(ActionError) as e:
        world.actions.commit_promise(staff, ticket.confirmation_id, CommitEvidence(readback_turn_id="x", affirm_turn_id="y"))
    assert e.value.code is ErrorCode.FORBIDDEN
