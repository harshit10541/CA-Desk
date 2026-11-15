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
