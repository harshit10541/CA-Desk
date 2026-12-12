"""Reading the firm's tracker (task 4).

The tracker is a spreadsheet with two tabs, Clients and Tracker. Their
header rows must match exactly (STRICT columns): a renamed or missing column
fails the whole sync rather than being guessed at.

CsvTrackerSource reads clients.csv and tracker.csv from a folder (the local
stand-in). GoogleSheetsSource reads the two tabs through the Sheets API.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from .google_auth import ServiceAccountTokens

CLIENT_COLUMNS = ["client_id", "name", "phone", "email", "language"]
TRACKER_COLUMNS = ["requirement_id", "client_id", "doc_type", "period", "due_date", "status"]


class SheetError(Exception):
    """The tracker's shape or content is wrong."""


class SheetUnavailable(SheetError):
    """The tracker could not be read at all."""


@dataclass(frozen=True)
class SheetData:
    clients: list[list[str]]  # first row is the header
    tracker: list[list[str]]


class TrackerSource(Protocol):
    def fetch(self) -> SheetData: ...


class FakeTrackerSource:
    def __init__(self, clients: list[list[str]], tracker: list[list[str]]) -> None:
        self.data = SheetData(clients, tracker)
        self.fail: Exception | None = None

    def fetch(self) -> SheetData:
        if self.fail:
            raise self.fail
        return self.data


class CsvTrackerSource:
    def __init__(self, folder: str) -> None:
        self.folder = Path(folder)

    def _read(self, name: str) -> list[list[str]]:
        path = self.folder / name
        if not path.is_file():
            raise SheetUnavailable(f"{path} not found")
        with path.open(newline="", encoding="utf-8") as f:
            return [row for row in csv.reader(f) if any(cell.strip() for cell in row)]

    def fetch(self) -> SheetData:
        return SheetData(self._read("clients.csv"), self._read("tracker.csv"))


class GoogleSheetsSource:
    BASE = "https://sheets.googleapis.com/v4/spreadsheets"

    def __init__(self, sheet_id: str, key_file: str, http: httpx.Client | None = None) -> None:
        self.sheet_id = sheet_id
        self.tokens = ServiceAccountTokens(key_file, ["https://www.googleapis.com/auth/spreadsheets.readonly"])
        self.http = http or httpx.Client(timeout=20)

    def fetch(self) -> SheetData:
        try:
            r = self.http.get(
                f"{self.BASE}/{self.sheet_id}/values:batchGet",
                params=[("ranges", "Clients!A:Z"), ("ranges", "Tracker!A:Z"), ("valueRenderOption", "FORMATTED_VALUE")],
                headers={"Authorization": f"Bearer {self.tokens.token()}"},
            )
            r.raise_for_status()
        except Exception as exc:  # network, auth or HTTP error
            raise SheetUnavailable(f"Google Sheets unavailable: {exc}") from exc
        ranges = r.json().get("valueRanges", [])
        if len(ranges) != 2:
            raise SheetError("the sheet needs tabs named Clients and Tracker")
        return SheetData(ranges[0].get("values", []), ranges[1].get("values", []))
