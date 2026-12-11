import json
import zipfile
from datetime import datetime, time

import pytest
from sqlalchemy import delete, select

from chalkboard import data_deletion, jobs, my_data
from chalkboard.models import (
    Approval,
    Chunk,
    Citation,
    ClassTime,
    Job,
    PlanItem,
    PlanVersion,
    Sentence,
    Source,
    Student,
    Subject,
    Teacher,
)
from chalkboard.passwords import hash_password
from tests.conftest import csrf_token, sign_in

VECTOR = [0.1] * 1024


@pytest.fixture
def data(app, tmp_path, monkeypatch):
    path = tmp_path / "data"
    monkeypatch.setattr(app.extensions["chalkboard.settings"], "data_dir", path)
    (path / "sources").mkdir(parents=True)
    return path


@pytest.fixture
def folder(app, tmp_path, monkeypatch):
    path = tmp_path / "backups"
    monkeypatch.setattr(app.extensions["chalkboard.settings"], "backup_dir", path)
    return path


@pytest.fixture
def signed_in(client, teacher):
    sign_in(client)
    return client


@pytest.fixture
def ravi(db_session):
    ravi = Teacher(
        email="ravi@example.com", name="Ravi", password_hash=hash_password("x" * 12)
    )
    db_session.add(ravi)
    db_session.commit()
    return ravi


def fill(db_session, data, teacher, subject_name, student, text):
    subject = Subject(
        teacher_id=teacher.id, name=subject_name, class_minutes=60, colour="#0E7A64"
    )
    db_session.add(subject)
    db_session.flush()
    source = Source(
        subject_id=subject.id,
        number=1,
        name="notes.txt",
        kind="txt",
        file_path="x",
        passages=1,
    )
    db_session.add(source)
    db_session.flush()
    source.file_path = f"sources/{source.id}.txt"
    (data / source.file_path).write_text(text)
    chunk = Chunk(source_id=source.id, position=0, text="hello", embedding=VECTOR)
    overview = PlanVersion(subject_id=subject.id, kind="overview", number=1)
    chapter = PlanVersion(
        subject_id=subject.id, kind="chapter", chapter_key="u1", number=1
    )
    db_session.add_all(
        [
            chunk,
            overview,
            chapter,
            Student(subject_id=subject.id, name=student),
            ClassTime(subject_id=subject.id, weekday=1, start=time(9)),
        ]
    )
    db_session.flush()
    item = PlanItem(version_id=overview.id, ordinal=0, kind="chapter", title="Motion")
    db_session.add(item)
    db_session.flush()
    sentence = Sentence(
        version_id=overview.id, item_id=item.id, ordinal=0, text=f"{subject_name} text."
    )
    db_session.add(sentence)
    db_session.flush()
    db_session.add_all(
        [
            Citation(sentence_id=sentence.id, chunk_id=chunk.id, source_number=1),
            Approval(version_id=overview.id),
        ]
    )
    db_session.commit()
    return subject, source


def post(client, url="/settings/my-data", **extra):
    return client.post(
        url, data={"csrf_token": csrf_token(client, "/settings")} | extra
    )


def export_jobs(db_session):
    return db_session.scalars(select(Job).where(Job.kind == "export_data")).all()


def latest_zip(app, teacher):
    settings = app.extensions["chalkboard.settings"]
    return my_data.latest_export(my_data.export_dir(settings, teacher.id))


def run_export(app, client):
    assert post(client).status_code == 302
    assert jobs.run_once(app)


@pytest.fixture
def both(db_session, data, teacher, ravi):
    mine = fill(db_session, data, teacher, "Aamina Physics", "Leo Martins", "AAMINA")
    fill(db_session, data, ravi, "Ravi Chemistry", "Mira Ravi-Student", "RAVI-SECRET")
    return mine


def test_export_contains_own_data(app, signed_in, folder, both, teacher, db_session):
    run_export(app, signed_in)
    assert [j.state for j in export_jobs(db_session)] == ["done"]
    with zipfile.ZipFile(latest_zip(app, teacher)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        (entry,) = manifest["subjects"]
        assert entry["name"] == "Aamina Physics"
        assert entry["timetable"] == [{"weekday": 1, "start": "09:00"}]
        assert entry["students"] == [{"name": "Leo Martins", "note": ""}]
        (src,) = entry["sources"]
        assert zf.read(src["file"]) == b"AAMINA"
        approved = {p["kind"]: p["approved"] for p in entry["plans"]}
        assert approved == {"overview": True, "chapter": False}
        overview = next(p for p in entry["plans"] if p["kind"] == "overview")
        plan = json.loads(zf.read(overview["file"]))
        assert plan["sentences"][0]["text"] == "Aamina Physics text."
        assert plan["sentences"][0]["sources"] == [1]
        assert plan["sentences"][0]["item_ordinal"] == 0


def test_export_excludes_other_teacher(app, signed_in, folder, both, teacher):
    run_export(app, signed_in)
    with zipfile.ZipFile(latest_zip(app, teacher)) as zf:
        names = zf.namelist()
        for name in names:
            blob = name.encode() + zf.read(name)
            for word in (b"Ravi", b"Mira", b"RAVI-SECRET"):
                assert word not in blob
        # one source file, two plan versions, manifest and README
        assert len(names) == 1 + 2 + 2


def test_export_without_subjects(app, signed_in, folder, teacher):
    run_export(app, signed_in)
    with zipfile.ZipFile(latest_zip(app, teacher)) as zf:
        assert json.loads(zf.read("manifest.json"))["subjects"] == []
        assert "README.txt" in zf.namelist()


def test_missing_source_file_is_listed_without_file(
    app, signed_in, folder, both, teacher, data, db_session
):
    _, source = both
    (data / source.file_path).unlink()
    run_export(app, signed_in)
    assert [j.state for j in export_jobs(db_session)] == ["done"]
    with zipfile.ZipFile(latest_zip(app, teacher)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["subjects"][0]["sources"][0]["file"] is None


def test_source_outside_data_folder_is_skipped(
    app, signed_in, folder, both, teacher, data, db_session
):
    _, source = both
    (data.parent / "outside.txt").write_text("OUTSIDE")
    source.file_path = "../outside.txt"
    db_session.commit()
    run_export(app, signed_in)
    with zipfile.ZipFile(latest_zip(app, teacher)) as zf:
        assert (
            json.loads(zf.read("manifest.json"))["subjects"][0]["sources"][0]["file"]
            is None
        )
        assert all(b"OUTSIDE" not in zf.read(n) for n in zf.namelist())


def test_new_export_replaces_old(app, folder, both, teacher, db_session):
    settings = app.extensions["chalkboard.settings"]
    my_data.build_export(db_session, teacher, settings, datetime(2026, 12, 1, 9, 0))
    stale = my_data.export_dir(settings, teacher.id) / "old.zip.part"
    stale.write_bytes(b"x")
    later = my_data.build_export(
        db_session, teacher, settings, datetime(2026, 12, 2, 9, 0)
    )
    assert list(my_data.export_dir(settings, teacher.id).iterdir()) == [later]
    assert later.name == "chalkboard-my-data-20261202-090000.zip"


def test_failed_export_leaves_no_part_file(app, folder, both, teacher, db_session):
    settings = app.extensions["chalkboard.settings"]

    def boom(step, percent):
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        my_data.build_export(db_session, teacher, settings, datetime(2026, 12, 1), boom)
    assert list(my_data.export_dir(settings, teacher.id).iterdir()) == []


def test_part_file_is_private_while_written(app, folder, both, teacher, db_session):
    settings = app.extensions["chalkboard.settings"]
    folder_path = my_data.export_dir(settings, teacher.id)
    modes = []

    def look(step, percent):
        modes.extend(p.stat().st_mode & 0o777 for p in folder_path.glob("*.part"))

    my_data.build_export(
        db_session, teacher, settings, datetime(2026, 12, 1), progress=look
    )
    assert modes
    assert set(modes) == {0o600}
    assert folder_path.stat().st_mode & 0o777 == 0o700


def test_export_time_and_latest(tmp_path):
    assert my_data.export_time(tmp_path / "other.zip") is None
    assert my_data.export_time(tmp_path / "chalkboard-my-data-nope.zip") is None
    assert my_data.latest_export(tmp_path / "missing") is None


def test_safe_name_and_arcnames():
    assert "/" not in my_data.safe_name("../a/b:c")
    assert my_data.safe_name("///") == "untitled"
    subject = Subject(id=3, name="Physics/9")
    source = Source(number=2, name="Notes.PDF", file_path="sources/9.pdf")
    arc = my_data.source_arcname(subject, source)
    assert arc == "subjects/3-Physics_9/sources/2-Notes.pdf"
    version = PlanVersion(kind="chapter", chapter_key="u2", number=2)
    assert my_data.plan_arcname(subject, version).endswith("chapter-u2-v2.json")


def test_json_rejects_unknown_types():
    with pytest.raises(TypeError):
        my_data._json({"x": object()})


def test_my_data_queues_one_job(signed_in, folder, db_session):
    assert post(signed_in).status_code == 302
    assert post(signed_in).status_code == 302
    assert len(export_jobs(db_session)) == 1
    html = signed_in.get("/settings").get_data(as_text=True)
    assert "job-queued" in html
    assert 'hx-get="/settings/my-data"' in html


def test_my_data_needs_csrf(signed_in, folder, db_session):
    assert signed_in.post("/settings/my-data").status_code == 400
    assert export_jobs(db_session) == []


def test_download_my_data(app, signed_in, folder, both):
    assert signed_in.get("/settings/my-data/download").status_code == 404
    assert "Download zip" not in signed_in.get("/settings").get_data(as_text=True)
    run_export(app, signed_in)
    assert "Download zip" in signed_in.get("/settings").get_data(as_text=True)
    assert "Download zip" in signed_in.get("/settings/my-data").get_data(as_text=True)
    response = signed_in.get("/settings/my-data/download")
    disposition = response.headers["Content-Disposition"]
    assert "attachment" in disposition
    assert "chalkboard-my-data-" in disposition
    response.close()


def test_download_is_per_teacher(app, signed_in, folder, ravi):
    mine = my_data.export_dir(app.extensions["chalkboard.settings"], ravi.id)
    mine.mkdir(parents=True)
    (mine / my_data.export_name(datetime(2026, 12, 1))).write_bytes(b"ravi")
    assert signed_in.get("/settings/my-data/download").status_code == 404


def test_non_owner_sees_only_my_data(signed_in, folder):
    html = signed_in.get("/settings").get_data(as_text=True)
    assert "Download my data" in html
    for text in ("Back up now", "Download latest", "flask backup"):
        assert text not in html
    assert post(signed_in, "/settings/backups").status_code == 403
    assert signed_in.get("/settings/backups/latest").status_code == 403


def test_delete_everything_removes_export(app, signed_in, folder, both, teacher, ravi):
    settings = app.extensions["chalkboard.settings"]
    run_export(app, signed_in)
    theirs = my_data.export_dir(settings, ravi.id)
    theirs.mkdir(parents=True)
    (theirs / my_data.export_name(datetime(2026, 12, 1))).write_bytes(b"ravi")
    mine = my_data.export_dir(settings, teacher.id)
    assert mine.exists()
    post(signed_in, "/settings/delete/everything", confirm="DELETE")
    assert not mine.exists()
    assert theirs.exists()


def test_export_deleted_mid_run_is_not_published(
    app, folder, both, teacher, db_session
):
    settings = app.extensions["chalkboard.settings"]

    def delete_midway(step, percent):
        db_session.execute(
            delete(Subject)
            .where(Subject.teacher_id == teacher.id)
            .execution_options(synchronize_session=False)
        )

    result = my_data.build_export(
        db_session, teacher, settings, datetime(2026, 12, 1, 9, 0), delete_midway
    )
    assert result is None
    assert list(my_data.export_dir(settings, teacher.id).iterdir()) == []


def test_delete_everything_reports_a_zip_it_cannot_remove(
    app, signed_in, folder, both, teacher, db_session, monkeypatch
):
    run_export(app, signed_in)

    def refuse(path):
        raise PermissionError(path)

    monkeypatch.setattr(data_deletion.shutil, "rmtree", refuse)
    with app.app_context(), pytest.raises(PermissionError):
        data_deletion.delete_everything(db_session, teacher)


def test_export_of_deleted_account_is_not_published(
    app, folder, teacher, db_session, monkeypatch
):
    settings = app.extensions["chalkboard.settings"]
    write_zip = my_data._write_zip

    def write_then_delete_teacher(*args, **kwargs):
        write_zip(*args, **kwargs)
        db_session.execute(
            delete(Teacher)
            .where(Teacher.id == teacher.id)
            .execution_options(synchronize_session=False)
        )

    monkeypatch.setattr(my_data, "_write_zip", write_then_delete_teacher)
    result = my_data.build_export(db_session, teacher, settings, datetime(2026, 12, 1))
    assert result is None
    assert list(my_data.export_dir(settings, teacher.id).iterdir()) == []


def test_delete_account_removes_export(app, signed_in, folder, both, teacher):
    mine = my_data.export_dir(app.extensions["chalkboard.settings"], teacher.id)
    run_export(app, signed_in)
    assert mine.exists()
    post(signed_in, "/settings/delete/account", confirm="DELETE")
    assert not mine.exists()


def test_delete_subject_removes_export(
    app, signed_in, folder, both, teacher, db_session
):
    mine = my_data.export_dir(app.extensions["chalkboard.settings"], teacher.id)
    run_export(app, signed_in)
    assert mine.exists()
    subject = db_session.scalars(select(Subject)).first()
    post(signed_in, f"/settings/delete/subject/{subject.id}")
    assert not mine.exists()


def test_delete_subject_survives_part_file_in_export_folder(
    app, signed_in, folder, both, teacher, db_session
):
    mine = my_data.export_dir(app.extensions["chalkboard.settings"], teacher.id)
    mine.mkdir(parents=True, exist_ok=True)
    (mine / "fresh.zip.part").write_bytes(b"partial")
    subject = db_session.scalars(select(Subject)).first()
    response = post(signed_in, f"/settings/delete/subject/{subject.id}")
    assert response.status_code == 302
    assert not mine.exists()
