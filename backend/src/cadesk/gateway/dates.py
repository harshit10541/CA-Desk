"""Turn what a client says into a date ("Thursday", "kal", "20 November", "20/11")."""

from __future__ import annotations

import re
from datetime import date, timedelta

_WEEKDAYS = {
    0: ("monday", "mon", "somvar", "somwar", "सोमवार"),
    1: ("tuesday", "tue", "tues", "mangalvar", "mangalwar", "मंगलवार"),
    2: ("wednesday", "wed", "budhvar", "budhwar", "बुधवार"),
    3: ("thursday", "thu", "thurs", "guruvar", "guruwar", "brihaspativar", "गुरुवार", "बृहस्पतिवार"),
    4: ("friday", "fri", "shukravar", "shukrawar", "शुक्रवार"),
    5: ("saturday", "sat", "shanivar", "shaniwar", "शनिवार"),
    6: ("sunday", "sun", "ravivar", "raviwar", "itvaar", "रविवार"),
}
_MONTHS = {
    1: ("january", "jan", "जनवरी"), 2: ("february", "feb", "फरवरी"), 3: ("march", "mar", "मार्च"),
    4: ("april", "apr", "अप्रैल"), 5: ("may", "मई"), 6: ("june", "jun", "जून"), 7: ("july", "jul", "जुलाई"),
    8: ("august", "aug", "अगस्त"), 9: ("september", "sep", "sept", "सितंबर"), 10: ("october", "oct", "अक्टूबर"),
    11: ("november", "nov", "नवंबर"), 12: ("december", "dec", "दिसंबर"),
}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ek": 1, "do": 2,
                 "teen": 3, "char": 4, "paanch": 5, "panch": 5}


def _safe(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _upcoming(today: date, month: int, day: int) -> date | None:
    d = _safe(today.year, month, day)
    if d and d < today:
        d = _safe(today.year + 1, month, day)
    return d


def parse_date_phrase(text: str, today: date) -> date | None:
    t = text.lower().translate(_DIGITS)
    words = re.findall(r"[\wऀ-ॿ]+", t)

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return _safe(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(?<!\d)(\d{1,2})\s*[/.-]\s*(\d{1,2})(?:\s*[/.-]\s*(\d{2,4}))?(?!\d)", t)
    if m:
        day, month = int(m[1]), int(m[2])
        if m[3]:
            year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            return _safe(year, month, day)
        return _upcoming(today, month, day)

    for month, names in _MONTHS.items():
        for name in names:
            if name in words:
                m = re.search(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?{re.escape(name)}\b", t) or re.search(
                    rf"{re.escape(name)}\s*(\d{{1,2}})(?:st|nd|rd|th)?\b", t)
                if m:
                    return _upcoming(today, month, int(m[1]))

    if any(w in words for w in ("today", "aaj", "आज")):
        return today
    if "day after tomorrow" in t or any(w in words for w in ("parso", "parson", "परसों")):
        return today + timedelta(days=2)
    if any(w in words for w in ("tomorrow", "kal", "कल")):
        return today + timedelta(days=1)

    m = re.search(r"\b(?:in\s+)?(\d+|" + "|".join(_NUMBER_WORDS) + r")\s+(?:days?|din)\b", t)
    if m:
        n = int(m[1]) if m[1].isdigit() else _NUMBER_WORDS[m[1]]
        return today + timedelta(days=n)
    if "next week" in t or "agle hafte" in t or "agle week" in t:
        return today + timedelta(days=7)

    for weekday, names in _WEEKDAYS.items():
        if any(n in words for n in names):
            ahead = (weekday - today.weekday()) % 7 or 7
            if "next" in words or "agle" in words:
                ahead += 7 if ahead < 7 else 0
            return today + timedelta(days=ahead)

    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:tarikh|tareekh|तारीख)?\b", t)
    if m and ("tarikh" in t or "tareekh" in t or "तारीख" in t or re.search(r"\d(st|nd|rd|th)\b", t)):
        day = int(m[1])
        d = _safe(today.year, today.month, day)
        if d is None or d < today:
            nm = today.month % 12 + 1
            d = _safe(today.year + (today.month == 12), nm, day)
        return d
    return None
