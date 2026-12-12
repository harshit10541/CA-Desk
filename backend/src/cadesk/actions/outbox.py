"""The email outbox. The only code that hands mail to the Mailer.

A row is sent only if it is transactional (draft_id is None: an upload link
the client asked for during their own call, to their own address on file)
or its draft has been APPROVED by an approver. Everything else stays queued.
"""

from __future__ import annotations

from datetime import datetime

from cadesk.adapters.mail import Mailer
from cadesk.domain.models import Draft, DraftStatus, OutboxEmail, OutboxStatus

MAX_ATTEMPTS = 3


def may_send(repo, row: OutboxEmail) -> bool:
    if row.draft_id is None:
        return True
    draft = repo.get(Draft, row.firm_id, row.draft_id)
    return draft is not None and draft.status is DraftStatus.APPROVED and draft.to_email == row.to_email


def dispatch(repo, mailer: Mailer, firm_id: str, now: datetime, only_id: str | None = None) -> dict[str, int]:
    sent = failed = held = 0
    for row in repo.list(OutboxEmail, firm_id, status=OutboxStatus.QUEUED):
        if only_id and row.id != only_id:
            continue
        if not may_send(repo, row):
            held += 1
            continue
        try:
            mailer.send(row.to_email, row.subject, row.body)
        except Exception as exc:  # provider error: keep it for a retry
            attempts = row.attempts + 1
            repo.put(row.model_copy(update={
                "attempts": attempts,
                "last_error": f"{type(exc).__name__}: {exc}"[:300],
                "status": OutboxStatus.FAILED if attempts >= MAX_ATTEMPTS else OutboxStatus.QUEUED,
            }))
            failed += 1
            continue
        repo.put(row.model_copy(update={"status": OutboxStatus.SENT, "sent_at": now, "attempts": row.attempts + 1}))
        sent += 1
    return {"sent": sent, "failed": failed, "held": held}
