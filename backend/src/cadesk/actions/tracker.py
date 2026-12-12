"""Tracker sync (task 4): copy the firm's sheet into document_requirement.

All or nothing: if the sheet cannot be read, or any row is malformed, the
mirror is left as it was. The mirror's as_of then ages, and get_pending
refuses to answer once it is older than the staleness limit, so the voice
agent never quotes a tracker it could not refresh.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from cadesk.actions.base import ActionBase
from cadesk.adapters.sheets import CLIENT_COLUMNS, TRACKER_COLUMNS, SheetError, SheetUnavailable, TrackerSource
from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.models import (
    Client,
    DocType,
    DocumentRequirement,
    Promise,
    PromiseState,
    RequirementStatus,
)
from cadesk.domain.principal import Principal, PrincipalKind

STAFF_KINDS = frozenset({PrincipalKind.STAFF, PrincipalKind.APPROVER, PrincipalKind.PARTNER})
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_ERRORS = 10


class SyncResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    clients: int
    requirements: int
    as_of: datetime
    promises_fulfilled: int


def parse_date(text: str) -> date:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"bad date {text!r} (use YYYY-MM-DD or DD/MM/YYYY)")


def _check_header(tab: str, rows: list[list[str]], expected: list[str]) -> list[list[str]]:
    if not rows:
        raise SheetError(f"{tab} tab is empty")
    header = [c.strip() for c in rows[0]]
    if header != expected:
        raise SheetError(f"{tab} columns must be exactly {', '.join(expected)}; found {', '.join(header)}")
    body = []
    for row in rows[1:]:
        cells = [c.strip() for c in row] + [""] * (len(expected) - len(row))
        if len(cells) > len(expected) and any(cells[len(expected):]):
            raise SheetError(f"{tab} has values beyond its {len(expected)} columns")
        body.append(cells[: len(expected)])
    return body


def parse_sheet(firm_id: str, clients_rows: list[list[str]], tracker_rows: list[list[str]]
                ) -> tuple[list[Client], list[DocumentRequirement]]:
    errors: list[str] = []
    clients: dict[str, Client] = {}
    for n, (cid, name, phone, email, language) in enumerate(_check_header("Clients", clients_rows, CLIENT_COLUMNS), 2):
        if not cid or not name:
            errors.append(f"Clients row {n}: client_id and name are required")
        elif cid in clients:
            errors.append(f"Clients row {n}: duplicate client_id {cid}")
        elif email and not _EMAIL.match(email):
            errors.append(f"Clients row {n}: bad email {email!r}")
        elif language not in ("hi", "en"):
            errors.append(f"Clients row {n}: language must be hi or en")
        else:
            clients[cid] = Client(id=cid, firm_id=firm_id, name=name, phone=phone, email=email, language=language)

    reqs: dict[str, DocumentRequirement] = {}
    for n, (rid, cid, doc, period, due, status) in enumerate(_check_header("Tracker", tracker_rows, TRACKER_COLUMNS), 2):
        try:
            if not rid:
                raise ValueError("requirement_id is required")
            if rid in reqs:
                raise ValueError(f"duplicate requirement_id {rid}")
            if cid not in clients:
                raise ValueError(f"unknown client_id {cid!r}")
            if not period:
                raise ValueError("period is required")
            reqs[rid] = DocumentRequirement(
                id=rid, firm_id=firm_id, client_id=cid, doc_type=DocType(doc), period=period,
                due_date=parse_date(due), status=RequirementStatus(status),
            )
        except ValueError as exc:
            errors.append(f"Tracker row {n}: {str(exc).splitlines()[0]}")
    if errors:
        more = f" (+{len(errors) - MAX_ERRORS} more)" if len(errors) > MAX_ERRORS else ""
        raise SheetError("; ".join(errors[:MAX_ERRORS]) + more)
    return list(clients.values()), list(reqs.values())


class TrackerActions(ActionBase):
    ALLOWED = {"sync_tracker": STAFF_KINDS | {PrincipalKind.SYSTEM}}

    def __init__(self, repo, audit, clock, source: TrackerSource) -> None:
        super().__init__(repo, audit, clock)
        self.source = source

    def sync_tracker(self, principal: Principal) -> SyncResult:
        return self._audited("sync_tracker", principal, {}, lambda: self._sync(principal))

    def _sync(self, principal: Principal) -> SyncResult:
        self._authorize("sync_tracker", principal)
        firm = principal.firm_id
        try:
            data = self.source.fetch()
            clients, reqs = parse_sheet(firm, data.clients, data.tracker)
        except SheetError as exc:
            code = ErrorCode.UPSTREAM_UNAVAILABLE if isinstance(exc, SheetUnavailable) else ErrorCode.INVALID_ARGUMENT
            raise ActionError(code, f"Tracker not synced: {exc}") from None
        now = self.clock.now()
        with self.repo.transaction():
            for c in clients:
                self.repo.put(c)
            self.repo.load_tracker(firm, reqs, as_of=now)
            fulfilled = settle_received(self.repo, firm, now)
        return SyncResult(clients=len(clients), requirements=len(reqs), as_of=now, promises_fulfilled=fulfilled)


def settle_received(repo, firm_id: str, now: datetime) -> int:
    """Confirmed promises whose document has arrived become FULFILLED."""
    count = 0
    for p in repo.list(Promise, firm_id, state=PromiseState.CONFIRMED):
        req = repo.get_requirement(firm_id, p.requirement_id)
        if req is not None and req.status is RequirementStatus.RECEIVED:
            repo.save_promise(p.model_copy(update={"state": PromiseState.FULFILLED}))
            count += 1
    return count
