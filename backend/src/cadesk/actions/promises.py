"""get_pending, propose_promise and commit_promise.

These are the domain functions behind the MCP tools of the same name (task 3).
Every call, successful or not, is written to the audit log.

What each caller controls:
- principal: built by the door from a verified token. Never from model output.
- requirement_id, promised_date, confirmation_id: chosen by the voice model.
- evidence: attached by the voice gateway from its own transcript. The model
  never sees or supplies it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from cadesk.audit.log import AuditLog
from cadesk.domain.clock import Clock
from cadesk.domain.errors import ActionError, ErrorCode, RejectReason
from cadesk.domain.guard import VOIDING_REASONS, CommitEvidence, check_commit, promise_binding_hash
from cadesk.domain.models import (
    DOC_LABELS,
    Confirmation,
    DocType,
    Promise,
    PromiseState,
    RequirementStatus,
)
from cadesk.domain.principal import Principal, PrincipalKind
from cadesk.domain.repository import Repository

T = TypeVar("T")

# Which principals may call which action. Only a client's own session (via the
# gateway) can touch promises in the MVP; staff work through other actions.
_ALLOWED_CALLERS: dict[str, frozenset[PrincipalKind]] = {
    "get_pending": frozenset({PrincipalKind.CLIENT}),
    "propose_promise": frozenset({PrincipalKind.CLIENT}),
    "commit_promise": frozenset({PrincipalKind.CLIENT}),
}


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True)


class PendingItem(_Result):
    requirement_id: str
    doc_type: DocType
    doc_label: str
    period: str
    due_date: date


class PendingResult(_Result):
    items: list[PendingItem]
    as_of: datetime


class ProposeResult(_Result):
    confirmation_id: str
    readback_text: str
    expires_at: datetime


class CommitResult(_Result):
    promise_id: str
    requirement_id: str
    promised_date: date


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def readback_text(doc_label: str, period: str, d: date) -> str:
    return f"Just to confirm: you will send your {doc_label} for {period} by {d:%A}, {d.day} {d:%B %Y}. Is that right?"


class PromiseActions:
    def __init__(
        self,
        repo: Repository,
        audit: AuditLog,
        clock: Clock,
        *,
        ticket_ttl: timedelta = timedelta(minutes=2),
        max_days_ahead: int = 90,
        firm_tz: ZoneInfo = ZoneInfo("Asia/Kolkata"),
    ) -> None:
        self.repo = repo
        self.audit = audit
        self.clock = clock
        self.ticket_ttl = ticket_ttl
        self.max_days_ahead = max_days_ahead
        self.firm_tz = firm_tz

    # -- public actions -----------------------------------------------------

    def get_pending(self, principal: Principal) -> PendingResult:
        return self._audited("get_pending", principal, {}, lambda: self._get_pending(principal))

    def propose_promise(self, principal: Principal, requirement_id: str, promised_date: date) -> ProposeResult:
        args = {"requirement_id": requirement_id, "promised_date": promised_date.isoformat()}
        return self._audited(
            "propose_promise", principal, args, lambda: self._propose(principal, requirement_id, promised_date)
        )

    def commit_promise(self, principal: Principal, confirmation_id: str, evidence: CommitEvidence) -> CommitResult:
        args = {"confirmation_id": confirmation_id, "evidence": evidence.model_dump()}
        return self._audited(
            "commit_promise", principal, args, lambda: self._commit(principal, confirmation_id, evidence)
        )

    # -- plumbing -----------------------------------------------------------

    def _audited(self, tool: str, principal: Principal, args: dict[str, Any], fn: Callable[[], T]) -> T:
        try:
            result = fn()
        except ActionError as err:
            self.audit.append(
                principal=principal, tool=tool, args=args, outcome="error", result=err.to_dict(), at=self.clock.now()
            )
            raise
        self.audit.append(
            principal=principal,
            tool=tool,
            args=args,
            outcome="ok",
            result=result.model_dump(mode="json"),  # type: ignore[attr-defined]
            at=self.clock.now(),
        )
        return result

    def _authorize(self, tool: str, principal: Principal) -> None:
        if principal.kind not in _ALLOWED_CALLERS[tool]:
            raise ActionError(ErrorCode.FORBIDDEN, f"{principal.kind.value} may not call {tool}.")

    def _today(self) -> date:
        return self.clock.now().astimezone(self.firm_tz).date()

    # -- get_pending ----------------------------------------------------------

    def _get_pending(self, principal: Principal) -> PendingResult:
        self._authorize("get_pending", principal)
        as_of = self.repo.tracker_as_of(principal.firm_id)
        if as_of is None:
            # Never guess: no tracker data means no answer.
            raise ActionError(ErrorCode.UPSTREAM_UNAVAILABLE, "I can't check the tracker right now.")
        rows = self.repo.list_requirements(principal.firm_id, principal.subject_id)
        items = [
            PendingItem(
                requirement_id=r.id,
                doc_type=r.doc_type,
                doc_label=DOC_LABELS[r.doc_type],
                period=r.period,
                due_date=r.due_date,
            )
            for r in sorted(rows, key=lambda r: (r.due_date, r.id))
            if r.status is RequirementStatus.PENDING
        ]
        return PendingResult(items=items, as_of=as_of)

    # -- propose_promise ----------------------------------------------------

    def _propose(self, principal: Principal, requirement_id: str, promised_date: date) -> ProposeResult:
        self._authorize("propose_promise", principal)
        firm, client, call = principal.firm_id, principal.subject_id, principal.call_id
        assert call is not None  # guaranteed for client principals

        req = self.repo.get_requirement(firm, requirement_id)
        if req is None or req.client_id != client:
            # Same answer for "missing" and "someone else's", so ids can't be probed.
            raise ActionError(ErrorCode.NOT_FOUND, "I couldn't find that document for you.")
        if req.status is not RequirementStatus.PENDING:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "That document is not pending.")

        today = self._today()
        if promised_date < today:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "That date has already passed.")
        if promised_date > today + timedelta(days=self.max_days_ahead):
            raise ActionError(
                ErrorCode.INVALID_ARGUMENT, f"Please pick a date within {self.max_days_ahead} days."
            )

        now = self.clock.now()
        with self.repo.transaction():
            # A new proposal replaces any open one for the same document in this call.
            for old in self.repo.open_promises_for(firm, requirement_id, call):
                self.repo.save_promise(old.model_copy(update={"state": PromiseState.VOID}))

            promise = Promise(
                id=_new_id("prm"),
                firm_id=firm,
                client_id=client,
                requirement_id=requirement_id,
                promised_date=promised_date,
                state=PromiseState.PROPOSED,
                call_id=call,
                created_at=now,
            )
            ticket = Confirmation(
                id=_new_id("cnf"),
                firm_id=firm,
                client_id=client,
                call_id=call,
                promise_id=promise.id,
                binding_hash=promise_binding_hash(promise),
                issued_after_seq=self.repo.last_seq(firm, call),
                created_at=now,
                expires_at=now + self.ticket_ttl,
            )
            self.repo.save_promise(promise)
            self.repo.save_confirmation(ticket)

        return ProposeResult(
            confirmation_id=ticket.id,
            readback_text=readback_text(DOC_LABELS[req.doc_type], req.period, promised_date),
            expires_at=ticket.expires_at,
        )

    # -- commit_promise -----------------------------------------------------

    def _commit(self, principal: Principal, confirmation_id: str, evidence: CommitEvidence) -> CommitResult:
        self._authorize("commit_promise", principal)
        firm = principal.firm_id
        now = self.clock.now()
        rejection: RejectReason | None = None

        with self.repo.transaction():
            ticket = self.repo.get_confirmation(firm, confirmation_id)
            if ticket is None or ticket.client_id != principal.subject_id:
                raise ActionError(ErrorCode.NOT_FOUND, "I couldn't find that confirmation.")
            if ticket.call_id != principal.call_id:
                raise ActionError.rejected(RejectReason.WRONG_CALL)

            promise = self.repo.get_promise(firm, ticket.promise_id)
            assert promise is not None, "a ticket always points at a stored promise"

            rejection = check_commit(
                confirmation=ticket,
                promise=promise,
                call_turns=self.repo.turns_for_call(firm, ticket.call_id),
                evidence=evidence,
                now=now,
            )

            if rejection is None:
                self.repo.save_confirmation(
                    ticket.model_copy(
                        update={
                            "used_at": now,
                            "readback_turn_id": evidence.readback_turn_id,
                            "affirm_turn_id": evidence.affirm_turn_id,
                        }
                    )
                )
                self.repo.save_promise(promise.model_copy(update={"state": PromiseState.CONFIRMED, "confirmed_at": now}))
                return CommitResult(
                    promise_id=promise.id, requirement_id=promise.requirement_id, promised_date=promise.promised_date
                )

            if rejection in VOIDING_REASONS:
                # Persist the void, then raise after the transaction commits.
                self.repo.save_confirmation(ticket.model_copy(update={"used_at": now}))
                self.repo.save_promise(promise.model_copy(update={"state": PromiseState.VOID}))

        raise ActionError.rejected(rejection)
