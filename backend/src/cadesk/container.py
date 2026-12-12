"""Wires settings to stores, adapters, actions and the gateway. One per process."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cadesk.actions.calls import CallActions
from cadesk.actions.promises import PromiseActions
from cadesk.actions.tracker import TrackerActions
from cadesk.actions.voice_tools import VoiceToolActions
from cadesk.adapters.calendar import Calendar, GoogleCalendar, LocalCalendar
from cadesk.adapters.llm import GeminiClient
from cadesk.adapters.mail import ConsoleMailer, Mailer, SmtpMailer
from cadesk.adapters.sheets import CsvTrackerSource, GoogleSheetsSource, TrackerSource
from cadesk.adapters.storage import GcsStorage, LocalStorage, Storage
from cadesk.auth.tokens import TokenSigner
from cadesk.config import Settings
from cadesk.db.schema import create_schema
from cadesk.db.sql_repository import SqlAuditLog, SqlRepository, make_engine
from cadesk.domain.clock import Clock, SystemClock
from cadesk.gateway.brain import GeminiBrain, RulesBrain
from cadesk.gateway.core import Brain, Gateway

log = logging.getLogger("cadesk")


@dataclass
class Container:
    settings: Settings
    repo: Any
    audit: Any
    clock: Clock
    signer: TokenSigner
    mailer: Mailer
    calendar: Calendar
    storage: Storage
    tracker_source: TrackerSource
    llm: GeminiClient | None
    promises: PromiseActions
    voice: VoiceToolActions
    calls: CallActions
    tracker: TrackerActions
    gateway: Gateway
    staff: Any = None  # StaffActions, set below (it needs the others)
    sweep: Any = None
    qa: Any = None


def build_container(
    settings: Settings,
    *,
    repo: Any = None,
    audit: Any = None,
    clock: Clock | None = None,
    mailer: Mailer | None = None,
    calendar: Calendar | None = None,
    storage: Storage | None = None,
    tracker_source: TrackerSource | None = None,
    llm: GeminiClient | None = None,
    brain: Brain | None = None,
) -> Container:
    from datetime import timedelta

    from cadesk.actions.qa import QaActions
    from cadesk.actions.staff import StaffActions
    from cadesk.actions.sweep import SweepActions

    for problem in settings.problems():
        log.warning("config: %s", problem)

    if repo is None:
        engine = make_engine(settings.database_url)
        if settings.database_url.startswith("sqlite"):
            create_schema(engine)  # Postgres schemas are created by `alembic upgrade head`
        repo = SqlRepository(engine)
        audit = SqlAuditLog(repo)
    clock = clock or SystemClock()
    signer = TokenSigner(settings.secret_key)
    key = settings.google_service_account_file

    if mailer is None:
        mailer = (SmtpMailer(settings.smtp_host, settings.smtp_port, settings.smtp_user, settings.smtp_password,
                             settings.mail_from) if settings.mail_backend == "smtp" else ConsoleMailer())
    if calendar is None:
        calendar = GoogleCalendar(settings.google_calendar_id, key) if settings.calendar_backend == "google" else LocalCalendar()
    if storage is None:
        storage = (GcsStorage(settings.public_base_url, settings.gcs_bucket, key) if settings.storage_backend == "gcs"
                   else LocalStorage(settings.public_base_url, settings.upload_dir))
    if tracker_source is None:
        tracker_source = (GoogleSheetsSource(settings.google_sheet_id, key) if settings.tracker_backend == "google"
                          else CsvTrackerSource(settings.tracker_csv_dir))
    if llm is None and settings.llm_backend == "gemini":
        llm = GeminiClient(settings.gemini_api_key, settings.gemini_model)
    if brain is None:
        brain = GeminiBrain(llm) if llm is not None else RulesBrain()

    promises = PromiseActions(repo, audit, clock, max_tracker_age=timedelta(hours=settings.tracker_max_age_hours))
    voice = VoiceToolActions(repo, audit, clock, signer=signer, storage=storage, mailer=mailer, calendar=calendar,
                             firm_name=settings.firm_name)
    calls = CallActions(repo, audit, clock, signer=signer, public_base_url=settings.public_base_url)
    tracker = TrackerActions(repo, audit, clock, tracker_source)
    gateway = Gateway(promises=promises, voice=voice, calls=calls, brain=brain)
    c = Container(settings=settings, repo=repo, audit=audit, clock=clock, signer=signer, mailer=mailer,
                  calendar=calendar, storage=storage, tracker_source=tracker_source, llm=llm, promises=promises,
                  voice=voice, calls=calls, tracker=tracker, gateway=gateway)
    c.staff = StaffActions(repo, audit, clock, signer=signer)
    c.sweep = SweepActions(repo, audit, clock, mailer=mailer, firm_name=settings.firm_name)
    c.qa = QaActions(repo, audit, clock, llm=llm)
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    return c
