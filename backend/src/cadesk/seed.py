"""Demo data: three staff users and a small synthetic firm.

The tracker CSVs are written with dates relative to today, so the demo is
never stale. Nothing here runs unless SEED_DEMO is on.
"""

from __future__ import annotations

import csv
import logging
from datetime import date, timedelta
from pathlib import Path

from cadesk.adapters.sheets import CLIENT_COLUMNS, TRACKER_COLUMNS
from cadesk.auth.tokens import hash_password
from cadesk.domain.models import StaffRole, StaffUser
from cadesk.domain.principal import Principal, PrincipalKind

log = logging.getLogger("cadesk.seed")

DEMO_STAFF = [
    ("usr_meera", "Meera Iyer", "meera@demo.cadesk", StaffRole.STAFF),
    ("usr_rajesh", "Rajesh Sharma", "rajesh@demo.cadesk", StaffRole.APPROVER),
    ("usr_anil", "Anil Sharma", "anil@demo.cadesk", StaffRole.PARTNER),
]

DEMO_CLIENTS = [
    ("cli_anita", "Anita Verma", "+91 98100 00001", "anita@example.com", "hi"),
    ("cli_ravi", "Ravi Kumar", "+91 98100 00002", "ravi@example.com", "en"),
    ("cli_priya", "Priya Mehta", "+91 98100 00003", "priya@example.com", "hi"),
    ("cli_suresh", "Suresh Patel", "+91 98100 00004", "suresh@example.com", "en"),
    ("cli_neha", "Neha Gupta", "+91 98100 00005", "neha@example.com", "hi"),
]


def _fy(today: date) -> str:
    """The last completed Indian financial year (April to March), e.g. "FY 2025-26"."""
    start = today.year - 1 if today.month >= 4 else today.year - 2
    return f"FY {start}-{(start + 1) % 100:02d}"


def demo_tracker_rows(today: date) -> list[list[str]]:
    fy = _fy(today)
    month = (today.replace(day=1) - timedelta(days=1)).strftime("%b %Y")
    d = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    return [
        ["req_anita_f16", "cli_anita", "FORM_16", fy, d(10), "PENDING"],
        ["req_anita_gst", "cli_anita", "GST_DATA", month, d(4), "PENDING"],
        ["req_anita_bank", "cli_anita", "BANK_STATEMENT", fy, d(-20), "RECEIVED"],
        ["req_ravi_f16", "cli_ravi", "FORM_16", fy, d(-3), "PENDING"],
        ["req_ravi_bank", "cli_ravi", "BANK_STATEMENT", fy, d(12), "PENDING"],
        ["req_priya_gst", "cli_priya", "GST_DATA", month, d(2), "PENDING"],
        ["req_priya_f16", "cli_priya", "FORM_16", fy, d(-30), "RECEIVED"],
        ["req_suresh_bank", "cli_suresh", "BANK_STATEMENT", fy, d(25), "PENDING"],
        ["req_neha_f16", "cli_neha", "FORM_16", fy, d(-35), "RECEIVED"],
        ["req_neha_gst", "cli_neha", "GST_DATA", month, d(-40), "NOT_REQUIRED"],
    ]


def write_demo_csvs(folder: Path, today: date) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "clients.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([CLIENT_COLUMNS, *map(list, DEMO_CLIENTS)])
    with (folder / "tracker.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([TRACKER_COLUMNS, *demo_tracker_rows(today)])


def seed_demo(container) -> None:
    s = container.settings
    repo = container.repo
    if not repo.list(StaffUser, s.firm_id):
        with repo.transaction():
            for uid, name, email, role in DEMO_STAFF:
                repo.put(StaffUser(id=uid, firm_id=s.firm_id, name=name, email=email, role=role,
                                   password_hash=hash_password(s.demo_password)))
        log.info("seeded demo staff (password from DEMO_PASSWORD)")
    if s.tracker_backend == "csv":
        folder = Path(s.tracker_csv_dir)
        if not (folder / "tracker.csv").exists():
            write_demo_csvs(folder, container.clock.now().date())
            log.info("wrote demo tracker CSVs to %s", folder)
    if repo.tracker_as_of(s.firm_id) is None:
        try:
            container.tracker.sync_tracker(Principal(kind=PrincipalKind.SYSTEM, firm_id=s.firm_id, subject_id="seed"))
        except Exception as exc:  # the app still starts; the dashboard shows the sync error
            log.warning("initial tracker sync failed: %s", exc)
