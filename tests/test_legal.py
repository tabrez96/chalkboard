import pytest

from tests.conftest import sign_in


@pytest.fixture
def contact(app):
    return app.extensions["chalkboard.settings"]


def test_terms_and_privacy_public(client):
    assert client.get("/terms").status_code == 200
    assert client.get("/privacy").status_code == 200


def test_privacy_says_what_matters(client):
    html = client.get("/privacy").get_data(as_text=True)
    for text in (
        "Student names never reach the AI",
        "owner's servers",
        "Download my data",
        "your whole account",
    ):
        assert text in html


def test_terms_says_free_invite_only(client):
    html = client.get("/terms").get_data(as_text=True)
    assert "Chalkboard is free" in html
    assert "invite-only" in html


def test_contact_email_shown(client, contact, monkeypatch):
    monkeypatch.setattr(contact, "contact_email", "help@example.org")
    for path in ("/terms", "/privacy"):
        assert "mailto:help@example.org" in client.get(path).get_data(as_text=True)


def test_contact_fallback(client, contact, monkeypatch):
    monkeypatch.setattr(contact, "contact_email", "")
    for path in ("/terms", "/privacy"):
        html = client.get(path).get_data(as_text=True)
        assert "ask the person who invited you" in html
        assert "mailto:" not in html


def test_login_links_to_terms_and_privacy(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'href="/terms"' in html
    assert 'href="/privacy"' in html


def test_sidebar_links_to_terms_and_privacy(client, teacher):
    sign_in(client)
    html = client.get("/settings").get_data(as_text=True)
    foot = html[html.index("sidebar-foot") :]
    assert 'href="/terms"' in foot
    assert 'href="/privacy"' in foot
