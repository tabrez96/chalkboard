from sqlalchemy import exists, select

from chalkboard.models import (
    Approval,
    Chunk,
    Citation,
    Job,
    PlanVersion,
    Sentence,
    Source,
)
from tests.conftest import sign_in
from tests.rules.course import KEY, versions, walk


def approved(db_session, version):
    return db_session.scalar(select(Approval).where(Approval.version_id == version.id))


def test_empty_subject_to_approved_overview_chapter_and_lessons(
    app, client, teacher, db_session, server, data
):
    sign_in(client)
    subject, lessons = walk(app, client, db_session, server)

    (overview,) = versions(db_session, subject, "overview")
    assert approved(db_session, overview)
    assert [(i.kind, i.title) for i in overview.items] == [("chapter", "Forces")]

    (chapter,) = versions(db_session, subject, "chapter")
    assert chapter.chapter_key == KEY
    assert approved(db_session, chapter)
    assert {"S1", "S2"} <= {i.title for i in chapter.items}

    assert [(i.kind, i.title) for i in lessons.items] == [
        ("lesson", "Class 1"),
        ("lesson", "Class 2"),
    ]
    assert lessons.parent_version_id == chapter.id
    assert all(s.minutes for s in lessons.sentences)

    cited = (
        select(Citation.id)
        .join(Chunk, Chunk.id == Citation.chunk_id)
        .join(Source, Source.id == Chunk.source_id)
        .where(Citation.sentence_id == Sentence.id, Source.subject_id == subject.id)
    )
    sentences = (
        select(Sentence)
        .join(PlanVersion, PlanVersion.id == Sentence.version_id)
        .where(PlanVersion.subject_id == subject.id)
    )
    assert list(db_session.scalars(sentences.where(~exists(cited)))) == []
    assert list(db_session.scalars(sentences))

    assert set(db_session.scalars(select(Job.state))) == {"done"}

    base = f"/subjects/{subject.id}"
    for path in (
        f"{base}/overview",
        f"{base}/chapters?chapter={KEY}",
        f"{base}/today/lessons/{lessons.items[0].id}",
    ):
        assert client.get(path).status_code == 200, path
