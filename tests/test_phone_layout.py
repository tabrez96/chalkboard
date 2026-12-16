import re
from pathlib import Path

CSS = (
    Path(__file__).resolve().parent.parent / "chalkboard" / "static" / "css" / "app.css"
)


def phone_block():
    css = CSS.read_text()
    return css.split("@media (max-width: 600px) {")[1].split("@media print {")[0]


def test_phone_block_exists_before_print():
    css = CSS.read_text()
    assert "@media (max-width: 600px) {" in css
    assert css.index("@media (max-width: 600px) {") < css.index("@media print {")


def test_phone_sources_rules():
    block = phone_block()
    for text in (
        ".no-syllabus-actions",
        ".add-row",
        ".source-table td:nth-child(3)",
        ".source-table td:nth-child(4)",
        "display: none",
        ".source-actions",
        ".source-status-inline",
        "white-space: normal",
    ):
        assert text in block
    notice_actions = block.split(".no-syllabus-actions {")[1].split("}")[0]
    assert "flex-basis: 100%" in notice_actions
    inline = block.split(".source-status-inline {")[1].split("}")[0]
    assert "display: block" in inline
    assert "border-radius: 9px" in inline


def test_phone_hides_from_and_status_columns():
    block = re.sub(r"/\*.*?\*/", "", phone_block(), flags=re.DOTALL)
    hide_rule = block.split("{\n    display: none;")[0].split("}")[-1]
    selectors = {s.strip() for s in hide_rule.split(",") if s.strip()}
    for column in (3, 4):
        for cell in ("th", "td"):
            assert f".source-table {cell}:nth-child({column})" in selectors


def test_phone_coming_up_rules():
    block = re.sub(r"/\*.*?\*/", "", phone_block(), flags=re.DOTALL)
    assert (
        ".coming-table th:nth-child(4),\n  .coming-table td:nth-child(4) {\n"
        "    display: none;"
    ) in block
    wrap = block.split(".coming-table td:nth-child(3) {")[1].split("}")[0]
    assert "overflow-wrap: anywhere" in wrap
    chip = block.split(".coming-table .chip {")[1].split("}")[0]
    assert "white-space: nowrap" in chip
    assert ".coming-table th:nth-child(5)" not in block
    assert ".coming-table th:nth-child(3)" not in block


def test_inline_status_hidden_on_desktop():
    css = CSS.read_text()
    rule = ".source-status-inline {\n  display: none;"
    assert rule in css
    assert css.index(rule) < css.index("@media (max-width: 600px) {")


def test_phone_settings_rules():
    block = phone_block()
    for text in (
        ".delete-row",
        "grid-template-columns: minmax(0, 1fr)",
        ".settings-grid .card",
        "max-width: none",
    ):
        assert text in block


def test_narrow_tracks_do_not_expand():
    css = CSS.read_text()
    block = css.split("@media (max-width: 900px) {")[1].split("@media")[0]
    assert ".shell" in block
    assert "grid-template-columns: minmax(0, 1fr);" in block
    assert (
        ".shell,\n  .shell.is-collapsed {\n    grid-template-columns: 1fr;" not in block
    )
    assert ".settings-grid {\n    grid-template-columns: 1fr;" not in block


def test_compact_bar_rules():
    css = CSS.read_text()
    block = css.split("@media (max-width: 900px) {")[1].split("@media")[0]
    assert ".shell" in block
    for text in (
        ".sidebar-head .sidebar-collapse {",
        ".sidebar[data-menu] .sidebar-body",
        '.sidebar[data-menu="open"] .sidebar-body',
        ".sidebar[data-menu] .menu-btn",
        "position: sticky",
    ):
        assert text in block
    assert "position: static" not in block


def test_sidebar_body_is_contents_on_desktop():
    css = CSS.read_text()
    assert ".sidebar-body {\n  display: contents;" in css
    assert ".icon-btn.menu-btn {\n  display: none;" in css


def test_rail_rules_are_desktop_only():
    css = CSS.read_text()
    for selector in (".is-collapsed .label", ".is-collapsed .switcher-panel"):
        positions = [m.start() for m in re.finditer(re.escape(selector), css)]
        assert positions
        for pos in positions:
            medias = re.findall(r"@media [^{]*\{", css[:pos])
            assert medias[-1] == "@media (min-width: 901px) {"
