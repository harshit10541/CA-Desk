"""Settings from the environment (and a .env file, if present).

Every external service has a local stand-in, so the app runs with no
credentials at all: CSV tracker, console mailer, local calendar and storage,
rule-based voice brain. Set the *_BACKEND variables to switch to the real
service once its credentials are filled in. See .env.example.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PLACEHOLDER_PREFIX = "replace-me"


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines; real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _bool(name: str, default: bool) -> bool:
    return _env(name, "true" if default else "false").lower() in ("1", "true", "yes", "on")


def is_placeholder(value: str | None) -> bool:
    return not value or value.startswith(PLACEHOLDER_PREFIX)


@dataclass(frozen=True)
class Settings:
    app_env: str = "dev"
    secret_key: str = "dev-only-insecure-secret-change-me"
    public_base_url: str = "http://localhost:8000"
    database_url: str = "sqlite:///./cadesk.db"
    database_admin_url: str = ""
    database_app_role: str = ""

    firm_id: str = "firm_demo"
    firm_name: str = "Sharma & Associates (demo)"
    seed_demo: bool = True
    demo_password: str = "demo1234"

    tracker_backend: str = "csv"  # csv | google
    tracker_csv_dir: str = "./demo_data"
    tracker_max_age_hours: int = 26
    google_sheet_id: str = ""
    google_service_account_file: str = ""

    mail_backend: str = "console"  # console | smtp
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "CA Desk <noreply@example.com>"

    calendar_backend: str = "local"  # local | google
    google_calendar_id: str = ""

    storage_backend: str = "local"  # local | gcs
    upload_dir: str = "./uploads"
    gcs_bucket: str = ""

    llm_backend: str = "rules"  # rules | gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def problems(self) -> list[str]:
        """Settings that will not work as configured. Empty means ready."""
        out = []
        if self.is_production and ("insecure" in self.secret_key or len(self.secret_key) < 32):
            out.append("SECRET_KEY must be a random string of 32+ characters in production")
        if self.tracker_backend == "google" and (
            is_placeholder(self.google_sheet_id) or is_placeholder(self.google_service_account_file)
        ):
            out.append("TRACKER_BACKEND=google needs GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_FILE")
        if self.calendar_backend == "google" and (
            is_placeholder(self.google_calendar_id) or is_placeholder(self.google_service_account_file)
        ):
            out.append("CALENDAR_BACKEND=google needs GOOGLE_CALENDAR_ID and GOOGLE_SERVICE_ACCOUNT_FILE")
        if self.mail_backend == "smtp" and (is_placeholder(self.smtp_host) or is_placeholder(self.smtp_password)):
            out.append("MAIL_BACKEND=smtp needs SMTP_HOST, SMTP_USER and SMTP_PASSWORD")
        if self.storage_backend == "gcs" and (
            is_placeholder(self.gcs_bucket) or is_placeholder(self.google_service_account_file)
        ):
            out.append("STORAGE_BACKEND=gcs needs GCS_BUCKET and GOOGLE_SERVICE_ACCOUNT_FILE")
        if self.llm_backend == "gemini" and is_placeholder(self.gemini_api_key):
            out.append("LLM_BACKEND=gemini needs GEMINI_API_KEY")
        return out


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or Path(os.environ.get("CADESK_ENV_FILE", ".env")))
    d = Settings()
    return Settings(
        app_env=_env("APP_ENV", d.app_env),
        secret_key=_env("SECRET_KEY", d.secret_key),
        public_base_url=_env("PUBLIC_BASE_URL", d.public_base_url).rstrip("/"),
        database_url=_env("DATABASE_URL", d.database_url),
        database_admin_url=_env("DATABASE_ADMIN_URL", d.database_admin_url),
        database_app_role=_env("DATABASE_APP_ROLE", d.database_app_role),
        firm_id=_env("FIRM_ID", d.firm_id),
        firm_name=_env("FIRM_NAME", d.firm_name),
        seed_demo=_bool("SEED_DEMO", d.seed_demo),
        demo_password=_env("DEMO_PASSWORD", d.demo_password),
        tracker_backend=_env("TRACKER_BACKEND", d.tracker_backend),
        tracker_csv_dir=_env("TRACKER_CSV_DIR", d.tracker_csv_dir),
        tracker_max_age_hours=int(_env("TRACKER_MAX_AGE_HOURS", str(d.tracker_max_age_hours))),
        google_sheet_id=_env("GOOGLE_SHEET_ID", d.google_sheet_id),
        google_service_account_file=_env("GOOGLE_SERVICE_ACCOUNT_FILE", d.google_service_account_file),
        mail_backend=_env("MAIL_BACKEND", d.mail_backend),
        smtp_host=_env("SMTP_HOST", d.smtp_host),
        smtp_port=int(_env("SMTP_PORT", str(d.smtp_port))),
        smtp_user=_env("SMTP_USER", d.smtp_user),
        smtp_password=_env("SMTP_PASSWORD", d.smtp_password),
        mail_from=_env("MAIL_FROM", d.mail_from),
        calendar_backend=_env("CALENDAR_BACKEND", d.calendar_backend),
        google_calendar_id=_env("GOOGLE_CALENDAR_ID", d.google_calendar_id),
        storage_backend=_env("STORAGE_BACKEND", d.storage_backend),
        upload_dir=_env("UPLOAD_DIR", d.upload_dir),
        gcs_bucket=_env("GCS_BUCKET", d.gcs_bucket),
        llm_backend=_env("LLM_BACKEND", d.llm_backend),
        gemini_api_key=_env("GEMINI_API_KEY", d.gemini_api_key),
        gemini_model=_env("GEMINI_MODEL", d.gemini_model),
        cors_origins=[o.strip() for o in _env("CORS_ORIGINS", ",".join(d.cors_origins)).split(",") if o.strip()],
    )
