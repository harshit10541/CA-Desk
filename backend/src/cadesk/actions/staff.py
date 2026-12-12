"""What the CA web app does (task 9): sign in, overview, client detail,
escalations, callbacks, and audit search."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase
from cadesk.audit.log import AuditEvent
from cadesk.auth.tokens import TokenSigner, check_password
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import (
    DOC_LABELS,
    Call,
    CallbackBooking,
    CallbackStatus,
    Client,
    Draft,
    DraftStatus,
    Escalation,
    EscalationStatus,
    Promise,
    PromiseState,
    RequirementStatus,
    StaffUser,
    UploadLink,
)
from cadesk.domain.principal import Principal, PrincipalKind

READERS = frozenset({PrincipalKind.STAFF, PrincipalKind.APPROVER, PrincipalKind.PARTNER})
AUDITORS = frozenset({PrincipalKind.APPROVER, PrincipalKind.PARTNER})


class _R(BaseModel):
    model_config = ConfigDict(frozen=True)


class LoginResult(_R):
    token: str
    user_id: str
    name: str
    role: str
    firm_id: str


class ClientRow(_R):
    id: str
    name: str
    phone: str
    email: str
    language: str
    pending: int
    next_due: str | None
    confirmed_promises: int
    broken_promises: int
    open_escalations: int


class Overview(_R):
    tracker_as_of: datetime | None
    clients: list[ClientRow]
    counts: dict[str, int]


class ClientDetail(_R):
    client: Client
    requirements: list[dict[str, Any]]
    promises: list[Promise]
    calls: list[dict[str, Any]]
    uploads: list[UploadLink]
    callbacks: list[CallbackBooking]
    escalations: list[Escalation]


class AuditPage(_R):
    events: list[AuditEvent]
    chain_ok: bool
    first_bad_seq: int | None


class StaffActions(ActionBase):
    ALLOWED = {
        "login": frozenset({PrincipalKind.SYSTEM}),
        "overview": READERS,
        "client_detail": READERS,
        "list_escalations": READERS,
        "resolve_escalation": READERS,
        "list_callbacks": READERS,
        "set_callback_status": READERS,
        "audit_search": AUDITORS,
    }

    def __init__(self, repo, audit, clock, *, signer: TokenSigner) -> None:
        super().__init__(repo, audit, clock)
        self.signer = signer

    # -- sign in ---------------------------------------------------------------------

    def login(self, firm_id: str, email: str, password: str) -> LoginResult:
        email = email.strip().lower()
        who = Principal(kind=PrincipalKind.SYSTEM, firm_id=firm_id, subject_id=f"login:{email}")

        def run() -> LoginResult:
            self._authorize("login", who)
            user = next((u for u in self.repo.list(StaffUser, firm_id) if u.email.lower() == email), None)
            if user is None or not check_password(password, user.password_hash):
                raise ActionError(ErrorCode.FORBIDDEN, "Wrong firm, email or password.")
            token = self.signer.staff_token(firm_id, user.id, user.role.value)
            return LoginResult(token=token, user_id=user.id, name=user.name, role=user.role.value, firm_id=firm_id)
        # never log the password or the token
        return self._audited("login", who, {"email": email}, run,
                             lambda r: {"user_id": r.user_id, "role": r.role})

    # -- overview ----------------------------------------------------------------------

    def overview(self, principal: Principal) -> Overview:
        def run() -> Overview:
            self._authorize("overview", principal)
            firm = principal.firm_id
            promises = self.repo.list(Promise, firm)
            escalations = self.repo.list(Escalation, firm, status=EscalationStatus.OPEN)
            rows = []
            for c in sorted(self.repo.list(Client, firm), key=lambda c: c.name):
                pending = [r for r in self.repo.list_requirements(firm, c.id) if r.status is RequirementStatus.PENDING]
                mine = [p for p in promises if p.client_id == c.id]
                rows.append(ClientRow(
                    id=c.id, name=c.name, phone=c.phone, email=c.email, language=c.language, pending=len(pending),
                    next_due=min(r.due_date for r in pending).isoformat() if pending else None,
                    confirmed_promises=sum(p.state is PromiseState.CONFIRMED for p in mine),
                    broken_promises=sum(p.state is PromiseState.BROKEN for p in mine),
                    open_escalations=sum(e.client_id == c.id for e in escalations),
                ))
            counts = {
                "clients": len(rows),
                "pending_documents": sum(r.pending for r in rows),
                "confirmed_promises": sum(p.state is PromiseState.CONFIRMED for p in promises),
                "broken_promises": sum(p.state is PromiseState.BROKEN for p in promises),
                "open_escalations": len(escalations),
                "drafts_awaiting_approval": len(self.repo.list(Draft, firm, status=DraftStatus.DRAFT)),
                "callbacks_booked": len(self.repo.list(CallbackBooking, firm, status=CallbackStatus.BOOKED)),
            }
            return Overview(tracker_as_of=self.repo.tracker_as_of(firm), clients=rows, counts=counts)
        return self._audited("overview", principal, {}, run, lambda r: {"clients": len(r.clients)})

    def client_detail(self, principal: Principal, client_id: str) -> ClientDetail:
        def run() -> ClientDetail:
            self._authorize("client_detail", principal)
            firm = principal.firm_id
            client = self.repo.get(Client, firm, client_id)
            if client is None:
                raise ActionError(ErrorCode.NOT_FOUND, "No such client.")
            reqs = [dict(r.model_dump(mode="json"), doc_label=DOC_LABELS[r.doc_type])
                    for r in sorted(self.repo.list_requirements(firm, client_id), key=lambda r: r.due_date)]
            calls = []
            for call in sorted(self.repo.list(Call, firm, client_id=client_id), key=lambda c: c.created_at, reverse=True):
                turns = self.repo.turns_for_call(firm, call.id)
                calls.append(dict(call.model_dump(mode="json"), transcript=[t.model_dump(mode="json") for t in turns]))
            return ClientDetail(
                client=client, requirements=reqs,
                promises=sorted(self.repo.list(Promise, firm, client_id=client_id), key=lambda p: p.created_at, reverse=True),
                calls=calls,
                uploads=self.repo.list(UploadLink, firm, client_id=client_id),
                callbacks=self.repo.list(CallbackBooking, firm, client_id=client_id),
                escalations=self.repo.list(Escalation, firm, client_id=client_id),
            )
        return self._audited("client_detail", principal, {"client_id": client_id}, run,
                             lambda r: {"client_id": r.client.id, "calls": len(r.calls)})

    # -- escalations ----------------------------------------------------------------------

    def list_escalations(self, principal: Principal) -> list[Escalation]:
        def run() -> list[Escalation]:
            self._authorize("list_escalations", principal)
            return sorted(self.repo.list(Escalation, principal.firm_id), key=lambda e: e.created_at, reverse=True)
        return self._audited("list_escalations", principal, {}, run, lambda r: {"count": len(r)})

    def resolve_escalation(self, principal: Principal, escalation_id: str, note: str) -> Escalation:
        def run() -> Escalation:
            self._authorize("resolve_escalation", principal)
            esc = self.repo.get(Escalation, principal.firm_id, escalation_id)
            if esc is None:
                raise ActionError(ErrorCode.NOT_FOUND, "No such escalation.")
            if esc.status is EscalationStatus.RESOLVED:
                raise ActionError(ErrorCode.INVALID_ARGUMENT, "Already resolved.")
            done = esc.model_copy(update={"status": EscalationStatus.RESOLVED, "resolved_by": principal.subject_id,
                                          "resolved_at": self.clock.now(), "resolution_note": note.strip()[:1000]})
            self.repo.put(done)
            return done
        return self._audited("resolve_escalation", principal, {"escalation_id": escalation_id, "note": note}, run)

    # -- callbacks ---------------------------------------------------------------------------

    def list_callbacks(self, principal: Principal) -> list[CallbackBooking]:
        def run() -> list[CallbackBooking]:
            self._authorize("list_callbacks", principal)
            return sorted(self.repo.list(CallbackBooking, principal.firm_id), key=lambda b: b.slot_start)
        return self._audited("list_callbacks", principal, {}, run, lambda r: {"count": len(r)})

    def set_callback_status(self, principal: Principal, booking_id: str, status: str) -> CallbackBooking:
        def run() -> CallbackBooking:
            self._authorize("set_callback_status", principal)
            booking = self.repo.get(CallbackBooking, principal.firm_id, booking_id)
            if booking is None:
                raise ActionError(ErrorCode.NOT_FOUND, "No such callback.")
            new_status = CallbackStatus(status)
            if booking.status is not CallbackStatus.BOOKED or new_status is CallbackStatus.BOOKED:
                raise ActionError(ErrorCode.INVALID_ARGUMENT, "Only a booked callback can be marked done or cancelled.")
            new = booking.model_copy(update={"status": new_status})
            self.repo.put(new)
            return new
        return self._audited("set_callback_status", principal, {"booking_id": booking_id, "status": status}, run)

    # -- audit -----------------------------------------------------------------------------------

    def audit_search(self, principal: Principal, **filters: Any) -> AuditPage:
        clean = {k: v for k, v in filters.items() if v not in (None, "")}

        def run() -> AuditPage:
            self._authorize("audit_search", principal)
            bad = self.audit.verify(principal.firm_id)
            return AuditPage(events=self.audit.search(principal.firm_id, **clean), chain_ok=bad is None, first_bad_seq=bad)
        return self._audited("audit_search", principal, clean, run,
                             lambda r: {"count": len(r.events), "chain_ok": r.chain_ok})
