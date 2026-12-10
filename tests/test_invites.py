import html as htmllib
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from chalkboard import invites, mail
from chalkboard.models import Invite, Teacher
from tests.conftest import csrf_token, sign_in

LINK = re.compile(r"http://localhost:8000/invite/([\w-]+)")


@pytest.fixture
def owner_client(client, owner):
    sign_in(client)
    return client


def page(response) -> str:
    return htmllib.unescape(response.get_data(as_text=True))


def post(client, path, **data):
    return client.post(
        path, data={"csrf_token": csrf_token(client, "/settings"), **data}
    )


def send(client, email="new@example.com"):
    return post(client, "/settings/invites", email=email)


def token_of(message) -> str:
    return LINK.search(message.get_content()).group(1)


def test_owner_sees_invites_card(owner_client):
    html = page(owner_client.get("/settings"))
    assert 'id="invites-title"' in html
    assert "No open invites." in html


def test_non_owner_has_no_invites_card(client, teacher):
    sign_in(client)
    assert "Invites" not in page(client.get("/settings"))


def test_non_owner_invite_routes_404(client, teacher, db_session):
    invite = Invite(
        email="x@example.com",
        token_hash="h" * 64,
        sent_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + invites.LIFETIME,
    )
    db_session.add(invite)
    db_session.commit()
    sign_in(client)
    assert send(client).status_code == 404
    assert post(client, f"/settings/invites/{invite.id}/resend").status_code == 404
    assert post(client, f"/settings/invites/{invite.id}/cancel").status_code == 404


def test_send_invite_emails_link(owner_client, outbox, db_session):
    response = send(owner_client, " New@Example.com ")
    assert response.status_code == 302
    (message,) = outbox
    assert message["To"] == "new@example.com"
    token = token_of(message)
    invite = db_session.scalar(select(Invite))
    assert invite.token_hash == invites.hash_token(token)
    assert token not in invite.token_hash
    assert invite.expires_at == invite.sent_at + timedelta(days=7)
    assert "Aamina invited you" in message.get_content()
    html = page(owner_client.get("/settings"))
    assert "Invite sent to new@example.com." in html
    assert "Expires" in html


def test_invalid_email_rejected(owner_client, outbox):
    response = send(owner_client, "not-an-email")
    assert response.status_code == 400
    assert "name@school.org" in page(response)
    assert outbox == []


def test_send_invite_existing_account_rejected(owner_client, outbox):
    response = send(owner_client, "aamina@example.com")
    assert response.status_code == 400
    assert "already has an account" in page(response)
    assert outbox == []


def test_send_twice_rotates_link(owner_client, outbox, db_session):
    send(owner_client)
    send(owner_client)
    assert len(db_session.scalars(select(Invite)).all()) == 1
    first, second = (token_of(m) for m in outbox)
    assert "isn't valid" in page(owner_client.get(f"/invite/{first}"))
    assert "Join Chalkboard" in page(owner_client.get(f"/invite/{second}"))


def test_mail_failure_saves_nothing(owner_client, app, db_session):
    def broken(message):
        raise mail.MailError("Email isn't set up on this server.")

    app.extensions["chalkboard.mailer"] = broken
    response = send(owner_client)
    assert response.status_code == 400
    assert "Email isn't set up" in page(response)
    assert db_session.scalar(select(Invite)) is None


def accept(client, token, **data):
    body = {"name": "Sam", "password": "longpassword", "confirm": "longpassword"}
    body.update(data)
    return client.post(
        f"/invite/{token}",
        data={"csrf_token": csrf_token(client, f"/invite/{token}"), **body},
    )


def invited_token(owner_client, outbox):
    send(owner_client)
    token = token_of(outbox[-1])
    owner_client.post(
        "/logout", data={"csrf_token": csrf_token(owner_client, "/settings")}
    )
    return token


def test_accept_invite_creates_account_and_signs_in(owner_client, outbox, db_session):
    token = invited_token(owner_client, outbox)
    response = accept(owner_client, token)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/subjects")
    assert response.headers["Referrer-Policy"] == "no-referrer"
    teacher = db_session.scalar(
        select(Teacher).where(Teacher.email == "new@example.com")
    )
    assert teacher.name == "Sam"
    assert not teacher.is_owner
    assert owner_client.get("/subjects").status_code == 200
    assert "already been used" in page(owner_client.get(f"/invite/{token}"))


@pytest.mark.parametrize(
    "data, message",
    [
        ({"password": "short", "confirm": "short"}, "at least 8"),
        ({"confirm": "different1"}, "don't match"),
        ({"name": "  "}, "Enter your name"),
    ],
)
def test_accept_validation(owner_client, outbox, db_session, data, message):
    token = invited_token(owner_client, outbox)
    response = accept(owner_client, token, **data)
    assert response.status_code == 400
    assert message in page(response)
    assert (
        db_session.scalar(select(Teacher).where(Teacher.email == "new@example.com"))
        is None
    )


def set_state(db_session, **values):
    invite = db_session.scalar(select(Invite))
    for key, value in values.items():
        setattr(invite, key, value)
    db_session.commit()


@pytest.mark.parametrize(
    "change, status, text",
    [
        ({"accepted_at": datetime.now(UTC)}, 410, "already been used"),
        (
            {"expires_at": datetime.now(UTC) - timedelta(minutes=1)},
            410,
            "has expired",
        ),
        ({"cancelled_at": datetime.now(UTC)}, 410, "was cancelled"),
    ],
)
def test_unusable_link(owner_client, outbox, db_session, change, status, text):
    token = invited_token(owner_client, outbox)
    set_state(db_session, **change)
    response = owner_client.get(f"/invite/{token}")
    html = page(response)
    assert response.status_code == status
    assert text in html
    assert "<form" not in html
    assert token not in html


def test_unknown_link(client):
    response = client.get("/invite/nonsense")
    assert response.status_code == 404
    assert "isn't valid" in page(response)
    assert "<form" not in page(response)


def test_link_used_when_account_exists(owner_client, outbox, db_session):
    token = invited_token(owner_client, outbox)
    db_session.add(Teacher(email="new@example.com", name="N", password_hash="x"))
    db_session.commit()
    assert owner_client.get(f"/invite/{token}").status_code == 410


def test_resend_and_cancel(owner_client, outbox, db_session):
    send(owner_client)
    invite = db_session.scalar(select(Invite))
    post(owner_client, f"/settings/invites/{invite.id}/resend")
    assert len(outbox) == 2
    assert token_of(outbox[0]) != token_of(outbox[1])
    post(owner_client, f"/settings/invites/{invite.id}/cancel")
    html = page(owner_client.get("/settings"))
    assert "Cancelled the invite to new@example.com." in html
    assert "No open invites." in html
    assert (
        post(owner_client, f"/settings/invites/{invite.id}/cancel").status_code == 404
    )


def test_resend_mail_failure_keeps_old_link(owner_client, app, outbox, db_session):
    send(owner_client)
    old = token_of(outbox[0])
    invite = db_session.scalar(select(Invite))

    def broken(message):
        raise mail.MailError(
            "Couldn't send the email (OSError). Check the SMTP settings."
        )

    app.extensions["chalkboard.mailer"] = broken
    response = post(owner_client, f"/settings/invites/{invite.id}/resend")
    assert response.status_code == 302
    assert "Couldn't send the email" in page(owner_client.get("/settings"))
    assert owner_client.get(f"/invite/{old}").status_code == 200


def test_expired_invite_shows_chip(owner_client, db_session):
    send(owner_client)
    set_state(db_session, expires_at=datetime.now(UTC) - timedelta(days=1))
    assert "Expired" in page(owner_client.get("/settings"))


def test_no_signup_route(client):
    assert client.get("/signup").status_code == 404
    assert client.get("/register").status_code == 404
    html = page(client.get("/login"))
    assert "sign up" not in html.lower()
    assert "Sign up" not in html


def test_build_email_without_inviter():
    invite = Invite(
        email="a@example.com",
        expires_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
    body = invites.build_email(invite, "http://x/invite/t", None).get_content()
    assert body.startswith("You're invited to Chalkboard.")
    assert "20 Dec 2026" in body


@pytest.mark.parametrize(
    "email", ["a@x.org,b@x.org", "a@x.org;b@x.org", "<a@x.org>", "a@b@x.org"]
)
def test_multiple_addresses_rejected(owner_client, outbox, email):
    response = send(owner_client, email)
    assert response.status_code == 400
    assert "name@school.org" in page(response)
    assert outbox == []


def make_invite(db_session, outbox):
    sent = []
    now = datetime.now(UTC)
    invite = invites.send_invite(
        db_session, "new@example.com", None, "http://x", sent.append, now
    )
    db_session.commit()
    return invite, now


def test_accept_rejects_link_replaced_during_race(db_session, outbox):
    invite, now = make_invite(db_session, outbox)
    # Another request resends after this one loaded the invite.
    assert invite.token_hash
    db_session.execute(
        Invite.__table__.update().values(token_hash=invites.hash_token("newer")),
        execution_options={"synchronize_session": False},
    )
    with pytest.raises(invites.InviteError, match="invalid"):
        invites.accept_invite(db_session, invite, "Sam", "longpassword", now)


def test_accept_rejects_link_cancelled_during_race(db_session, outbox):
    invite, now = make_invite(db_session, outbox)
    db_session.execute(
        Invite.__table__.update().values(cancelled_at=now),
        execution_options={"synchronize_session": False},
    )
    with pytest.raises(invites.InviteError, match="cancelled"):
        invites.accept_invite(db_session, invite, "Sam", "longpassword", now)


def test_first_accepted_account_is_owner(db_session, outbox):
    invite, now = make_invite(db_session, outbox)
    teacher = invites.accept_invite(db_session, invite, "Sam", "longpassword", now)
    assert teacher.is_owner


def test_concurrent_send_becomes_invite_error(db_session, outbox, monkeypatch):
    make_invite(db_session, outbox)
    # The other request committed after this one looked for an open invite.
    monkeypatch.setattr(invites, "open_invites", lambda session: [])
    with pytest.raises(invites.InviteError, match="just sent"):
        invites.send_invite(
            db_session,
            "new@example.com",
            None,
            "http://x",
            lambda m: None,
            datetime.now(UTC),
        )
