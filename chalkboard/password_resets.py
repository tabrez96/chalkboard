import secrets
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from flask import current_app
from sqlalchemy import delete, func, select

from chalkboard import jobs, mail
from chalkboard.invites import hash_token
from chalkboard.models import PasswordReset, Teacher
from chalkboard.passwords import hash_password, normalise_email

LIFETIME = timedelta(hours=1)
WINDOW = timedelta(hours=1)
PER_EMAIL = 3
PER_IP = 10
KEEP = timedelta(days=1)
JOB_KIND = "send_password_reset"


class ResetError(Exception):
    """The message is a link state: "invalid", "used" or "expired"."""


def reset_link(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/reset/{token}"


def is_limited(session, email: str, ip: str, now: datetime) -> bool:
    since = PasswordReset.requested_at >= now - WINDOW
    by_email = session.scalar(
        select(func.count()).where(since, PasswordReset.email == email)
    )
    by_ip = session.scalar(select(func.count()).where(since, PasswordReset.ip == ip))
    return by_email >= PER_EMAIL or by_ip >= PER_IP


def request_reset(session, email: str, ip: str, now: datetime) -> PasswordReset | None:
    """Record a request and queue the email when the address has an account; the caller commits."""
    email = normalise_email(email)
    session.execute(
        delete(PasswordReset).where(PasswordReset.requested_at < now - KEEP)
    )
    if is_limited(session, email, ip, now):
        return None
    teacher = session.scalar(select(Teacher).where(Teacher.email == email))
    reset = PasswordReset(requested_at=now, email=email, ip=ip, teacher=teacher)
    session.add(reset)
    session.flush()
    if teacher is not None:
        jobs.enqueue(session, teacher.id, JOB_KIND, {"reset_id": reset.id})
    return reset


def build_email(reset: PasswordReset, link: str) -> EmailMessage:
    message = EmailMessage()
    message["To"] = reset.teacher.email
    message["Subject"] = "Reset your Chalkboard password"
    message.set_content(
        f"Someone asked to reset the password for your Chalkboard account ({reset.teacher.email}).\n\n"
        f"Set a new password here:\n{link}\n\n"
        "The link works once and expires in 1 hour.\n"
        "If you didn't ask for this, you can ignore this email: your password stays the same.\n"
    )
    return message


@jobs.register(JOB_KIND, needs_ollama=False)
def send_reset_email(ctx: jobs.JobContext) -> None:
    reset = ctx.session.get(PasswordReset, ctx.payload["reset_id"])
    if (
        reset is None
        or reset.teacher is None
        or reset.sent_at is not None
        or reset.used_at is not None
    ):
        return
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    reset.token_hash = hash_token(token)
    reset.sent_at = now
    reset.expires_at = now + LIFETIME
    ctx.session.flush()
    base_url = current_app.extensions["chalkboard.settings"].base_url
    try:
        mail.deliver(build_email(reset, reset_link(base_url, token)))
    except mail.MailError as exc:
        raise jobs.JobFailed(str(exc)) from exc


def find_by_token(session, token: str) -> PasswordReset | None:
    return session.scalar(
        select(PasswordReset).where(PasswordReset.token_hash == hash_token(token))
    )


def link_state(reset: PasswordReset | None, now: datetime) -> str:
    if reset is None or reset.teacher_id is None or reset.expires_at is None:
        return "invalid"
    if reset.used_at is not None:
        return "used"
    if now >= reset.expires_at:
        return "expired"
    return "ok"


def complete_reset(
    session, reset: PasswordReset, password: str, now: datetime
) -> Teacher:
    """Set the password, end every other session and use up the teacher's links; the caller commits."""
    locked = session.scalar(
        select(PasswordReset)
        .where(
            PasswordReset.id == reset.id,
            PasswordReset.token_hash == reset.token_hash,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    state = link_state(locked, now)
    if state != "ok":
        raise ResetError(state)
    teacher = locked.teacher
    teacher.password_hash = hash_password(password)
    teacher.session_epoch += 1
    for other in session.scalars(
        select(PasswordReset).where(
            PasswordReset.teacher_id == teacher.id, PasswordReset.used_at.is_(None)
        )
    ):
        other.used_at = now
    session.flush()
    return teacher
