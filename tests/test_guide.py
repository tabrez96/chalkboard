import re
from pathlib import Path

from tests.conftest import sign_in

ROOT = Path(__file__).resolve().parent.parent

LABELS = [
    "Test connection",
    "Save",
    "Allowed websites",
    "New subject",
    "Syllabus PDF",
    "Uploads only",
    "External websites",
    "Syllabus",
    "Add syllabus PDF",
    "Choose from sources",
    "Use as syllabus",
    "See units",
    "Type the units",
    "Upload files",
    "Save page",
    "Ready",
    "Generate",
    "Coverage",
    "Ask to add it",
    "Not this term",
    "Check this",
    "Request changes",
    "Approve",
    "Import CSV",
    "Write chapter draft",
    "Approve and split into classes",
    "Today",
    "Previous",
    "Next class",
    "Your sources",
    "Not in your sources",
    "Sources + web",
    "From the web",
    "Trivia for class",
    "Edit",
    "New question",
    "Copy for the board",
]


def guide_html(client):
    response = client.get("/guide")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_guide_open_signed_out(client):
    assert "How Chalkboard works" in guide_html(client)


def test_guide_open_signed_in_without_account_data(client, teacher):
    assert sign_in(client).status_code == 302
    html = guide_html(client)
    assert teacher.email not in html
    assert 'class="sidebar' not in html
    assert f'data-theme="{teacher.theme}"' in html.split(">")[1]


def test_guide_has_sections(client):
    html = guide_html(client)
    for text in (
        "First-time setup",
        "A normal teaching day",
        "When a chapter's classes run out",
        "What the labels mean",
        "If something goes wrong",
    ):
        assert text in html
    steps = html.split('class="guide-steps"')[1].split("</ol>")[0]
    assert len(re.findall(r"<li[ >]", steps)) == 8
    for n in range(1, 9):
        assert f'<span class="chip">S0{n}</span>' in html


def test_guide_matches_guide_md(client):
    html = guide_html(client)
    guide_md = (ROOT / "design" / "guide.md").read_text()
    for label in LABELS:
        assert f"<strong>{label}</strong>" in html or f">{label}</span>" in html, label
        assert label in guide_md, label


def test_guide_uses_app_components(client):
    html = guide_html(client)
    for text in (
        'class="cite"',
        'chip chip-flag">Check this',
        'chip chip-ok">From your sources',
        'chip chip-flag">Not in your sources',
        "chip chip-web",
        "This writes version",
    ):
        assert text in html


def test_guide_buttons_and_script(client):
    html = guide_html(client)
    actions = html.split('class="guide-actions"')[1].split("</header>")[0]
    assert 'id="copy-link"' in actions
    assert 'id="print-guide"' in actions
    assert "js/guide.js" in html


def test_print_css_hides_buttons_and_sidebar():
    css = (ROOT / "chalkboard" / "static" / "css" / "app.css").read_text()
    block = css.split("@media print {")[1]
    assert ".guide-actions" in block
    assert ".sidebar" in block
    assert "display: none" in block
    assert "color-scheme: light" in block


def test_login_links_to_guide(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'href="/guide"' in html
    assert "New here? See how Chalkboard works" in html


def test_settings_links_to_guide(client, teacher):
    assert sign_in(client).status_code == 302
    html = client.get("/settings").get_data(as_text=True)
    assert 'href="/guide"' in html
    assert "Open the teacher guide" in html
