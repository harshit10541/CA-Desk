"""Calls and their transcript.

create_call_link: staff start a call by sending the client a signed link.
open_call: the client opens the link; the call goes LIVE and the client gets
  a session token bound to this one call.
record_turn: the voice gateway (a SYSTEM principal) appends a transcript
  turn, with its own yes/no/unclear label. The voice model never writes here.
end_call: the client or the gateway ends the call.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase, new_id
from cadesk.auth.tokens import CLIENT_LINK, TokenSigner
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import Call, CallStatus, Client, Speaker, TranscriptTurn, TurnLabel
from cadesk.domain.principal import Principal, PrincipalKind

STAFF_KINDS = frozenset({PrincipalKind.STAFF, PrincipalKind.APPROVER, PrincipalKind.PARTNER})
GATEWAY = "voice-gateway"


class _R(BaseModel):
    model_config = ConfigDict(frozen=True)


class CallLink(_R):
    call_id: str
    client_id: str
    url: str


class OpenedCall(_R):
    call_id: str
    client_id: str
    client_name: str
    language: str
    session_token: str


def gateway_principal(firm_id: str, call_id: str) -> Principal:
    return Principal(kind=PrincipalKind.SYSTEM, firm_id=firm_id, subject_id=GATEWAY, call_id=call_id)


class CallActions(ActionBase):
    ALLOWED = {
        "create_call_link": STAFF_KINDS,
        "open_call": frozenset({PrincipalKind.CLIENT}),
        "record_turn": frozenset({PrincipalKind.SYSTEM}),
        "end_call": frozenset({PrincipalKind.CLIENT, PrincipalKind.SYSTEM}),
    }

    def __init__(self, repo, audit, clock, *, signer: TokenSigner, public_base_url: str) -> None:
        super().__init__(repo, audit, clock)
        self.signer = signer
        self.public_base_url = public_base_url.rstrip("/")

    def create_call_link(self, principal: Principal, client_id: str) -> CallLink:
        def run() -> CallLink:
            self._authorize("create_call_link", principal)
            if self.repo.get(Client, principal.firm_id, client_id) is None:
                raise ActionError(ErrorCode.NOT_FOUND, "No such client.")
            call = Call(id=new_id("call"), firm_id=principal.firm_id, client_id=client_id,
                        status=CallStatus.LINK_SENT, created_at=self.clock.now(), created_by=principal.subject_id)
            self.repo.put(call)
            token = self.signer.client_link_token(principal.firm_id, client_id, call.id)
            return CallLink(call_id=call.id, client_id=client_id, url=f"{self.public_base_url}/c/{token}")
        return self._audited("create_call_link", principal, {"client_id": client_id}, run)

    def open_call(self, link_token: str) -> OpenedCall:
        principal = self.signer.client_principal(link_token, purpose=CLIENT_LINK)

        def run() -> OpenedCall:
            self._authorize("open_call", principal)
            call = self.repo.get(Call, principal.firm_id, principal.call_id)
            client = self.repo.get(Client, principal.firm_id, principal.subject_id)
            if call is None or client is None or call.client_id != client.id:
                raise ActionError(ErrorCode.NOT_FOUND, "This link is not valid.")
            if call.status is CallStatus.ENDED:
                raise ActionError(ErrorCode.FORBIDDEN, "This call has ended. Please ask the firm for a new link.")
            if call.status is CallStatus.LINK_SENT:
                self.repo.put(call.model_copy(update={"status": CallStatus.LIVE, "started_at": self.clock.now()}))
            token = self.signer.client_session_token(principal.firm_id, client.id, call.id)
            return OpenedCall(call_id=call.id, client_id=client.id, client_name=client.name,
                              language=client.language, session_token=token)
        result = self._audited("open_call", principal, {}, run)
        return result

    def record_turn(self, principal: Principal, speaker: Speaker, text: str, label: TurnLabel | None) -> TranscriptTurn:
        args = {"speaker": speaker.value, "text": text, "label": label.value if label else None}

        def run() -> TranscriptTurn:
            self._authorize("record_turn", principal)
            call = self.repo.get(Call, principal.firm_id, principal.call_id)
            if call is None or call.status is not CallStatus.LIVE:
                raise ActionError(ErrorCode.FORBIDDEN, "The call is not live.")
            if speaker is Speaker.AGENT and label is not None:
                raise ActionError(ErrorCode.INVALID_ARGUMENT, "Only client turns are labelled.")
            turn = TranscriptTurn(
                id=new_id("turn"), firm_id=principal.firm_id, call_id=call.id,
                seq=self.repo.last_seq(principal.firm_id, call.id) + 1,
                speaker=speaker, text=text.strip()[:2000], label=label, at=self.clock.now(),
            )
            self.repo.add_turn(turn)
            return turn
        return self._audited("record_turn", principal, args, run)

    def end_call(self, principal: Principal) -> dict:
        def run() -> dict:
            self._authorize("end_call", principal)
            call = self.repo.get(Call, principal.firm_id, principal.call_id)
            if call is None:
                raise ActionError(ErrorCode.NOT_FOUND, "No such call.")
            if call.status is not CallStatus.ENDED:
                self.repo.put(call.model_copy(update={"status": CallStatus.ENDED, "ended_at": self.clock.now()}))
            return {"call_id": call.id, "status": "ENDED"}
        return self._audited("end_call", principal, {}, run)

    def call_is_live(self, firm_id: str, call_id: str) -> bool:
        call = self.repo.get(Call, firm_id, call_id)
        return call is not None and call.status is CallStatus.LIVE


