"""Background jobs: keep the tracker mirror fresh, retry the outbox, and run
the weekly sweep. The sweep only creates drafts; approval still sends."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import anyio

from cadesk.actions.sweep import is_due
from cadesk.domain.models import SweepRun
from cadesk.domain.principal import Principal, PrincipalKind

log = logging.getLogger("cadesk.scheduler")
TRACKER_EVERY = timedelta(hours=1)


def tick(container) -> None:
    firm = container.settings.firm_id
    system = Principal(kind=PrincipalKind.SYSTEM, firm_id=firm, subject_id="scheduler")
    now = container.clock.now()
    as_of = container.repo.tracker_as_of(firm)
    if as_of is None or now - as_of >= TRACKER_EVERY:
        try:
            container.tracker.sync_tracker(system)
        except Exception as exc:
            log.warning("tracker sync failed: %s", exc)
    try:
        container.sweep.dispatch_outbox(system)
    except Exception as exc:
        log.warning("outbox dispatch failed: %s", exc)
    last = max((r.started_at for r in container.repo.list(SweepRun, firm)), default=None)
    if is_due(now, last):
        try:
            container.sweep.run_sweep(system)
        except Exception as exc:
            log.warning("weekly sweep failed: %s", exc)


async def run_forever(container, every_seconds: int = 60) -> None:
    while True:
        await anyio.to_thread.run_sync(tick, container)
        await asyncio.sleep(every_seconds)
