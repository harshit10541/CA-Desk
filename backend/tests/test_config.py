"""Settings: .env parsing, and dummy values flagged before they cause trouble."""

from __future__ import annotations

from cadesk.config import Settings, load_dotenv, load_settings


def test_env_file_with_inline_comments(tmp_path, monkeypatch):
    for key in ("MAIL_BACKEND", "FIRM_NAME", "APP_ENV"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text("# comment\nMAIL_BACKEND=console   # console | smtp\nFIRM_NAME=Sharma & Associates\n")
    s = load_settings(env)
    assert s.mail_backend == "console" and s.firm_name == "Sharma & Associates"


def test_real_environment_wins_over_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("FIRM_ID", "from_env")
    env = tmp_path / ".env"
    env.write_text("FIRM_ID=from_file\n")
    load_dotenv(env)
    assert load_settings(tmp_path / "missing").firm_id == "from_env"


def test_placeholders_are_reported_for_backends_that_need_them():
    s = Settings(mail_backend="smtp", smtp_host="replace-me-smtp", smtp_password="replace-me",
                 llm_backend="gemini", gemini_api_key="replace-me-key", tracker_backend="google")
    problems = " ".join(s.problems())
    assert "MAIL_BACKEND=smtp" in problems and "GEMINI_API_KEY" in problems and "GOOGLE_SHEET_ID" in problems


def test_local_defaults_need_nothing_but_production_needs_a_real_secret():
    assert Settings().problems() == []
    assert "SECRET_KEY" in " ".join(Settings(app_env="production").problems())
