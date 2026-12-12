"""Weekly sweep, reminder drafts, approvals and the outbox (task 8).

The sweep only ever writes DRAFTS. An email reaches the outbox in exactly
one way: an APPROVER (or partner) approves a draft. The outbox sends only
approved drafts (see actions/outbox.py), so nothing goes out unapproved.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase, new_id
from cadesk.actions.outbox import dispatch
from cadesk.actions.tracker import settle_received
from cadesk.adapters.mail import Mailer
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import (
    DOC_LABELS,
    Client,
    DocumentRequirement,
    Draft,
    DraftStatus,
    OutboxEmail,
    OutboxStatus,
    Promise,
    PromiseState,
    RequirementStatus,
    SweepRun,
)
from cadesk.domain.principal import Principal, PrincipalKind

READERS = frozenset({PrincipalKind.STAFF, PrincipalKind.APPROVER, PrincipalKind.PARTNER})
APPROVERS = frozenset({PrincipalKind.APPROVER, PrincipalKind.PARTNER})
REMIND_WITHIN = timedelta(days=14)


class _R(BaseModel):
    model_config = ConfigDict(frozen=True)


class SweepResult(_R):
    sweep_id: str
    drafts_created: int
    promises_fulfilled: int
    promises_broken: int


class DraftList(_R):
    drafts: list[Draft]


class OutboxList(_R):
    emails: list[OutboxEmail]


def _fmt(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def reminder_text(client: Client, firm_name: str, reqs: list[DocumentRequirement], broken: set[str],
                  today: date) -> tuple[str, str]:
    lines = []
    for r in sorted(reqs, key=lambda r: r.due_date):
        note = " (overdue)" if r.due_date < today else ""
        if r.id in broken:
            note += " - you had planned to send this earlier"
        lines.append(f"  - {DOC_LABELS[r.doc_type]} for {r.period}, due {_fmt(r.due_date)}{note}")
    subject = f"Documents pending with {firm_name}"
    body = (f"Dear {client.name},\n\nA gentle reminder that we are still waiting for:\n\n" + "\n".join(lines)
            + "\n\nPlease send them at your earliest, or reply to this email if you need help.\n\n"
            f"Regards,\n{firm_name}")
    return subject, body


class SweepActions(ActionBase):
    ALLOWED = {
        "run_sweep": APPROVERS | {PrincipalKind.SYSTEM},
        "list_drafts": READERS,
        "edit_draft": READERS,
        "approve_draft": APPROVERS,
        "reject_draft": APPROVERS,
        "dispatch_outbox": APPROVERS | {PrincipalKind.SYSTEM},
        "list_outbox": READERS,
    }

    def __init__(self, repo, audit, clock, *, mailer: Mailer, firm_name: str,
                 firm_tz: ZoneInfo = ZoneInfo("Asia/Kolkata")) -> None:
        super().__init__(repo, audit, clock)
        self.mailer, self.firm_name, self.tz = mailer, firm_name, firm_tz

    def _today(self) -> date:
        return self.clock.now().astimezone(self.tz).date()

    # -- the sweep -------------------------------------------------------------------

    def run_sweep(self, principal: Principal) -> SweepResult:
        return self._audited("run_sweep", principal, {}, lambda: self._sweep(principal))

    def _sweep(self, principal: Principal) -> SweepResult:
        self._authorize("run_sweep", principal)
        firm, now, today = principal.firm_id, self.clock.now(), self._today()
        fulfilled = settle_received(self.repo, firm, now)

        broken_ids: set[str] = set()
        promised_ok: set[str] = set()  # requirements with a live promise for today or later
        for p in self.repo.list(Promise, firm, state=PromiseState.CONFIRMED):
            if p.promised_date < today:
                self.repo.save_promise(p.model_copy(update={"state": PromiseState.BROKEN}))
                broken_ids.add(p.requirement_id)
            else:
                promised_ok.add(p.requirement_id)

        sweep_id = new_id("swp")
        undecided = {d.client_id for d in self.repo.list(Draft, firm, status=DraftStatus.DRAFT)}
        created = 0
        for client in sorted(self.repo.list(Client, firm), key=lambda c: c.id):
            if client.id in undecided or not client.email:
                continue
            due = [r for r in self.repo.list_requirements(firm, client.id)
                   if r.status is RequirementStatus.PENDING
                   and r.id not in promised_ok
                   and r.due_date <= today + REMIND_WITHIN]
            if not due:
                continue
            subject, body = reminder_text(client, self.firm_name, due, broken_ids, today)
            self.repo.put(Draft(id=new_id("drf"), firm_id=firm, client_id=client.id, sweep_id=sweep_id,
                                to_email=client.email, subject=subject, body=body,
                                requirement_ids=sorted(r.id for r in due), status=DraftStatus.DRAFT, created_at=now))
            created += 1
        self.repo.put(SweepRun(id=sweep_id, firm_id=firm, started_at=now, started_by=principal.subject_id,
                               drafts_created=created, promises_fulfilled=fulfilled, promises_broken=len(broken_ids)))
        return SweepResult(sweep_id=sweep_id, drafts_created=created, promises_fulfilled=fulfilled,
                           promises_broken=len(broken_ids))

    # -- drafts -------------------------------------------------------------------------

    def list_drafts(self, principal: Principal, status: str | None = None) -> DraftList:
        def run() -> DraftList:
            self._authorize("list_drafts", principal)
            filt = {"status": DraftStatus(status)} if status else {}
            drafts = sorted(self.repo.list(Draft, principal.firm_id, **filt), key=lambda d: d.created_at, reverse=True)
            return DraftList(drafts=drafts)
        return self._audited("list_drafts", principal, {"status": status}, run, lambda r: {"count": len(r.drafts)})

    def _open_draft(self, principal: Principal, draft_id: str) -> Draft:
        draft = self.repo.get(Draft, principal.firm_id, draft_id)
        if draft is None:
            raise ActionError(ErrorCode.NOT_FOUND, "No such draft.")
        if draft.status is not DraftStatus.DRAFT:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, f"This draft is already {draft.status.value.lower()}.")
        return draft

    def edit_draft(self, principal: Principal, draft_id: str, subject: str, body: str) -> Draft:
        def run() -> Draft:
            self._authorize("edit_draft", principal)
            draft = self._open_draft(principal, draft_id)
            if not subject.strip() or not body.strip():
                raise ActionError(ErrorCode.INVALID_ARGUMENT, "Subject and body are required.")
            new = draft.model_copy(update={"subject": subject.strip()[:200], "body": body.strip()[:10000]})
            self.repo.put(new)
            return new
        return self._audited("edit_draft", principal, {"draft_id": draft_id, "subject": subject}, run)

    def approve_draft(self, principal: Principal, draft_id: str) -> Draft:
        def run() -> Draft:
            self._authorize("approve_draft", principal)
            draft = self._open_draft(principal, draft_id)
            now = self.clock.now()
            approved = draft.model_copy(update={"status": DraftStatus.APPROVED, "decided_by": principal.subject_id,
                                                "decided_at": now})
            self.repo.put(approved)
            out_id = new_id("out")
            self.repo.put(OutboxEmail(id=out_id, firm_id=draft.firm_id, draft_id=draft.id, to_email=draft.to_email,
                                      subject=draft.subject, body=draft.body, status=OutboxStatus.QUEUED, created_at=now))
            dispatch(self.repo, self.mailer, draft.firm_id, now, only_id=out_id)
            return approved
        return self._audited("approve_draft", principal, {"draft_id": draft_id}, run)

    def reject_draft(self, principal: Principal, draft_id: str) -> Draft:
        def run() -> Draft:
            self._authorize("reject_draft", principal)
            draft = self._open_draft(principal, draft_id)
            rejected = draft.model_copy(update={"status": DraftStatus.REJECTED, "decided_by": principal.subject_id,
                                                "decided_at": self.clock.now()})
            self.repo.put(rejected)
            return rejected
        return self._audited("reject_draft", principal, {"draft_id": draft_id}, run)

    # -- outbox ---------------------------------------------------------------------------

    def dispatch_outbox(self, principal: Principal) -> dict:
        def run() -> dict:
            self._authorize("dispatch_outbox", principal)
            return dispatch(self.repo, self.mailer, principal.firm_id, self.clock.now())
        return self._audited("dispatch_outbox", principal, {}, run)

    def list_outbox(self, principal: Principal) -> OutboxList:
        def run() -> OutboxList:
            self._authorize("list_outbox", principal)
            emails = sorted(self.repo.list(OutboxEmail, principal.firm_id), key=lambda e: e.created_at, reverse=True)
            return OutboxList(emails=emails)
        return self._audited("list_outbox", principal, {}, run, lambda r: {"count": len(r.emails)})


def is_due(now: datetime, last: datetime | None, every: timedelta = timedelta(days=7)) -> bool:
    return last is None or now - last >= every
