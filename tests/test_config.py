from pathlib import Path

import pytest
from pydantic import ValidationError

from chalkboard.config import Settings


def test_env_prefix(monkeypatch):
    url = "postgresql+psycopg://a:b@h/d"
    monkeypatch.setenv("CHALKBOARD_DATABASE_URL", url)
    assert Settings().database_url == url


def test_defaults(monkeypatch):
    monkeypatch.delenv("CHALKBOARD_DATABASE_URL", raising=False)
    monkeypatch.delenv("CHALKBOARD_DATA_DIR", raising=False)
    assert Settings().data_dir == Path("data")


def test_smtp_settings_from_env(monkeypatch):
    for name, value in {
        "HOST": "smtp.example.org",
        "PORT": "465",
        "SECURITY": "ssl",
        "USERNAME": "user",
        "PASSWORD": "pw",
        "PASSWORD_FILE": "/run/secrets/smtp",
        "FROM": "Chalkboard <chalkboard@example.org>",
    }.items():
        monkeypatch.setenv(f"CHALKBOARD_SMTP_{name}", value)
    monkeypatch.setenv("CHALKBOARD_BASE_URL", "https://chalkboard.example.org")
    s = Settings()
    assert (s.smtp_host, s.smtp_port, s.smtp_security) == (
        "smtp.example.org",
        465,
        "ssl",
    )
    assert (s.smtp_username, s.smtp_password) == ("user", "pw")
    assert s.smtp_password_file == "/run/secrets/smtp"
    assert s.smtp_from == "Chalkboard <chalkboard@example.org>"
    assert s.base_url == "https://chalkboard.example.org"
    monkeypatch.setenv("CHALKBOARD_SMTP_SECURITY", "bogus")
    with pytest.raises(ValidationError):
        Settings()
