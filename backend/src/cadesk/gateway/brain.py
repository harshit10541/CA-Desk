"""Voice brains. A brain decides what to say and which tool to call; the
gateway records everything and the action server decides what is allowed.

RulesBrain: a small deterministic dialogue for demos and as the fallback
  when the LLM is unavailable. English and Hinglish.
GeminiBrain: Gemini with function calling over TOOL_SPECS.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any

from cadesk.adapters.llm import GeminiClient, LlmError
from cadesk.domain.models import TurnLabel

from .core import TOOL_SPECS, CallContext
from .dates import parse_date_phrase

log = logging.getLogger("cadesk.gateway")

_ESCALATE = {
    "TAX_ADVICE": ("tax advice", "deduction", "refund", "notice", "regime", "save tax", "kitna tax", "section 80"),
    "DISPUTE": ("fee", "fees", "bill", "complaint", "shikayat"),
    "WRONG_DATA": ("already sent", "already given", "bhej diya", "de diya", "pehle hi", "wrong document", "galat document"),
    "UPSET_CLIENT": ("angry", "irritated", "pareshan", "stop calling", "mat karo call", "harass"),
    "OTHER": ("talk to ca", "speak to ca", "human", "real person", "sir se baat", "ca se baat", "manager"),
}
_CALLBACK = ("call back", "callback", "call me later", "baad mein", "baad me call", "call later", "phone karna")
_LINK = ("link", "upload", "email me", "mail me", "mail kar", "bhej do link")
_BYE = ("bye", "that's all", "thats all", "nothing else", "bas", "dhanyavad", "thank you, bye", "alvida")
# Checked third, second, first: "the second one" must not match a bare "one".
_ORDINALS = {2: ("third", "3", "teesra", "tisra", "three", "last"), 1: ("second", "2", "doosra", "dusra", "two"),
             0: ("first", "1", "pehla", "pehle wala")}


def _has(text: str, phrases) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text) for p in phrases)


def _fmt(d: date) -> str:
    return f"{d:%A}, {d.day} {d:%B}"


class RulesBrain:
    def opening(self, ctx: CallContext) -> None:
        r = ctx.tool("get_pending")
        greet = f"Namaste {ctx.client.name.split()[0]} ji, this is the CA Desk assistant calling for your CA firm."
        if not r["ok"]:
            ctx.say(f"{greet} I can't check your documents right now, so a CA from the firm will call you back. Thank you!")
            ctx.tool("end_call")
            return
        ctx.state["items"] = r["items"]
        ctx.state["idx"] = 0
        if not r["items"]:
            ctx.say(f"{greet} Good news: nothing is pending from you right now. Thank you, goodbye!")
            ctx.tool("end_call")
            return
        names = "; ".join(f"your {i['doc_label']} for {i['period']}, due {_fmt(date.fromisoformat(i['due_date']))}"
                          for i in r["items"])
        ctx.say(f"{greet} We are still waiting for {len(r['items'])} document(s): {names}.")
        self._ask_date(ctx)

    # -- helpers -------------------------------------------------------------------------

    def _current(self, ctx: CallContext) -> dict[str, Any] | None:
        items, idx = ctx.state.get("items", []), ctx.state.get("idx", 0)
        return items[idx] if idx < len(items) else None

    def _ask_date(self, ctx: CallContext) -> None:
        item = self._current(ctx)
        ctx.state["mode"] = "ask_date"
        ctx.say(f"By when can you send your {item['doc_label']} for {item['period']}? "
                f"You can say a date, or ask me to email you an upload link.")

    def _next_item(self, ctx: CallContext) -> None:
        ctx.state["idx"] = ctx.state.get("idx", 0) + 1
        if self._current(ctx) is None:
            ctx.say(f"That's everything for now. Thank you, {ctx.client.name.split()[0]} ji. Goodbye!")
            ctx.tool("end_call")
        else:
            self._ask_date(ctx)

    def _propose(self, ctx: CallContext, when: date) -> None:
        item = self._current(ctx)
        r = ctx.tool("propose_promise", {"requirement_id": item["requirement_id"], "promised_date": when.isoformat()})
        if r["ok"]:
            ctx.state["mode"] = "confirm"  # the gateway has already read the date back
        else:
            ctx.say(r["error"]["message"] + " Which date works for you?")

    # -- the turn --------------------------------------------------------------------------

    def respond(self, ctx: CallContext, client_text: str) -> None:
        text = client_text.lower()
        mode = ctx.state.get("mode")
        item = self._current(ctx)

        for reason, words in _ESCALATE.items():
            if _has(text, words):
                r = ctx.tool("escalate", {"reason": reason, "summary": client_text})
                ctx.say(r["message"] if r["ok"] else "I'll ask a CA to call you.")
                ctx.say("Would you like a call back at a fixed time? Say 'call back', or 'bye' to finish.")
                ctx.state["mode"] = "after_escalation"
                return
        if _has(text, _BYE) and mode != "confirm":
            ctx.say(f"Thank you, {ctx.client.name.split()[0]} ji. Goodbye!")
            ctx.tool("end_call")
            return
        if _has(text, _CALLBACK):
            r = ctx.tool("list_callback_slots")
            slots = r.get("slots", [])[:3] if r["ok"] else []
            if not slots:
                ctx.say("I couldn't find a free time this week. I'll ask a CA to call you.")
                ctx.tool("escalate", {"reason": "OTHER", "summary": "Asked for a callback; no free slots."})
                return
            ctx.state["slots"], ctx.state["mode"] = slots, "pick_slot"
            ctx.say("A CA can call you at: " + "; or ".join(f"{n + 1}) {s['label']}" for n, s in enumerate(slots))
                    + ". Which one suits you?")
            return
        if mode == "pick_slot":
            for n, words in _ORDINALS.items():
                if n < len(ctx.state["slots"]) and _has(text, words):
                    slot = ctx.state["slots"][n]
                    r = ctx.tool("book_callback", {"slot_start": slot["start"]})
                    if r["ok"]:
                        ctx.say(f"Done. A CA will call you on {r['label']}.")
                        ctx.state["mode"] = "after_callback"
                        ctx.say("Is there anything else? You can still give me a date for your documents, or say bye.")
                    else:
                        ctx.say(r["error"]["message"])
                    return
            ctx.say("Please say first, second or third.")
            return
        if item is None:
            ctx.say("Thank you. Goodbye!")
            ctx.tool("end_call")
            return
        if _has(text, _LINK):
            r = ctx.tool("send_upload_link", {"requirement_id": item["requirement_id"]})
            if r["ok"]:
                ctx.say(f"I've emailed an upload link for your {r['doc_label']} to {r['sent_to']}.")
                self._next_item(ctx)
            else:
                ctx.say(r["error"]["message"])
            return

        if mode == "confirm":
            label = ctx.last_label
            ticket = ctx.state.get("open_ticket")
            if label is TurnLabel.YES and ticket:
                r = ctx.tool("commit_promise", {"confirmation_id": ticket["confirmation_id"]})
                if r["ok"]:
                    ctx.say(f"Thank you. I've noted your {item['doc_label']} by {_fmt(date.fromisoformat(r['promised_date']))}.")
                    self._next_item(ctx)
                else:
                    ctx.say(r["error"]["message"])
                    if r["error"].get("reason") in ("EXPIRED", "CLIENT_SAID_NO", "BINDING_CHANGED"):
                        self._ask_date(ctx)
                return
            when = parse_date_phrase(client_text, ctx.today)
            if when is not None:
                self._propose(ctx, when)
                return
            if label is TurnLabel.NO:
                ctx.say("No problem. Which date works for you instead?")
                ctx.state["mode"] = "ask_date"
                return
            # Unclear: read the date back again (a fresh proposal gives a fresh read-back).
            ctx.say("Sorry, I didn't catch that clearly.")
            self._propose(ctx, date.fromisoformat(ticket["date"]) if ticket else ctx.today)
            return

        when = parse_date_phrase(client_text, ctx.today)
        if when is not None:
            self._propose(ctx, when)
            return
        ctx.say(f"Sorry, I didn't get a date. By when can you send your {item['doc_label']}? "
                f"For example, say 'Thursday' or '25 November'. You can also say 'send me a link' or 'call back'.")


SYSTEM_PROMPT = """You are the CA Desk voice assistant, calling a client of an Indian Chartered Accountant firm.
Speak briefly and politely, in the client's language ({language}: "hi" means simple Hinglish, "en" means English).
Your job: tell the client which documents are pending (call get_pending first) and get a date by which they will send each.
Rules:
- To record a date, call propose_promise with the requirement_id and the date (YYYY-MM-DD; today is {today}).
  The system then reads the date back to the client itself. Do not repeat it. Stop and wait for their answer.
- Only after the client clearly says yes to that read-back, call commit_promise with the confirmation_id.
  If they say no or are unclear, ask again; never commit on an unclear answer.
- You may email an upload link (send_upload_link), offer callback slots (list_callback_slots, book_callback).
- Never give tax advice or discuss fees or disputes: call escalate with a short summary instead.
- Never invent documents, dates or amounts. Use only what the tools return.
- When everything is done, say goodbye and call end_call."""


class GeminiBrain:
    """Gemini with function calling. Falls back to RulesBrain if Gemini is unreachable."""

    MAX_STEPS = 6

    def __init__(self, client: GeminiClient, fallback: RulesBrain | None = None) -> None:
        self.llm = client
        self.fallback = fallback or RulesBrain()

    def _system(self, ctx: CallContext) -> str:
        return SYSTEM_PROMPT.format(language=ctx.client.language, today=ctx.today.isoformat())

    def opening(self, ctx: CallContext) -> None:
        ctx.state["contents"] = []
        self._run(ctx, f"(The call has connected. The client is {ctx.client.name}. Greet them and begin.)")

    def respond(self, ctx: CallContext, client_text: str) -> None:
        if ctx.state.get("fallback"):
            self.fallback.respond(ctx, client_text)
            return
        self._run(ctx, client_text)

    def _run(self, ctx: CallContext, user_text: str) -> None:
        contents: list[dict[str, Any]] = ctx.state.setdefault("contents", [])
        contents.append({"role": "user", "parts": [{"text": user_text}]})
        try:
            for _ in range(self.MAX_STEPS):
                reply = self.llm.generate(system=self._system(ctx), contents=contents, functions=TOOL_SPECS)
                contents.append(reply.raw_content)
                if not reply.calls:
                    ctx.say(reply.text)
                    return
                responses = []
                for call in reply.calls:
                    result = ctx.tool(call.name, call.args)
                    responses.append({"functionResponse": {"name": call.name, "response": json.loads(json.dumps(result, default=str))}})
                contents.append({"role": "user", "parts": responses})
                if ctx.turn_over or ctx.out.ended:
                    return  # the read-back was spoken, or the call ended: the client speaks next
            ctx.say("Sorry, let me get a CA to help you with this.")
            ctx.tool("escalate", {"reason": "OTHER", "summary": "The assistant could not finish the request."})
        except LlmError as exc:
            log.warning("Gemini unavailable, falling back to rules: %s", exc)
            ctx.state["fallback"] = True
            if "items" not in ctx.state:
                self.fallback.opening(ctx)
            else:
                self.fallback.respond(ctx, user_text)
