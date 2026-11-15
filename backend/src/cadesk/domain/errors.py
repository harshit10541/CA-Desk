"""Errors every door returns in the same shape. Messages are short enough to be spoken."""

from __future__ import annotations

import enum


class ErrorCode(str, enum.Enum):
    NOT_FOUND = "NOT_FOUND"
    FORBIDDEN = "FORBIDDEN"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    CONFIRMATION_REJECTED = "CONFIRMATION_REJECTED"


class RejectReason(str, enum.Enum):
    """Why commit_promise refused. Each maps to one check in guard.check_commit."""

    WRONG_CALL = "WRONG_CALL"
    ALREADY_USED = "ALREADY_USED"
    PROMISE_NOT_PROPOSED = "PROMISE_NOT_PROPOSED"
    EXPIRED = "EXPIRED"
    BINDING_CHANGED = "BINDING_CHANGED"
    NO_READBACK = "NO_READBACK"
    READBACK_BEFORE_PROPOSAL = "READBACK_BEFORE_PROPOSAL"
    READBACK_MISSING_DATE = "READBACK_MISSING_DATE"
    NO_AFFIRMATION = "NO_AFFIRMATION"
    NOT_NEXT_TURN = "NOT_NEXT_TURN"
    CLIENT_SAID_NO = "CLIENT_SAID_NO"
    CLIENT_UNCLEAR = "CLIENT_UNCLEAR"


REJECT_MESSAGES: dict[RejectReason, str] = {
    RejectReason.WRONG_CALL: "That confirmation belongs to a different call.",
    RejectReason.ALREADY_USED: "That confirmation has already been used.",
    RejectReason.PROMISE_NOT_PROPOSED: "There is no open promise to confirm.",
    RejectReason.EXPIRED: "The confirmation timed out. Please read the date back again.",
    RejectReason.BINDING_CHANGED: "The details changed after the read-back. Please propose again.",
    RejectReason.NO_READBACK: "The date has not been read back to the client yet.",
    RejectReason.READBACK_BEFORE_PROPOSAL: "Read the date back again; the earlier read-back does not count.",
    RejectReason.READBACK_MISSING_DATE: "The read-back did not include the date. Please read it back with the date.",
    RejectReason.NO_AFFIRMATION: "The client has not answered the read-back yet.",
    RejectReason.NOT_NEXT_TURN: "The client's answer must come straight after the read-back. Please ask again.",
    RejectReason.CLIENT_SAID_NO: "The client did not confirm, so nothing was recorded.",
    RejectReason.CLIENT_UNCLEAR: "The client's answer was unclear. Please ask again.",
}


class ActionError(Exception):
    def __init__(self, code: ErrorCode, message: str, reason: RejectReason | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.reason = reason

    def to_dict(self) -> dict[str, str]:
        out = {"code": self.code.value, "message": self.message}
        if self.reason is not None:
            out["reason"] = self.reason.value
        return out

    @classmethod
    def rejected(cls, reason: RejectReason) -> "ActionError":
        return cls(ErrorCode.CONFIRMATION_REJECTED, REJECT_MESSAGES[reason], reason)
