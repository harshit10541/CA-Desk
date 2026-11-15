"""get_pending and propose_promise: answers come only from the tracker, and
one client or firm can never reach another's data."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from cadesk.actions.promises import PromiseActions
from cadesk.audit.log import AuditLog
from cadesk.domain.clock import FixedClock
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.principal import Principal
from cadesk.domain.repository import InMemoryRepository

from .conftest import FIRM, NOW, OTHER_FIRM, THURSDAY


def test_pending_lists_only_my_pending_items_soonest_first(world, anita):
    result = world.actions.get_pending(anita)
    assert [i.requirement_id for i in result.items] == ["req_gst_c1", "req_f16_c1"]  # received bank statement left out
    assert result.items[0].doc_label == "GST data"
    assert result.as_of == world.repo.tracker_as_of(FIRM)


def test_same_client_id_in_another_firm_sees_only_that_firm(world):
    other = Principal.client(OTHER_FIRM, "cli_anita", "call_x")
    assert [i.requirement_id for i in world.actions.get_pending(other).items] == ["req_x"]


def test_no_tracker_data_means_no_answer_rather_than_a_guess():
    clock = FixedClock(NOW)
    actions = PromiseActions(InMemoryRepository(), AuditLog(), clock)
    with pytest.raises(ActionError) as e:
        actions.get_pending(Principal.client(FIRM, "cli_anita", "call_1"))
    assert e.value.code is ErrorCode.UPSTREAM_UNAVAILABLE


@pytest.mark.parametrize("requirement_id", ["req_f16_c2", "req_x", "req_does_not_exist"])
def test_cannot_propose_on_someone_elses_or_missing_document(world, anita, requirement_id):
    # Another client's row, another firm's row, and a made-up id all look the same.
    with pytest.raises(ActionError) as e:
        world.actions.propose_promise(anita, requirement_id, THURSDAY)
    assert e.value.code is ErrorCode.NOT_FOUND


def test_cannot_propose_for_a_document_already_received(world, anita):
    with pytest.raises(ActionError) as e:
        world.actions.propose_promise(anita, "req_bank_c1", THURSDAY)
    assert e.value.code is ErrorCode.INVALID_ARGUMENT


@pytest.mark.parametrize("when", [date(2026, 11, 14), date(2026, 11, 15) + timedelta(days=91)])
def test_date_must_be_today_or_later_and_within_90_days(world, anita, when):
    with pytest.raises(ActionError) as e:
        world.actions.propose_promise(anita, "req_f16_c1", when)
    assert e.value.code is ErrorCode.INVALID_ARGUMENT


def test_today_is_judged_in_indian_time(world, anita):
    # 20:00 UTC on 15 Nov is already 16 Nov in India, so 15 Nov is in the past.
    world.clock.advance(timedelta(hours=14))
    with pytest.raises(ActionError):
        world.actions.propose_promise(anita, "req_f16_c1", date(2026, 11, 15))
    assert world.actions.propose_promise(anita, "req_f16_c1", date(2026, 11, 16)).confirmation_id
