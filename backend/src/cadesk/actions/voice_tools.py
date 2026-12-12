"""The voice agent's other tools (task 5): send_upload_link, list_callback_slots,
book_callback, escalate. Plus receive_upload, called by the upload page.

Like the promise tools these act for the client principal of the live call,
built by the door from a verified token, never from model output.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase, new_id
from cadesk.actions.outbox import dispatch
from cadesk.adapters.calendar import Calendar
from cadesk.adapters.mail import Mailer
from cadesk.adapters.storage import Storage
from cadesk.auth.tokens import UPLOAD, TokenSigner
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import (
    DOC_LABELS,
    CallbackBooking,
    CallbackStatus,
    Client,
    DocumentRequirement,
    Escalation,
    EscalationReason,
    EscalationStatus,
    OutboxEmail,
    OutboxStatus,
    RequirementStatus,
    UploadLink,
)
from cadesk.domain.principal import Principal, PrincipalKind

CLIENT_ONLY = frozenset({PrincipalKind.CLIENT})
SLOT = timedelta(minutes=30)
DAY_START, DAY_END, LUNCH = time(10, 0), time(17, 0), (time(13, 0), time(14, 0))
MAX_SLOTS = 6
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


class _R(BaseModel):
    model_config = ConfigDict(frozen=True)


class UploadLinkResult(_R):
    sent_to: str
    expires_at: datetime
    doc_label: str


class Slot(_R):
    start: datetime
    end: datetime
    label: str


class SlotsResult(_R):
    slots: list[Slot]


class BookingResult(_R):
    booking_id: str
    start: datetime
    label: str


class EscalationResult(_R):
    escalation_id: str
    message: str


class UploadResult(_R):
    requirement_id: str
    doc_label: str
    file_name: str


def mask_email(email: str) -> str:
    user, _, domain = email.partition("@")
    return f"{user[:1]}***@{domain}" if domain else "***"


def slot_label(start: datetime, tz: ZoneInfo) -> str:
    local = start.astimezone(tz)
    return f"{local:%A} {local.day} {local:%B}, {local:%I:%M %p}".replace(" 0", " ")


class VoiceToolActions(ActionBase):
    ALLOWED = {
        "send_upload_link": CLIENT_ONLY,
        "list_callback_slots": CLIENT_ONLY,
        "book_callback": CLIENT_ONLY,
        "escalate": CLIENT_ONLY,
        "receive_upload": CLIENT_ONLY,
    }

    def __init__(self, repo, audit, clock, *, signer: TokenSigner, storage: Storage, mailer: Mailer,
                 calendar: Calendar, firm_name: str, firm_tz: ZoneInfo = ZoneInfo("Asia/Kolkata"),
                 upload_ttl: timedelta = timedelta(days=7)) -> None:
        super().__init__(repo, audit, clock)
        self.signer, self.storage, self.mailer, self.calendar = signer, storage, mailer, calendar
        self.firm_name, self.tz, self.upload_ttl = firm_name, firm_tz, upload_ttl

    # -- helpers ------------------------------------------------------------------

    def _pending_requirement(self, principal: Principal, requirement_id: str) -> DocumentRequirement:
        req = self.repo.get_requirement(principal.firm_id, requirement_id)
        if req is None or req.client_id != principal.subject_id:
            raise ActionError(ErrorCode.NOT_FOUND, "I couldn't find that document for you.")
        if req.status is not RequirementStatus.PENDING:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "That document is not pending.")
        return req

    def _client(self, principal: Principal) -> Client:
        client = self.repo.get(Client, principal.firm_id, principal.subject_id)
        if client is None:
            raise ActionError(ErrorCode.NOT_FOUND, "I couldn't find your details.")
        return client

    # -- send_upload_link -----------------------------------------------------------

    def send_upload_link(self, principal: Principal, requirement_id: str) -> UploadLinkResult:
        return self._audited("send_upload_link", principal, {"requirement_id": requirement_id},
                             lambda: self._send_upload_link(principal, requirement_id))

    def _send_upload_link(self, principal: Principal, requirement_id: str) -> UploadLinkResult:
        self._authorize("send_upload_link", principal)
        req = self._pending_requirement(principal, requirement_id)
        client = self._client(principal)
        if not client.email:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "We don't have an email address for you. I'll ask the team to call.")
        now = self.clock.now()
        link_id = new_id("upl")
        token = self.signer.sign(UPLOAD, {"f": principal.firm_id, "l": link_id})
        url = self.storage.upload_url(token)
        label = DOC_LABELS[req.doc_type]
        self.repo.put(UploadLink(id=link_id, firm_id=principal.firm_id, client_id=client.id,
                                 requirement_id=req.id, call_id=principal.call_id, url=url,
                                 created_at=now, expires_at=now + self.upload_ttl))
        outbox_id = new_id("out")
        self.repo.put(OutboxEmail(
            id=outbox_id, firm_id=principal.firm_id, draft_id=None, to_email=client.email,
            subject=f"Upload your {label} for {req.period} - {self.firm_name}",
            body=(f"Dear {client.name},\n\nAs discussed on the call, please upload your {label} "
                  f"for {req.period} here:\n\n{url}\n\nThe link works for {self.upload_ttl.days} days.\n\n"
                  f"Regards,\n{self.firm_name}"),
            status=OutboxStatus.QUEUED, created_at=now,
        ))
        dispatch(self.repo, self.mailer, principal.firm_id, now, only_id=outbox_id)
        return UploadLinkResult(sent_to=mask_email(client.email), expires_at=now + self.upload_ttl, doc_label=label)

    # -- callbacks --------------------------------------------------------------------

    def _free_slots(self, firm_id: str, now: datetime) -> list[Slot]:
        earliest = now + timedelta(hours=2)
        day = earliest.astimezone(self.tz).date()
        horizon_days, slots = 0, []
        window_end = datetime.combine(day + timedelta(days=10), DAY_END, self.tz)
        busy = self.calendar.busy(earliest, window_end)
        booked = [(b.slot_start, b.slot_end) for b in self.repo.list(CallbackBooking, firm_id, status=CallbackStatus.BOOKED)]
        while len(slots) < MAX_SLOTS and horizon_days < 10:
            if day.weekday() < 5:  # Monday to Friday
                start = datetime.combine(day, DAY_START, self.tz)
                while start + SLOT <= datetime.combine(day, DAY_END, self.tz) and len(slots) < MAX_SLOTS:
                    end = start + SLOT
                    in_lunch = LUNCH[0] <= start.time() < LUNCH[1]
                    clash = any(b.start < end and b.end > start for b in busy) or any(s < end and e > start for s, e in booked)
                    if start >= earliest and not in_lunch and not clash:
                        slots.append(Slot(start=start, end=end, label=slot_label(start, self.tz)))
                    start = end
            day += timedelta(days=1)
            horizon_days += 1
        return slots

    def list_callback_slots(self, principal: Principal) -> SlotsResult:
        def run() -> SlotsResult:
            self._authorize("list_callback_slots", principal)
            return SlotsResult(slots=self._free_slots(principal.firm_id, self.clock.now()))
        return self._audited("list_callback_slots", principal, {}, run)

    def book_callback(self, principal: Principal, slot_start: datetime) -> BookingResult:
        return self._audited("book_callback", principal, {"slot_start": slot_start.isoformat()},
                             lambda: self._book(principal, slot_start))

    def _book(self, principal: Principal, slot_start: datetime) -> BookingResult:
        self._authorize("book_callback", principal)
        if slot_start.tzinfo is None:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "That time needs a timezone.")
        offered = {s.start: s for s in self._free_slots(principal.firm_id, self.clock.now())}
        slot = offered.get(slot_start.astimezone(self.tz))
        if slot is None:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "That time is not free. Let me read the free times again.")
        client = self._client(principal)
        event_id = self.calendar.create_event(
            summary=f"Callback: {client.name}",
            description=f"Client {client.name} ({client.phone}) asked for a call back. Call id {principal.call_id}.",
            start=slot.start, end=slot.end,
        )
        booking = CallbackBooking(id=new_id("cb"), firm_id=principal.firm_id, client_id=client.id,
                                  call_id=principal.call_id, slot_start=slot.start, slot_end=slot.end,
                                  status=CallbackStatus.BOOKED, calendar_event_id=event_id, created_at=self.clock.now())
        self.repo.put(booking)
        return BookingResult(booking_id=booking.id, start=slot.start, label=slot.label)

    # -- escalate ------------------------------------------------------------------------

    def escalate(self, principal: Principal, reason: str, summary: str) -> EscalationResult:
        return self._audited("escalate", principal, {"reason": reason, "summary": summary},
                             lambda: self._escalate(principal, reason, summary))

    def _escalate(self, principal: Principal, reason: str, summary: str) -> EscalationResult:
        self._authorize("escalate", principal)
        try:
            why = EscalationReason(reason)
        except ValueError:
            why = EscalationReason.OTHER
        summary = summary.strip()[:1000] or "Client asked to speak to a CA."
        esc = Escalation(id=new_id("esc"), firm_id=principal.firm_id, client_id=principal.subject_id,
                         call_id=principal.call_id, reason=why, summary=summary,
                         status=EscalationStatus.OPEN, created_at=self.clock.now())
        self.repo.put(esc)
        return EscalationResult(escalation_id=esc.id, message="I've passed this to a CA at the firm. They will get back to you.")

    # -- uploads ---------------------------------------------------------------------------

    def upload_link_for(self, token: str) -> tuple[Principal, UploadLink, DocumentRequirement]:
        """Resolve an upload token to the client principal it acts for."""
        p = self.signer.verify(UPLOAD, token)
        link = self.repo.get(UploadLink, p["f"], p["l"])
        if link is None:
            raise ActionError(ErrorCode.NOT_FOUND, "This upload link is not valid.")
        principal = Principal.client(link.firm_id, link.client_id, link.call_id or f"upload:{link.id}")
        req = self.repo.get_requirement(link.firm_id, link.requirement_id)
        if req is None:
            raise ActionError(ErrorCode.NOT_FOUND, "This document is no longer on the tracker.")
        return principal, link, req

    def receive_upload(self, token: str, file_name: str, data: bytes) -> UploadResult:
        principal, link, req = self.upload_link_for(token)
        args = {"upload_link_id": link.id, "file_name": file_name, "bytes": len(data)}
        return self._audited("receive_upload", principal, args, lambda: self._receive(principal, link, req, file_name, data))

    def _receive(self, principal, link: UploadLink, req: DocumentRequirement, file_name: str, data: bytes) -> UploadResult:
        self._authorize("receive_upload", principal)
        now = self.clock.now()
        if link.used_at is not None:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "This link has already been used.")
        if now >= link.expires_at:
            raise ActionError(ErrorCode.FORBIDDEN, "This link has expired.")
        if not data:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "The file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ActionError(ErrorCode.INVALID_ARGUMENT, "The file is larger than 15 MB.")
        stored = self.storage.save(link.firm_id, link.id, file_name, data)
        self.repo.put(link.model_copy(update={"used_at": now, "file_name": stored}))
        if req.status is RequirementStatus.PENDING:
            # Mark it in the mirror so the agent stops asking; staff confirm it in the tracker.
            self.repo.put(req.model_copy(update={"status": RequirementStatus.RECEIVED}))
        return UploadResult(requirement_id=req.id, doc_label=DOC_LABELS[req.doc_type], file_name=file_name)
