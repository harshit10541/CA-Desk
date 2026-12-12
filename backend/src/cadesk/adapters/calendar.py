"""The firm's calendar for callbacks. LocalCalendar keeps events in memory;
GoogleCalendar uses the Calendar API with a service account."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx

from .google_auth import ServiceAccountTokens


@dataclass(frozen=True)
class Busy:
    start: datetime
    end: datetime


class Calendar(Protocol):
    def busy(self, start: datetime, end: datetime) -> list[Busy]: ...
    def create_event(self, summary: str, description: str, start: datetime, end: datetime) -> str: ...


class LocalCalendar:
    def __init__(self) -> None:
        self.events: dict[str, tuple[str, str, datetime, datetime]] = {}
        self.blocked: list[Busy] = []  # tests use this to simulate meetings

    def busy(self, start: datetime, end: datetime) -> list[Busy]:
        out = [b for b in self.blocked if b.start < end and b.end > start]
        out += [Busy(s, e) for (_, _, s, e) in self.events.values() if s < end and e > start]
        return out

    def create_event(self, summary: str, description: str, start: datetime, end: datetime) -> str:
        event_id = f"local-{uuid.uuid4().hex[:10]}"
        self.events[event_id] = (summary, description, start, end)
        return event_id


class GoogleCalendar:
    BASE = "https://www.googleapis.com/calendar/v3"

    def __init__(self, calendar_id: str, key_file: str, http: httpx.Client | None = None) -> None:
        self.calendar_id = calendar_id
        self.tokens = ServiceAccountTokens(key_file, ["https://www.googleapis.com/auth/calendar"])
        self.http = http or httpx.Client(timeout=20)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens.token()}"}

    def busy(self, start: datetime, end: datetime) -> list[Busy]:
        r = self.http.post(
            f"{self.BASE}/freeBusy",
            headers=self._headers(),
            json={"timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": self.calendar_id}]},
        )
        r.raise_for_status()
        periods = r.json()["calendars"][self.calendar_id].get("busy", [])
        return [Busy(datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"])) for p in periods]

    def create_event(self, summary: str, description: str, start: datetime, end: datetime) -> str:
        r = self.http.post(
            f"{self.BASE}/calendars/{self.calendar_id}/events",
            headers=self._headers(),
            json={
                "summary": summary,
                "description": description,
                "start": {"dateTime": start.isoformat()},
                "end": {"dateTime": end.isoformat()},
            },
        )
        r.raise_for_status()
        return r.json()["id"]
