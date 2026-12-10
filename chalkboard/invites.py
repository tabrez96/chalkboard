import hashlib
import secrets
from datetime import datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from chalkboard.models import Invite, Teacher
from chalkboard.passwords import hash_password, normalise_email

LIFETIME = timedelta(days=7)
EMAIL_MESSAGE = "Enter an email address like name@school.org"
EMAIL_FORBIDDEN = set(',;<>"()')


class InviteError(Exception):
    """The message is shown as is."""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite_link(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/invite/{token}"


def open_invites(session) -> list[Invite]:
    return list(
        session.scalars(
            select(Invite)
            .where(Invite.accepted_at.is_(None), Invite.cancelled_at.is_(None))
            .order_by(Invite.email)
        )
    )


def is_expired(invite: Invite, now: datetime) -> bool:
    return now >= invite.expires_at


def build_email(invite: Invite, link: str, inviter_name: str | None) -> EmailMessage:
    d = invite.expires_at
    opening = (
        f"{inviter_name} invited you to Chalkboard."
        if inviter_name
        else "You're invited to Chalkboard."
    )
    message = EmailMessage()
    message["To"] = invite.email
    message["Subject"] = "You're invited to Chalkboard"
    message.set_content(
        f"{opening}\n\n"
        f"Set your name and password here:\n{link}\n\n"
        f"The link works once and expires on {d.day} {d:%b %Y}.\n"
        "If you weren't expecting this email, you can ignore it.\n"
    )
    return message


def _rotate(invite: Invite, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    invite.token_hash = hash_token(token)
    invite.sent_at = now
    invite.expires_at = now + LIFETIME
    return token


def _send(session, invite, base_url, deliver, now, inviter_name) -> None:
    token = _rotate(invite, now)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise InviteError(f"An invite to {invite.email} was just sent") from exc
    deliver(build_email(invite, invite_link(base_url, token), inviter_name))


def send_invite(
    session,
    email: str,
    inviter: Teacher | None,
    base_url: str,
    deliver,
    now: datetime,
) -> Invite:
    email = normalise_email(email)
    if (
        email.count("@") != 1
        or any(c.isspace() or c in EMAIL_FORBIDDEN for c in email)
        or len(email) > 254
    ):
        raise InviteError(EMAIL_MESSAGE)
    if session.scalar(select(Teacher.id).where(Teacher.email == email)) is not None:
        raise InviteError(f"{email} already has an account")
    invite = next((i for i in open_invites(session) if i.email == email), None)
    if invite is None:
        invite = Invite(email=email, invited_by=inviter)
        session.add(invite)
    name = inviter.name if inviter else None
    if invite.invited_by is not None and inviter is None:
        name = invite.invited_by.name
    _send(session, invite, base_url, deliver, now, name)
    return invite


def resend_invite(session, invite: Invite, base_url: str, deliver, now: datetime):
    name = invite.invited_by.name if invite.invited_by else None
    _send(session, invite, base_url, deliver, now, name)


def cancel_invite(session, invite: Invite, now: datetime) -> None:
    if invite.accepted_at is None and invite.cancelled_at is None:
        invite.cancelled_at = now


def find_by_token(session, token: str) -> Invite | None:
    return session.scalar(select(Invite).where(Invite.token_hash == hash_token(token)))


def link_state(session, invite: Invite | None, now: datetime) -> str:
    if invite is None:
        return "invalid"
    if invite.accepted_at is not None:
        return "used"
    if invite.cancelled_at is not None:
        return "cancelled"
    if is_expired(invite, now):
        return "expired"
    if session.scalar(select(Teacher.id).where(Teacher.email == invite.email)):
        return "used"
    return "ok"


def accept_invite(
    session, invite: Invite, name: str, password: str, now: datetime
) -> Teacher:
    locked = session.scalar(
        select(Invite)
        .where(Invite.id == invite.id, Invite.token_hash == invite.token_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    state = link_state(session, locked, now)
    if state != "ok":
        raise InviteError(state)
    first = session.scalar(select(func.count()).select_from(Teacher)) == 0
    teacher = Teacher(
        email=locked.email,
        name=name.strip(),
        password_hash=hash_password(password),
        is_owner=first,
    )
    session.add(teacher)
    locked.accepted_at = now
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise InviteError("used") from exc
    return teacher
