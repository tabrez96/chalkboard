import html
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from chalkboard import jobs, mail, password_resets
from chalkboard.invites import hash_token
from chalkboard.models import Job, PasswordReset, Teacher
from chalkboard.passwords import MIN_LENGTH, verify_password
from tests.conftest import csrf_token, sign_in

LINK = re.compile(r"http://localhost:8000/reset/([\w-]+)")
SENT = "If that address has an account, we sent a link."


def forgot(client, email="aamina@example.com", ip="10.0.0.1"):
    return client.post(
        "/forgot-password",
        data={"email": email, "csrf_token": csrf_token(client, "/forgot-password")},
        environ_base={"REMOTE_ADDR": ip},
    )


def run_jobs(app):
    while jobs.run_once(app, local_only=True):
        pass


def token_of(message) -> str:
    return LINK.search(message.get_content()).group(1)


def request_link(app, client, outbox):
    forgot(client)
    run_jobs(app)
    return token_of(outbox[-1])


def use_link(client, token, password="a brand new pass", confirm=None):
    return client.post(
        f"/reset/{token}",
        data={
            "password": password,
            "confirm": confirm if confirm is not None else password,
            "csrf_token": csrf_token(client, "/forgot-password"),
        },
    )


def count(db_session, model) -> int:
    return db_session.scalar(select(func.count()).select_from(model))


def test_login_page_links_to_forgot_password(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'href="/forgot-password"' in html
    assert "flask reset-password" not in html


def test_forgot_page_renders(client):
    response = client.get("/forgot-password")
    assert response.status_code == 200
    assert 'name="email"' in response.get_data(as_text=True)


def test_known_email_sends_link(app, client, teacher, db_session, outbox):
    response = forgot(client, " Aamina@Example.COM ")
    assert response.status_code == 200
    assert SENT in response.get_data(as_text=True)
    assert outbox == []
    run_jobs(app)
    (message,) = outbox
    assert message["To"] == "aamina@example.com"
    token = token_of(message)
    reset = db_session.scalar(select(PasswordReset))
    assert reset.token_hash == hash_token(token)
    assert reset.expires_at - reset.sent_at == timedelta(hours=1)
    assert token not in str(reset.__dict__.values())
    assert token not in str(db_session.scalar(select(Job)).payload)


def test_unknown_email_same_response(app, client, teacher, db_session, outbox):
    known = forgot(client)
    unknown = forgot(client, "nobody@example.com")
    assert unknown.status_code == known.status_code == 200
    assert SENT in unknown.get_data(as_text=True)
    assert count(db_session, Job) == 1
    run_jobs(app)
    assert len(outbox) == 1
    row = db_session.scalar(
        select(PasswordReset).where(PasswordReset.email == "nobody@example.com")
    )
    assert row.teacher_id is None


def test_empty_email_shows_error(client, db_session):
    response = forgot(client, "  ")
    assert response.status_code == 400
    assert "Enter your email" in response.get_data(as_text=True)
    assert count(db_session, PasswordReset) == 0


def test_rate_limit_per_email(client, teacher, db_session):
    for _ in range(4):
        response = forgot(client)
        assert SENT in response.get_data(as_text=True)
    assert count(db_session, PasswordReset) == 3
    assert count(db_session, Job) == 3


def test_rate_limit_per_ip(client, db_session):
    for n in range(11):
        assert forgot(client, f"u{n}@example.com").status_code == 200
    assert count(db_session, PasswordReset) == 10
    forgot(client, "other@example.com", ip="10.0.0.2")
    assert count(db_session, PasswordReset) == 11


def test_rate_limit_window_passes(db_session, teacher):
    now = datetime.now(UTC)
    for _ in range(3):
        assert password_resets.request_reset(db_session, teacher.email, "1.1.1.1", now)
    assert not password_resets.request_reset(db_session, teacher.email, "1.1.1.1", now)
    later = now + timedelta(minutes=61)
    assert password_resets.request_reset(db_session, teacher.email, "1.1.1.1", later)


def test_old_rows_pruned(db_session):
    now = datetime.now(UTC)
    db_session.add(
        PasswordReset(
            requested_at=now - timedelta(days=2), email="old@example.com", ip="1.1.1.1"
        )
    )
    db_session.flush()
    password_resets.request_reset(db_session, "new@example.com", "1.1.1.1", now)
    emails = list(db_session.scalars(select(PasswordReset.email)))
    assert emails == ["new@example.com"]


def test_reset_link_sets_password_and_signs_in(app, client, teacher, outbox):
    token = request_link(app, client, outbox)
    assert "aamina@example.com" in client.get(f"/reset/{token}").get_data(as_text=True)
    response = use_link(client, token)
    assert response.status_code == 302
    assert client.get("/subjects").status_code == 200
    other = app.test_client()
    assert sign_in(other).status_code == 401
    assert sign_in(other, password="a brand new pass").status_code == 302


@pytest.mark.parametrize(
    ("password", "confirm", "message"),
    [
        ("x" * (MIN_LENGTH - 1), None, f"Use at least {MIN_LENGTH} characters"),
        ("a brand new pass", "different pass!", "The passwords don't match"),
    ],
)
def test_reset_validation(
    app, client, teacher, db_session, outbox, password, confirm, message
):
    token = request_link(app, client, outbox)
    response = use_link(client, token, password, confirm)
    assert response.status_code == 400
    assert message in html.unescape(response.get_data(as_text=True))
    db_session.refresh(teacher)
    assert verify_password(teacher.password_hash, "correct horse")


def test_reset_ends_other_sessions(app, client, teacher, outbox):
    other = app.test_client()
    sign_in(other)
    assert other.get("/subjects").status_code == 200
    token = request_link(app, client, outbox)
    use_link(client, token)
    assert other.get("/subjects").status_code == 302
    assert client.get("/subjects").status_code == 200


def test_link_works_once(app, client, teacher, outbox, db_session):
    forgot(client)
    forgot(client)
    run_jobs(app)
    first, second = (token_of(m) for m in outbox)
    assert use_link(client, first).status_code == 302
    for token in (first, second):
        response = client.get(f"/reset/{token}")
        assert response.status_code == 410
        assert "already been used" in response.get_data(as_text=True)


def test_expired_link(app, client, teacher, db_session, outbox):
    token = request_link(app, client, outbox)
    reset = db_session.scalar(select(PasswordReset))
    reset.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    response = client.get(f"/reset/{token}")
    assert response.status_code == 410
    assert "has expired" in response.get_data(as_text=True)
    assert use_link(client, token).status_code == 410
    db_session.refresh(teacher)
    assert verify_password(teacher.password_hash, "correct horse")


def test_complete_reset_rejects_stale_link(app, client, teacher, db_session, outbox):
    request_link(app, client, outbox)
    reset = db_session.scalar(select(PasswordReset))
    reset.used_at = datetime.now(UTC)
    db_session.flush()
    with pytest.raises(password_resets.ResetError, match="used"):
        password_resets.complete_reset(
            db_session, reset, "whatever long", reset.used_at
        )


def test_unknown_link(client):
    response = client.get("/reset/nonsense")
    assert response.status_code == 404
    assert "isn't valid" in response.get_data(as_text=True).replace("&#39;", "'")


def test_reset_page_has_no_referrer(app, client, teacher, outbox):
    token = request_link(app, client, outbox)
    response = client.get(f"/reset/{token}")
    assert response.headers["Referrer-Policy"] == "no-referrer"


def test_mail_failure_stores_no_token(app, client, teacher, db_session):
    def broken(message):
        raise mail.MailError("Email isn't set up on this server.")

    app.extensions["chalkboard.mailer"] = broken
    assert SENT in forgot(client).get_data(as_text=True)
    run_jobs(app)
    assert db_session.scalar(select(Job)).state == "failed"
    reset = db_session.scalar(select(PasswordReset))
    db_session.refresh(reset)
    assert reset.token_hash is None


def test_send_job_is_idempotent(app, client, teacher, outbox, db_session):
    forgot(client)
    run_jobs(app)
    assert len(outbox) == 1
    job = db_session.scalar(select(Job))
    with app.app_context():
        ctx = jobs.JobContext(
            session=db_session, job=job, teacher=teacher, claim=job.claims
        )
        password_resets.send_reset_email(ctx)
    assert len(outbox) == 1


def test_cli_reset_password_ends_sessions(app, client, teacher):
    sign_in(client)
    assert client.get("/subjects").status_code == 200
    result = app.test_cli_runner().invoke(
        args=["reset-password", "--email", "aamina@example.com"],
        input="brand new pass\nbrand new pass\n",
    )
    assert result.exit_code == 0
    assert client.get("/subjects").status_code == 302


def test_existing_session_without_epoch_stays_signed_in(client, teacher):
    with client.session_transaction() as session:
        session["teacher_id"] = teacher.id
    assert client.get("/subjects").status_code == 200


def test_signed_in_teacher_model_has_epoch(teacher):
    assert isinstance(teacher, Teacher) and teacher.session_epoch == 0


def test_rehash_does_not_overwrite_a_reset(
    app, client, teacher, db_session, monkeypatch
):
    from argon2 import PasswordHasher
    from sqlalchemy import update

    from chalkboard import auth
    from chalkboard.db import get_session
    from chalkboard.passwords import hash_password

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(
        "correct horse"
    )
    teacher.password_hash = weak
    db_session.commit()
    teacher_id = teacher.id
    reset_hash = hash_password("a brand new pass")
    real_verify = auth.verify_password

    def verify_then_reset(stored, password):
        ok = real_verify(stored, password)
        # A reset commits its new hash after the login verified the old one.
        get_session().execute(
            update(Teacher)
            .where(Teacher.id == teacher_id)
            .values(password_hash=reset_hash)
            .execution_options(synchronize_session=False)
        )
        return ok

    monkeypatch.setattr(auth, "verify_password", verify_then_reset)
    sign_in(client, "aamina@example.com", "correct horse")
    monkeypatch.setattr(auth, "verify_password", real_verify)
    old = sign_in(app.test_client(), "aamina@example.com", "correct horse")
    new = sign_in(app.test_client(), "aamina@example.com", "a brand new pass")
    assert (old.status_code, new.status_code) == (401, 302)


def test_overlong_email_is_rejected_without_a_row(client, db_session):
    response = forgot(client, "a" * 250 + "@x.io")
    assert response.status_code == 400
    assert "Enter a valid email" in response.get_data(as_text=True)
    assert count(db_session, PasswordReset) == 0
