"""Yes / no / unclear for a client's answer to a read-back, in English, Hindi
and Hinglish. Deliberately conservative: anything mixed, hedged or
conditional is UNCLEAR, and the guard refuses to commit on UNCLEAR."""

from __future__ import annotations

from datetime import date

import re

from cadesk.domain.models import TurnLabel

_YES = {
    "yes", "yeah", "yep", "yup", "ya", "correct", "right", "sure", "ok", "okay", "confirmed", "confirm",
    "haan", "haa", "han", "haanji", "hanji", "ji", "jee", "sahi", "theek", "thik", "bilkul", "done", "absolutely",
    "हाँ", "हां", "हा", "जी", "सही", "ठीक", "बिल्कुल", "बिलकुल",
}
_NO = {
    "no", "nope", "nah", "not", "wrong", "incorrect", "nahi", "nahin", "nai", "na", "mat", "galat",
    "नहीं", "नही", "ना", "गलत", "मत",
}
_HEDGE = {
    "maybe", "perhaps", "but", "lekin", "par", "magar", "actually", "wait", "ruko", "ruk", "shayad",
    "probably", "unless", "if", "agar", "change", "instead", "badal", "शायद", "लेकिन", "पर", "रुको", "अगर",
}
_HEDGE_PHRASES = ("not sure", "pata nahi", "don't know", "dont know", "i think", "let me check", "पता नहीं",
                  "can i", "could i", "can we", "kya main", "kya hum")
_YES_PHRASES = ("no problem", "that's right", "thats right", "sounds good", "go ahead")
# Words that are "yes" on their own but become a "no" when negated ("sahi nahi", "not right").
_NEGATABLE = {"sahi", "theek", "thik", "right", "correct", "सही", "ठीक", "okay", "ok", "sure"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[\wऀ-ॿ']+", text.lower())


def classify(text: str) -> TurnLabel:
    t = " ".join(_tokens(text))
    if not t:
        return TurnLabel.UNCLEAR
    if any(p in t for p in _HEDGE_PHRASES):
        return TurnLabel.UNCLEAR
    for phrase in _YES_PHRASES:
        t = t.replace(phrase, " __yes__ ")
    words = t.split()
    if "?" in text or any(w in _HEDGE for w in words):
        return TurnLabel.UNCLEAR
    yes = [w for w in words if w in _YES or w == "__yes__"]
    no = [w for w in words if w in _NO]
    if yes and not no:
        return TurnLabel.YES
    if no and not yes:
        return TurnLabel.NO
    if no and yes and all(w in _NEGATABLE for w in yes):
        return TurnLabel.NO  # "sahi nahi hai", "that's not right"
    return TurnLabel.UNCLEAR


def classify_answer(text: str, expected: "date | None", today: "date") -> TurnLabel:
    """classify(), plus: a "yes" that names a different date is not a yes
    ("haan, but Friday" is already UNCLEAR; this catches "yes, 21 November")."""
    from .dates import parse_date_phrase

    label = classify(text)
    if label is TurnLabel.YES and expected is not None:
        said = parse_date_phrase(text, today)
        if said is not None and said != expected:
            return TurnLabel.UNCLEAR
    return label
