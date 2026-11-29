"""Walks a subject through the app with the fake model: empty subject, sources, approved overview, chapter, lessons."""

import io

from sqlalchemy import select

from chalkboard import jobs
from chalkboard.chapters import title_key
from chalkboard.models import PlanVersion, Student, Subject
from tests.conftest import csrf_token

SUPPORTED = {"supported": True, "reason": "It says so"}
TEXT = " ".join(["A force changes the motion of an object."] * 150)
# A two-class term: the overview gives the only chapter every class in the term.
SUBJECT_FORM = {
    "name": "Physics",
    "grade": "Class 11",
    "class_minutes": "60",
    "board": "none",
    "state_board": "",
    "days": ["1", "3"],
    "time_1": "09:00",
    "time_3": "09:00",
    "term_start": "2026-11-23",
    "term_end": "2026-11-27",
    "web_access": "uploads",
    "colour": "#0E7A64",
}
CHAPTER = "Forces"
KEY = title_key(CHAPTER)


def run_all(app):
    while jobs.run_once(app):
        pass


def post(client, page: str, path: str, **data):
    token = csrf_token(client, page)
    return client.post(path, data={"csrf_token": token, **data})


def written(prefix: str) -> dict:
    return {
        "sentences": [
            {"text": f"{prefix} says {k}.", "passages": ["P1"]} for k in (1, 2)
        ]
    }


def overview_script() -> list:
    return [
        {"chapters": [{"title": CHAPTER, "hours": 2}]},
        written("Overview"),
        SUPPORTED,
        SUPPORTED,
    ]


def chapter_script() -> list:
    return [
        {"sections": [{"title": "S1"}, {"title": "S2"}]},
        written("Section"),
        written("Section"),
        *[SUPPORTED] * 4,
    ]


def lessons_script() -> list:
    steps = {
        "steps": [
            {"text": t, "minutes": m, "passages": ["P1"]}
            for t, m in (("Warm-up", 10), ("Teach", 20), ("Practice", 20), ("Exit", 10))
        ]
    }
    return [
        {"classes": [{"title": "Class 1"}, {"title": "Class 2"}]},
        steps,
        steps,
        *[SUPPORTED] * 8,
    ]


def versions(db_session, subject, kind: str) -> list[PlanVersion]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(PlanVersion)
            .where(PlanVersion.subject_id == subject.id, PlanVersion.kind == kind)
            .order_by(PlanVersion.number)
        )
    )


def create_subject(client, db_session) -> Subject:
    r = post(client, "/subjects/new", "/subjects/new", **SUBJECT_FORM)
    assert r.status_code == 302
    return db_session.scalar(select(Subject).where(Subject.name == "Physics"))


def upload(client, subject, name: str, text: str):
    page = f"/subjects/{subject.id}/sources"
    r = client.post(
        page + "/upload",
        data={
            "csrf_token": csrf_token(client, page),
            "file": [(io.BytesIO(text.encode()), name)],
        },
        content_type="multipart/form-data",
    )
    assert r.status_code in (302, 303)


def walk(
    app, client, db_session, server, text=TEXT, notes="", change="", students=()
) -> tuple[Subject, PlanVersion]:
    subject = create_subject(client, db_session)
    if students:
        # Before any model call, so redaction knows the names.
        subject.students = [Student(name=n) for n in students]
        db_session.commit()
    upload(client, subject, "forces.txt", text)
    run_all(app)
    o = f"/subjects/{subject.id}/overview"
    server.generated = overview_script()
    post(client, o, o + "/generate")
    run_all(app)
    if change:
        server.generated = overview_script()
        post(client, o, o + "/request", version="1", change=change)
        run_all(app)
    latest = versions(db_session, subject, "overview")[-1]
    post(client, o, o + "/approve", version=str(latest.number))
    c = f"/subjects/{subject.id}/chapters"
    server.generated = chapter_script()
    post(client, c, c + "/write", chapter=KEY, title=CHAPTER, notes=notes)
    run_all(app)
    server.generated = lessons_script()
    post(client, c, c + "/approve", chapter=KEY, version="1")
    run_all(app)
    return subject, versions(db_session, subject, "lessons")[-1]
