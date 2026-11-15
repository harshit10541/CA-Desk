"""The confirmation guard.

check_commit is a pure function: given the ticket, the promise, the call's
transcript and the evidence the gateway attached, it returns None (commit
allowed) or the first RejectReason that applies. It does no I/O, so every
rule can be tested directly.

Trust model: the voice model only ever supplies a confirmation_id. The
evidence (which turns were the read-back and the answer) is attached by the
voice gateway from its own transcript, and this function re-checks that
evidence against the stored turns instead of believing it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from .errors import RejectReason
from .models import Confirmation, Promise, PromiseState, Speaker, TranscriptTurn, TurnLabel


class CommitEvidence(BaseModel):
    """Turn ids the gateway attaches to commit_promise. Ids only: the guard
    reads the turns themselves from the transcript store."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    readback_turn_id: str
    affirm_turn_id: str


# Reasons after which the promise is voided and the ticket burned. For the
# others the agent may still do it properly (read back again, ask again).
VOIDING_REASONS: frozenset[RejectReason] = frozenset(
    {RejectReason.EXPIRED, RejectReason.CLIENT_SAID_NO, RejectReason.BINDING_CHANGED}
)


def binding_hash(
    *, firm_id: str, client_id: str, call_id: str, promise_id: str, requirement_id: str, promised_date: date
) -> str:
    parts = [firm_id, client_id, call_id, promise_id, requirement_id, promised_date.isoformat()]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def promise_binding_hash(promise: Promise) -> str:
    return binding_hash(
        firm_id=promise.firm_id,
        client_id=promise.client_id,
        call_id=promise.call_id,
        promise_id=promise.id,
        requirement_id=promise.requirement_id,
        promised_date=promise.promised_date,
    )


# --- does a spoken read-back mention the date? ------------------------------

_MONTHS: dict[int, tuple[str, ...]] = {
    1: ("january", "jan", "जनवरी"),
    2: ("february", "feb", "फरवरी"),
    3: ("march", "mar", "मार्च"),
    4: ("april", "apr", "अप्रैल", "अप्रेल"),
    5: ("may", "मई"),
    6: ("june", "jun", "जून"),
    7: ("july", "jul", "जुलाई"),
    8: ("august", "aug", "अगस्त"),
    9: ("september", "sep", "sept", "सितंबर", "सितम्बर"),
    10: ("october", "oct", "अक्टूबर", "अक्तूबर"),
    11: ("november", "nov", "नवंबर", "नवम्बर"),
    12: ("december", "dec", "दिसंबर", "दिसम्बर"),
}
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUKTA = "़"


def _normalise(text: str) -> str:
    return text.lower().translate(_DEVANAGARI_DIGITS).replace(_NUKTA, "")


def mentions_date(text: str, d: date) -> bool:
    """True if the text names this calendar date: the day number plus the
    month (English or Hindi name), or a numeric form like 20/11 or 2026-11-20.

    A weekday alone ("Thursday") is not enough: the point of the read-back
    is that the client hears the exact date that will be recorded.
    """
    t = _normalise(text)
    if d.isoformat() in t:
        return True
    if re.search(rf"(?<!\d)0?{d.day}\s*[/.-]\s*0?{d.month}(?!\d)", t):
        return True
    has_day = re.search(rf"(?<!\d)0?{d.day}(?:st|nd|rd|th)?(?!\d)", t) is not None
    has_month = any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", t) for name in _MONTHS[d.month])
    return has_day and has_month


# --- the guard ---------------------------------------------------------------


def check_commit(
    *,
    confirmation: Confirmation,
    promise: Promise,
    call_turns: Sequence[TranscriptTurn],
    evidence: CommitEvidence,
    now: datetime,
) -> RejectReason | None:
    """Return None if the commit is allowed, else the first failing rule.

    call_turns must be the turns of confirmation.call_id only; a turn id from
    another call is therefore simply "not found".
    """
    # 1. The ticket itself.
    if confirmation.used_at is not None:
        return RejectReason.ALREADY_USED
    if promise.state is not PromiseState.PROPOSED:
        return RejectReason.PROMISE_NOT_PROPOSED
    if now >= confirmation.expires_at:
        return RejectReason.EXPIRED
    if promise_binding_hash(promise) != confirmation.binding_hash:
        return RejectReason.BINDING_CHANGED

    by_id = {t.id: t for t in call_turns}

    # 2. The read-back: an agent turn, spoken after the ticket was issued, naming the date.
    readback = by_id.get(evidence.readback_turn_id)
    if readback is None or readback.speaker is not Speaker.AGENT:
        return RejectReason.NO_READBACK
    if readback.seq <= confirmation.issued_after_seq:
        return RejectReason.READBACK_BEFORE_PROPOSAL
    if not mentions_date(readback.text, promise.promised_date):
        return RejectReason.READBACK_MISSING_DATE

    # 3. The answer: a client turn that comes straight after the read-back.
    affirm = by_id.get(evidence.affirm_turn_id)
    if affirm is None or affirm.speaker is not Speaker.CLIENT:
        return RejectReason.NO_AFFIRMATION
    if affirm.seq <= readback.seq:
        return RejectReason.NO_AFFIRMATION
    if any(readback.seq < t.seq < affirm.seq for t in call_turns):
        # Something was said in between, e.g. the agent asked another
        # question and the "yes" answered that instead.
        return RejectReason.NOT_NEXT_TURN

    # 4. What the gateway's classifier heard.
    if affirm.label is TurnLabel.NO:
        return RejectReason.CLIENT_SAID_NO
    if affirm.label is not TurnLabel.YES:
        return RejectReason.CLIENT_UNCLEAR
    return None
