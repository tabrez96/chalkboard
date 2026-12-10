import logging
import signal
import threading
from datetime import UTC, datetime
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import func, select, update

from chalkboard import invites, mail
from chalkboard.backup import BackupError, create_backup, restore_backup
from chalkboard.db import get_session
from chalkboard.models import Teacher
from chalkboard.passwords import MIN_LENGTH, hash_password, normalise_email
from chalkboard.worker import run_worker


def _check_length(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise click.ClickException(
            f"Password must be at least {MIN_LENGTH} characters."
        )


def _find(email: str) -> Teacher | None:
    return get_session().scalar(select(Teacher).where(Teacher.email == email))


@click.command("create-teacher")
@click.option("--email", required=True)
@click.option("--name", required=True)
@click.password_option()
@with_appcontext
def create_teacher(email, name, password):
    """Create a teacher account."""
    _check_length(password)
    email = normalise_email(email)
    if _find(email) is not None:
        raise click.ClickException("A teacher with that email already exists.")
    db = get_session()
    first = db.scalar(select(func.count()).select_from(Teacher)) == 0
    db.add(
        Teacher(
            email=email,
            name=name,
            password_hash=hash_password(password),
            is_owner=first,
        )
    )
    db.commit()
    click.echo(f"Created teacher {email}{' (owner)' if first else ''}.")


@click.command("set-owner")
@click.argument("email")
@with_appcontext
def set_owner(email):
    """Make a teacher the owner, who can invite other teachers."""
    email = normalise_email(email)
    teacher = _find(email)
    if teacher is None:
        raise click.ClickException("No teacher with that email.")
    db = get_session()
    db.execute(update(Teacher).values(is_owner=False))
    db.flush()
    teacher.is_owner = True
    db.commit()
    click.echo(f"{email} is now the owner.")


@click.command("invite")
@click.argument("email")
@with_appcontext
def invite(email):
    """Email an invite to join this server."""
    settings = current_app.extensions["chalkboard.settings"]
    db = get_session()
    try:
        sent = invites.send_invite(
            db, email, None, settings.base_url, mail.deliver, datetime.now(UTC)
        )
    except (invites.InviteError, mail.MailError) as exc:
        db.rollback()
        raise click.ClickException(str(exc)) from exc
    db.commit()
    d = sent.expires_at
    click.echo(f"Invite sent to {sent.email}. The link expires on {d.day} {d:%b %Y}.")


@click.command("reset-password")
@click.option("--email", required=True)
@click.password_option()
@with_appcontext
def reset_password(email, password):
    """Set a new password for a teacher account."""
    _check_length(password)
    email = normalise_email(email)
    teacher = _find(email)
    if teacher is None:
        raise click.ClickException("No teacher with that email.")
    teacher.password_hash = hash_password(password)
    teacher.session_epoch += 1
    get_session().commit()
    click.echo(f"Password reset for {email}.")


@click.command("worker")
@click.option(
    "--poll",
    default=2.0,
    show_default=True,
    help="Seconds between checks when the queue is empty.",
)
@click.option(
    "--local-only",
    is_flag=True,
    help="Only run jobs that don't call the Ollama server (backups, saved pages, unit detection).",
)
@click.option(
    "--embed-only",
    is_flag=True,
    help="Only run jobs that use just the embedding model (reading uploaded files, re-embedding).",
)
@with_appcontext
def worker(poll, local_only, embed_only):
    """Run queued jobs until stopped."""
    if local_only and embed_only:
        raise click.UsageError("Choose --local-only or --embed-only, not both.")
    logging.basicConfig(level=logging.INFO)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    if local_only:
        click.echo("Worker started (local jobs only).")
    elif embed_only:
        click.echo("Worker started (embedding jobs only).")
    else:
        click.echo("Worker started.")
    run_worker(
        current_app._get_current_object(),
        poll,
        stop,
        local_only=local_only,
        embed_only=embed_only,
    )


@click.command("backup")
@with_appcontext
def backup():
    """Write a backup archive now (database and source files)."""
    settings = current_app.extensions["chalkboard.settings"]
    try:
        path = create_backup(settings)
    except BackupError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Backup written to {path}.")


@click.command("restore")
@click.argument("archive", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@with_appcontext
def restore(archive):
    """Restore a backup archive into an empty database."""
    settings = current_app.extensions["chalkboard.settings"]
    try:
        restore_backup(settings, get_session(), archive)
    except BackupError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Restored {archive.name}.")
