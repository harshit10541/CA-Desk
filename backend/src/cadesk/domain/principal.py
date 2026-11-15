"""Who is acting. A Principal is built from a verified token, never from model output."""

from __future__ import annotations

import enum

from pydantic import BaseModel, ConfigDict, model_validator


class PrincipalKind(str, enum.Enum):
    CLIENT = "CLIENT"
    STAFF = "STAFF"
    APPROVER = "APPROVER"
    PARTNER = "PARTNER"
    SYSTEM = "SYSTEM"


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: PrincipalKind
    firm_id: str
    subject_id: str  # client id, staff user id, or service name
    call_id: str | None = None  # set for clients: the live call their session belongs to

    @model_validator(mode="after")
    def _client_needs_call(self) -> "Principal":
        if self.kind is PrincipalKind.CLIENT and not self.call_id:
            raise ValueError("a client principal must be bound to a call")
        return self

    @classmethod
    def client(cls, firm_id: str, client_id: str, call_id: str) -> "Principal":
        return cls(kind=PrincipalKind.CLIENT, firm_id=firm_id, subject_id=client_id, call_id=call_id)
