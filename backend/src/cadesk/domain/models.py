"""Domain records. All are immutable: a change is a new copy (model_copy(update=...))."""

from __future__ import annotations

import enum
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DocType(str, enum.Enum):
    FORM_16 = "FORM_16"
    GST_DATA = "GST_DATA"
    BANK_STATEMENT = "BANK_STATEMENT"
    OTHER = "OTHER"


DOC_LABELS: dict[DocType, str] = {
    DocType.FORM_16: "Form 16",
    DocType.GST_DATA: "GST data",
    DocType.BANK_STATEMENT: "bank statement",
    DocType.OTHER: "document",
}


class RequirementStatus(str, enum.Enum):
    PENDING = "PENDING"
    RECEIVED = "RECEIVED"
    NOT_REQUIRED = "NOT_REQUIRED"


class DocumentRequirement(_Record):
    """One row of the firm's tracker: a document the firm needs from a client."""

    id: str
    firm_id: str
    client_id: str
    doc_type: DocType
    period: str  # e.g. "FY 2025-26" or "Oct 2026"
    due_date: date
    status: RequirementStatus


class PromiseState(str, enum.Enum):
    PROPOSED = "PROPOSED"
    CONFIRMED = "CONFIRMED"
    VOID = "VOID"
    FULFILLED = "FULFILLED"
    BROKEN = "BROKEN"


class Promise(_Record):
    """A client's promise to send a document by a date."""

    id: str
    firm_id: str
    client_id: str
    requirement_id: str
    promised_date: date
    state: PromiseState
    call_id: str
    created_at: datetime
    confirmed_at: datetime | None = None


class Confirmation(_Record):
    """Single-use ticket between propose_promise and commit_promise.

    binding_hash pins the exact client, document, date and call that the
    client is being asked to confirm. issued_after_seq is the last transcript
    turn that existed when the ticket was issued, so a read-back spoken before
    the proposal can never count.
    """

    id: str
    firm_id: str
    client_id: str
    call_id: str
    promise_id: str
    binding_hash: str
    issued_after_seq: int
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    readback_turn_id: str | None = None
    affirm_turn_id: str | None = None


class Speaker(str, enum.Enum):
    CLIENT = "CLIENT"
    AGENT = "AGENT"


class TurnLabel(str, enum.Enum):
    """The gateway's classification of a client turn. Never set by the voice model."""

    YES = "YES"
    NO = "NO"
    UNCLEAR = "UNCLEAR"


class TranscriptTurn(_Record):
    """One turn of a call, written only by the voice gateway."""

    id: str
    firm_id: str
    call_id: str
    seq: int
    speaker: Speaker
    text: str
    label: TurnLabel | None = None
    at: datetime


# --- firm, people and calls ---------------------------------------------------


class Client(_Record):
    """A client of the firm, mirrored from the tracker's Clients tab."""

    id: str
    firm_id: str
    name: str
    phone: str
    email: str
    language: str = "hi"  # "hi" or "en"


class StaffRole(str, enum.Enum):
    STAFF = "STAFF"
    APPROVER = "APPROVER"
    PARTNER = "PARTNER"


class StaffUser(_Record):
    id: str
    firm_id: str
    name: str
    email: str
    role: StaffRole
    password_hash: str


class CallStatus(str, enum.Enum):
    LINK_SENT = "LINK_SENT"
    LIVE = "LIVE"
    ENDED = "ENDED"


class Call(_Record):
    """One conversation between the voice agent and a client."""

    id: str
    firm_id: str
    client_id: str
    status: CallStatus
    created_at: datetime
    created_by: str
    started_at: datetime | None = None
    ended_at: datetime | None = None


# --- voice tools (task 5) ------------------------------------------------------


class UploadLink(_Record):
    id: str
    firm_id: str
    client_id: str
    requirement_id: str
    call_id: str | None
    url: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    file_name: str | None = None


class CallbackStatus(str, enum.Enum):
    BOOKED = "BOOKED"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class CallbackBooking(_Record):
    id: str
    firm_id: str
    client_id: str
    call_id: str | None
    slot_start: datetime
    slot_end: datetime
    status: CallbackStatus
    calendar_event_id: str
    created_at: datetime


class EscalationReason(str, enum.Enum):
    TAX_ADVICE = "TAX_ADVICE"
    DISPUTE = "DISPUTE"
    WRONG_DATA = "WRONG_DATA"
    UPSET_CLIENT = "UPSET_CLIENT"
    OTHER = "OTHER"


class EscalationStatus(str, enum.Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class Escalation(_Record):
    id: str
    firm_id: str
    client_id: str
    call_id: str | None
    reason: EscalationReason
    summary: str
    status: EscalationStatus
    created_at: datetime
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    resolution_note: str | None = None


# --- weekly sweep and email (task 8) -------------------------------------------


class DraftStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class Draft(_Record):
    """A reminder email the sweep proposes. Nothing is sent until an approver approves it."""

    id: str
    firm_id: str
    client_id: str
    sweep_id: str
    to_email: str
    subject: str
    body: str
    requirement_ids: list[str]
    status: DraftStatus
    created_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None


class OutboxStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    SENT = "SENT"
    FAILED = "FAILED"


class OutboxEmail(_Record):
    id: str
    firm_id: str
    draft_id: str | None  # None only for transactional mail (upload links) sent during a call
    to_email: str
    subject: str
    body: str
    status: OutboxStatus
    created_at: datetime
    attempts: int = 0
    sent_at: datetime | None = None
    last_error: str | None = None


class SweepRun(_Record):
    id: str
    firm_id: str
    started_at: datetime
    started_by: str
    drafts_created: int
    promises_fulfilled: int
    promises_broken: int
