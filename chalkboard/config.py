from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHALKBOARD_")

    # Local-development defaults only; real values come from the environment.
    database_url: str = (
        "postgresql+psycopg://chalkboard:chalkboard@localhost:5432/chalkboard"
    )
    secret_key: str = "dev-not-secret"
    data_dir: Path = Path("data")
    backup_dir: Path = Path("backups")
    ollama_url: str = "http://localhost:11434"
    embed_model: str = "qwen3-embedding:0.6b"
    write_model: str = "qwen3.5:9b"
    searxng_url: str = "http://localhost:8888"
    daily_backup: bool = True
    # Outgoing email for invites; an empty host means email isn't set up.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    # Path to a file holding the SMTP password (e.g. a Docker secret); wins over smtp_password when set.
    smtp_password_file: str = ""
    smtp_from: str = ""
    # Public address of this server; invite links are built from it, never from the request's Host header.
    base_url: str = "http://localhost:8000"
    # Address shown on the Terms and Privacy pages; empty shows "ask the person who invited you".
    contact_email: str = ""
