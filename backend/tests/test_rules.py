"""Unit tests for the small pure rules: date matching, state machine, transactions."""

from __future__ import annotations

from datetime import date

import pytest

from cadesk.domain.guard import mentions_date
from cadesk.domain.models import PromiseState
from cadesk.domain.state import IllegalTransition, check_transition

D = date(2026, 11, 19)


@pytest.mark.parametrize(
    "text",
    [
        "Thursday, 19 November 2026",
        "by the 19th of November",
        "19 Nov",
        "१९ नवंबर",
        "19 नवम्बर tak",
        "19/11",
        "2026-11-19",
        "November 19, is that right?",
    ],
)
def test_date_mentions_that_count(text):
    assert mentions_date(text, D)


@pytest.mark.parametrize(
    "text",
    [
        "Thursday",  # weekday alone
        "next week",
        "19 December",  # wrong month
        "9 November",  # wrong day
        "119 November",  # day embedded in a bigger number
        "November 2019",  # the year, not the day
        "11/19",  # month-first is ambiguous in India; not accepted
    ],
)
def test_date_mentions_that_do_not(text):
    assert not mentions_date(text, D)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (None, PromiseState.CONFIRMED),  # must be proposed first
        (PromiseState.VOID, PromiseState.CONFIRMED),
        (PromiseState.PROPOSED, PromiseState.FULFILLED),
        (PromiseState.CONFIRMED, PromiseState.PROPOSED),
    ],
)
def test_illegal_transitions_raise(old, new):
    with pytest.raises(IllegalTransition):
        check_transition(old, new)


def test_failed_transaction_leaves_nothing_behind(world, anita):
    before = world.repo.open_promises_for("firm_sharma", "req_f16_c1", "call_1")
    with pytest.raises(RuntimeError):
        with world.repo.transaction():
            world.actions.propose_promise(anita, "req_f16_c1", D)
            raise RuntimeError("crash mid-write")
    assert world.repo.open_promises_for("firm_sharma", "req_f16_c1", "call_1") == before == []
