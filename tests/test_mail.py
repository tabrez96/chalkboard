import smtplib
from email.message import EmailMessage
from typing import ClassVar

import pytest

from chalkboard import mail
from chalkboard.config import Settings


class FakeSMTP:
    instances: ClassVar[list] = []
    fail_login = False
    fail_quit = False

    def __init__(self, host, port, timeout=None, context=None):
        self.args = (host, port)
        self.calls = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def quit(self):
        self.calls.append(("quit",))
        if FakeSMTP.fail_quit:
            raise smtplib.SMTPServerDisconnected("421 bye")

    def starttls(self, context=None):
        self.calls.append(("starttls",))

    def login(self, user, password):
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"bad creds hunter2")
        self.calls.append(("login", user, password))

    def send_message(self, message):
        self.calls.append(("send", message["From"]))


class FakeSMTPSSL(FakeSMTP):
    pass


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_login = False
    FakeSMTP.fail_quit = False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)


def settings(**kwargs):
    base = {
        "smtp_host": "smtp.example.org",
        "smtp_from": "Chalkboard <chalkboard@example.org>",
    }
    return Settings(**{**base, **kwargs})


def message():
    msg = EmailMessage()
    msg["To"] = "a@example.com"
    msg.set_content("hi")
    return msg


def test_starttls_logs_in_and_sends():
    mail.send_mail(
        settings(smtp_username="user", smtp_password="pw"),
        message(),
    )
    (client,) = FakeSMTP.instances
    assert type(client) is FakeSMTP
    assert client.args == ("smtp.example.org", 587)
    assert client.calls == [
        ("starttls",),
        ("login", "user", "pw"),
        ("send", "Chalkboard <chalkboard@example.org>"),
        ("quit",),
    ]


def test_ssl_uses_smtp_ssl():
    mail.send_mail(settings(smtp_security="ssl", smtp_port=465), message())
    (client,) = FakeSMTP.instances
    assert type(client) is FakeSMTPSSL
    assert client.args == ("smtp.example.org", 465)
    assert ("starttls",) not in client.calls


def test_none_without_username_skips_tls_and_login():
    mail.send_mail(settings(smtp_security="none"), message())
    (client,) = FakeSMTP.instances
    assert [c[0] for c in client.calls] == ["send", "quit"]


def test_password_file_wins(tmp_path):
    path = tmp_path / "pw"
    path.write_text("s3cret\n")
    mail.send_mail(
        settings(
            smtp_username="user", smtp_password="other", smtp_password_file=str(path)
        ),
        message(),
    )
    assert ("login", "user", "s3cret") in FakeSMTP.instances[0].calls


def test_unreadable_password_file(tmp_path):
    with pytest.raises(mail.MailError, match="password file"):
        mail.send_mail(
            settings(smtp_username="u", smtp_password_file=str(tmp_path / "nope")),
            message(),
        )


def test_unset_host_raises_mail_error():
    with pytest.raises(mail.MailError, match="CHALKBOARD_SMTP_HOST"):
        mail.send_mail(Settings(), message())


def test_smtp_failure_becomes_mail_error():
    FakeSMTP.fail_login = True
    with pytest.raises(mail.MailError) as caught:
        mail.send_mail(
            settings(smtp_username="user", smtp_password="hunter2"), message()
        )
    assert "hunter2" not in str(caught.value)
    assert "SMTPAuthenticationError" in str(caught.value)


def test_quit_failure_after_send_is_ignored():
    FakeSMTP.fail_quit = True
    mail.send_mail(settings(smtp_security="none"), message())
    assert [c[0] for c in FakeSMTP.instances[0].calls] == ["send", "quit"]
