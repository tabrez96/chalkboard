import httpx
import pytest
from sqlalchemy import func, select

from chalkboard.models import AllowedSite, Source
from chalkboard.sources import PAGE_RESOLVER_KEY, PAGE_TRANSPORT_KEY
from tests.rules.course import run_all
from tests.test_save_page import Pages, article, save, signed_in, subject, web

# Reuse the page-saving tests' fixtures.
fixtures = (signed_in, subject, web)


def source_count(db_session):
    return db_session.scalar(select(func.count()).select_from(Source))


@pytest.mark.parametrize(
    "link", ["https://evil.example/x", "https://khanacademy.org/x"]
)
def test_save_page_never_fetches_a_disallowed_domain(
    signed_in, subject, web, db_session, teacher, link
):
    # Allowed in Settings, but not ticked for the subject.
    db_session.add(AllowedSite(teacher_id=teacher.id, domain="khanacademy.org"))
    db_session.commit()
    response = save(signed_in, subject, link)
    assert response.status_code == 422
    assert web.seen == []
    assert source_count(db_session) == 0


def test_redirect_to_disallowed_domain_is_never_requested(
    app, signed_in, subject, data, server, db_session
):
    transport = Pages(
        httpx.Response(302, headers={"location": "https://evil.example/"}), article()
    )
    app.extensions[PAGE_TRANSPORT_KEY] = transport
    app.extensions[PAGE_RESOLVER_KEY] = lambda host, port: ["93.184.216.34"]
    save(signed_in, subject, "https://openstax.org/a")
    run_all(app)
    assert [r.url.host for r in transport.seen] == ["openstax.org"]


def test_uploads_only_subject_fetches_nothing(signed_in, subject, web, db_session):
    subject.web_access = "uploads"
    db_session.commit()
    response = save(signed_in, subject, "https://openstax.org/a")
    assert response.status_code == 400
    assert web.seen == []
