import pytest

from chalkboard import chapters
from chalkboard.models import (
    Approval,
    Chunk,
    Citation,
    PlanItem,
    PlanVersion,
    Sentence,
    Source,
    Subject,
)

VECTOR = [0.1] * 1024


def make_source(db_session, subject, number=1):
    source = Source(
        subject_id=subject.id,
        number=number,
        name=f"s{number}.txt",
        kind="txt",
        file_path="x",
        passages=1,
    )
    db_session.add(source)
    db_session.flush()
    chunk = Chunk(source_id=source.id, position=0, text="hello", embedding=VECTOR)
    db_session.add(chunk)
    db_session.flush()
    source.chunk = chunk
    return source


def make_version(
    db_session,
    subject,
    source,
    kind,
    title=None,
    approved=False,
    number=1,
    parent=None,
    key=None,
):
    version = PlanVersion(
        subject_id=subject.id,
        kind=kind,
        number=number,
        chapter_key=key
        if key is not None
        else (chapters.title_key(title) if title and kind != "overview" else None),
        parent_version_id=parent.id if parent else None,
    )
    db_session.add(version)
    db_session.flush()
    if title:
        db_session.add(
            PlanItem(version_id=version.id, ordinal=0, kind="chapter", title=title)
        )
    sentence = Sentence(version_id=version.id, ordinal=0, text="Things move.")
    db_session.add(sentence)
    db_session.flush()
    db_session.add(
        Citation(
            sentence_id=sentence.id,
            chunk_id=source.chunk.id,
            source_number=source.number,
        )
    )
    if approved:
        db_session.add(Approval(version_id=version.id))
    db_session.flush()
    return version


@pytest.fixture
def subject(db_session, teacher):
    subject = Subject(
        teacher_id=teacher.id, name="Physics", class_minutes=60, colour="#0E7A64"
    )
    db_session.add(subject)
    db_session.flush()
    return subject


@pytest.fixture
def source(db_session, subject):
    return make_source(db_session, subject)


def other_source(db_session, subject):
    return make_source(db_session, subject, number=2)


def test_no_plans_means_empty_list(db_session, source):
    assert chapters.affected_plans(db_session, source) == []


def test_draft_versions_are_not_listed(db_session, subject, source):
    make_version(db_session, subject, source, "overview", "Motion")
    assert chapters.affected_plans(db_session, source) == []


def test_approved_overview_is_listed(db_session, subject, source):
    make_version(db_session, subject, source, "overview", "Motion", approved=True)
    assert chapters.affected_plans(db_session, source) == ["Course overview"]


def test_approved_chapter_and_its_lessons_are_listed(db_session, subject, source):
    other = other_source(db_session, subject)
    make_version(db_session, subject, other, "overview", "Motion", approved=True)
    chapter = make_version(
        db_session, subject, source, "chapter", "Motion", approved=True
    )
    make_version(db_session, subject, source, "lessons", "Motion", parent=chapter)
    assert chapters.affected_plans(db_session, source) == [
        "Chapter 1 · Motion",
        "Chapter 1 · Motion · lessons",
    ]


def test_lessons_of_unapproved_chapter_are_not_listed(db_session, subject, source):
    chapter = make_version(db_session, subject, source, "chapter", "Motion")
    make_version(db_session, subject, source, "lessons", "Motion", parent=chapter)
    assert chapters.affected_plans(db_session, source) == []


def test_two_approved_versions_give_one_line(db_session, subject, source):
    other = other_source(db_session, subject)
    make_version(db_session, subject, other, "overview", "Motion", approved=True)
    for number in (1, 2):
        make_version(
            db_session, subject, source, "chapter", "Motion", True, number=number
        )
    assert chapters.affected_plans(db_session, source) == ["Chapter 1 · Motion"]


def test_other_source_and_other_subject_are_ignored(
    db_session, subject, teacher, source
):
    other = other_source(db_session, subject)
    make_version(db_session, subject, other, "overview", "Motion", approved=True)
    elsewhere = Subject(
        teacher_id=teacher.id, name="Maths", class_minutes=60, colour="#0E7A64"
    )
    db_session.add(elsewhere)
    db_session.flush()
    theirs = make_source(db_session, elsewhere)
    make_version(db_session, elsewhere, theirs, "overview", "Motion", approved=True)
    assert chapters.affected_plans(db_session, source) == []


def test_chapter_not_in_overview_uses_its_own_title(db_session, subject, source):
    other = other_source(db_session, subject)
    make_version(db_session, subject, other, "overview", "Motion", approved=True)
    make_version(db_session, subject, source, "chapter", "Old topic", approved=True)
    assert chapters.affected_plans(db_session, source) == ["Old topic"]


def test_same_title_different_chapters_are_both_listed(db_session, subject, source):
    other = other_source(db_session, subject)
    make_version(db_session, subject, other, "overview", "Other", approved=True)
    make_version(db_session, subject, source, "chapter", "Motion", approved=True)
    make_version(
        db_session,
        subject,
        source,
        "chapter",
        "Motion",
        approved=True,
        key=chapters.added_key(1),
    )
    assert chapters.affected_plans(db_session, source) == ["Motion", "Motion"]
