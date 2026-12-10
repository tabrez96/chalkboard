import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app

from chalkboard.config import Settings


class MailError(Exception):
    """The message is shown to the owner as is."""


def smtp_password(settings: Settings) -> str:
    if settings.smtp_password_file:
        try:
            with open(settings.smtp_password_file, encoding="utf-8") as handle:
                return handle.read().rstrip("\r\n")
        except OSError as exc:
            raise MailError("Couldn't read the SMTP password file.") from exc
    return settings.smtp_password


def send_mail(settings: Settings, message: EmailMessage) -> None:
    if not settings.smtp_host or not settings.smtp_from:
        raise MailError(
            "Email isn't set up on this server. "
            "Set CHALKBOARD_SMTP_HOST and CHALKBOARD_SMTP_FROM."
        )
    if message["From"] is None:
        message["From"] = settings.smtp_from
    host, port = settings.smtp_host, settings.smtp_port
    try:
        if settings.smtp_security == "ssl":
            client = smtplib.SMTP_SSL(
                host, port, timeout=15, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(host, port, timeout=15)
        try:
            if settings.smtp_security == "starttls":
                client.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                client.login(settings.smtp_username, smtp_password(settings))
            client.send_message(message)
        finally:
            # Once the message is accepted, a failing QUIT must not fail the send.
            try:
                client.quit()
            except smtplib.SMTPException, OSError:
                pass
    except (smtplib.SMTPException, OSError) as exc:
        # Never include the server's reply: it can echo credentials.
        raise MailError(
            f"Couldn't send the email ({type(exc).__name__}). Check the SMTP settings."
        ) from exc


def deliver(message: EmailMessage) -> None:
    current_app.extensions["chalkboard.mailer"](message)
