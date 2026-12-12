"""The gateway: sits between the client, the voice brain and the action server.

What it owns, and the model never touches:
- the transcript: every agent line and client line is recorded through
  CallActions.record_turn, with the gateway's own yes/no/unclear label;
- the read-back: after a successful propose_promise the gateway itself says
  the server's readback_text, word for word, and ends the model's turn;
- the evidence: when the model calls commit_promise(confirmation_id), the
  gateway attaches CommitEvidence from its transcript (the last agent turn
  and the client's answer). guard.check_commit re-checks it against the
  stored turns, so a wrong pick is refused, never trusted.

The brain sees tools by name with model-safe arguments only (see TOOL_SPECS).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from cadesk.actions.calls import CallActions, gateway_principal
from cadesk.actions.promises import PromiseActions
from cadesk.actions.voice_tools import VoiceToolActions
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.guard import CommitEvidence
from cadesk.domain.models import Client, Speaker, TranscriptTurn
from cadesk.domain.principal import Principal

from .classifier import classify_answer

# Tool declarations as the model sees them (Gemini function-declaration format).
# commit_promise takes only confirmation_id: evidence is the gateway's job.
TOOL_SPECS: list[dict[str, Any]] = [
    {"name": "get_pending", "description": "List the documents this client still has to send.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "propose_promise",
     "description": "Propose the date by which the client will send one document. The gateway then reads the date "
                    "back to the client; wait for their answer before committing.",
     "parameters": {"type": "object", "properties": {
         "requirement_id": {"type": "string"},
         "promised_date": {"type": "string", "description": "YYYY-MM-DD"}},
         "required": ["requirement_id", "promised_date"]}},
    {"name": "commit_promise",
     "description": "Record the promise after the client clearly said yes to the read-back.",
     "parameters": {"type": "object", "properties": {"confirmation_id": {"type": "string"}},
                    "required": ["confirmation_id"]}},
    {"name": "send_upload_link", "description": "Email the client a link to upload one document.",
     "parameters": {"type": "object", "properties": {"requirement_id": {"type": "string"}},
                    "required": ["requirement_id"]}},
    {"name": "list_callback_slots", "description": "Free times when a CA can call the client back.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "book_callback", "description": "Book one of the free callback slots.",
     "parameters": {"type": "object", "properties": {"slot_start": {"type": "string", "description": "ISO time from list_callback_slots"}},
                    "required": ["slot_start"]}},
    {"name": "escalate",
     "description": "Hand the conversation to a human CA: tax advice, disputes, wrong data, an upset client, anything you cannot do.",
     "parameters": {"type": "object", "properties": {
         "reason": {"type": "string", "enum": ["TAX_ADVICE", "DISPUTE", "WRONG_DATA", "UPSET_CLIENT", "OTHER"]},
         "summary": {"type": "string"}}, "required": ["reason", "summary"]}},
    {"name": "end_call", "description": "End the call after saying goodbye.",
     "parameters": {"type": "object", "properties": {}}},
]


@dataclass
class ToolEvent:
    tool: str
    args: dict[str, Any]
    ok: bool
    result: dict[str, Any]


@dataclass
class TurnOutput:
    agent: list[str] = field(default_factory=list)
    events: list[ToolEvent] = field(default_factory=list)
    ended: bool = False


class Brain(Protocol):
    def opening(self, ctx: "CallContext") -> None: ...
    def respond(self, ctx: "CallContext", client_text: str) -> None: ...


class CallContext:
    """What a brain can do during one turn: call tools and speak."""

    def __init__(self, gateway: "Gateway", principal: Principal, client: Client, state: dict[str, Any],
                 out: TurnOutput) -> None:
        self.gateway = gateway
        self.principal = principal
        self.client = client
        self.state = state
        self.out = out
        self.turn_over = False  # set after the gateway speaks a read-back

    @property
    def today(self) -> date:
        return self.gateway.today()

    def say(self, text: str) -> None:
        if self.turn_over or self.out.ended or not text.strip():
            return
        self.gateway._record(self.principal, Speaker.AGENT, text)
        self.out.agent.append(text)

    def tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(args or {})
        try:
            result = self.gateway._run_tool(self, name, args)
            event = ToolEvent(name, args, True, result)
        except ActionError as err:
            result = {"error": err.to_dict()}
            event = ToolEvent(name, args, False, result)
        except (ValueError, TypeError, KeyError) as err:
            result = {"error": {"code": "INVALID_ARGUMENT", "message": f"Bad arguments for {name}: {err}"}}
            event = ToolEvent(name, args, False, result)
        self.out.events.append(event)
        return {"ok": event.ok, **result}

    @property
    def last_label(self):
        turns = self.gateway.promises.repo.turns_for_call(self.principal.firm_id, self.principal.call_id)
        return turns[-1].label if turns and turns[-1].speaker is Speaker.CLIENT else None


class Gateway:
    def __init__(self, *, promises: PromiseActions, voice: VoiceToolActions, calls: CallActions,
                 brain: Brain, firm_tz: ZoneInfo = ZoneInfo("Asia/Kolkata")) -> None:
        self.promises, self.voice, self.calls, self.brain, self.tz = promises, voice, calls, brain, firm_tz
        self._states: dict[tuple[str, str], dict[str, Any]] = {}
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()

    def today(self) -> date:
        return self.promises.clock.now().astimezone(self.tz).date()

    # -- transcript --------------------------------------------------------------

    def _record(self, principal: Principal, speaker: Speaker, text: str, label=None) -> TranscriptTurn:
        return self.calls.record_turn(gateway_principal(principal.firm_id, principal.call_id), speaker, text, label)

    def transcript(self, principal: Principal) -> list[TranscriptTurn]:
        return self.promises.repo.turns_for_call(principal.firm_id, principal.call_id)

    # -- evidence ------------------------------------------------------------------

    def evidence_for(self, principal: Principal) -> CommitEvidence:
        """The last agent turn as the read-back, the last client turn as the answer.
        The guard decides whether that pair is good enough; this never fakes one."""
        turns = self.transcript(principal)
        agent = next((t for t in reversed(turns) if t.speaker is Speaker.AGENT), None)
        client = next((t for t in reversed(turns) if t.speaker is Speaker.CLIENT), None)
        return CommitEvidence(readback_turn_id=agent.id if agent else "", affirm_turn_id=client.id if client else "")

    # -- tools ------------------------------------------------------------------------

    def _run_tool(self, ctx: CallContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
        p = ctx.principal
        if name == "get_pending":
            return self.promises.get_pending(p).model_dump(mode="json")
        if name == "propose_promise":
            r = self.promises.propose_promise(p, str(args["requirement_id"]), date.fromisoformat(str(args["promised_date"])))
            ctx.state["open_ticket"] = {"confirmation_id": r.confirmation_id, "date": str(args["promised_date"])}
            ctx.say(r.readback_text)  # the gateway speaks the server's read-back verbatim
            ctx.turn_over = True
            return {"confirmation_id": r.confirmation_id, "readback_spoken": r.readback_text,
                    "note": "The read-back has been said to the client. Wait for their answer."}
        if name == "commit_promise":
            r = self.promises.commit_promise(p, str(args["confirmation_id"]), self.evidence_for(p))
            ctx.state.pop("open_ticket", None)
            return r.model_dump(mode="json")
        if name == "send_upload_link":
            return self.voice.send_upload_link(p, str(args["requirement_id"])).model_dump(mode="json")
        if name == "list_callback_slots":
            return self.voice.list_callback_slots(p).model_dump(mode="json")
        if name == "book_callback":
            return self.voice.book_callback(p, datetime.fromisoformat(str(args["slot_start"]))).model_dump(mode="json")
        if name == "escalate":
            return self.voice.escalate(p, str(args.get("reason", "OTHER")), str(args.get("summary", ""))).model_dump(mode="json")
        if name == "end_call":
            ctx.out.ended = True
            return self.calls.end_call(gateway_principal(p.firm_id, p.call_id))
        raise ValueError(f"unknown tool {name}")

    # -- turns ----------------------------------------------------------------------------

    def _lock(self, key: tuple[str, str]) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _context(self, principal: Principal, out: TurnOutput) -> CallContext:
        client = self.promises.repo.get(Client, principal.firm_id, principal.subject_id)
        if client is None:
            raise ActionError(ErrorCode.NOT_FOUND, "I couldn't find your details.")
        state = self._states.setdefault((principal.firm_id, principal.call_id), {})
        return CallContext(self, principal, client, state, out)

    def start(self, principal: Principal) -> TurnOutput:
        """Called when the client opens the call page. Speaks the opening once."""
        key = (principal.firm_id, principal.call_id)
        with self._lock(key):
            out = TurnOutput()
            if self.transcript(principal):
                return out  # reconnect: the call is already under way
            ctx = self._context(principal, out)
            self.brain.opening(ctx)
            return out

    def hear(self, principal: Principal, text: str) -> TurnOutput:
        key = (principal.firm_id, principal.call_id)
        with self._lock(key):
            out = TurnOutput()
            if not self.calls.call_is_live(principal.firm_id, principal.call_id):
                out.ended = True
                return out
            ctx = self._context(principal, out)
            ticket = ctx.state.get("open_ticket")
            expected = date.fromisoformat(ticket["date"]) if ticket else None
            self._record(principal, Speaker.CLIENT, text, classify_answer(text, expected, self.today()))
            self.brain.respond(ctx, text)
            return out
