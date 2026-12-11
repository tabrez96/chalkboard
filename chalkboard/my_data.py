"""Download my data: one teacher's subjects, sources, plans, students and timetable as a zip."""

import json
import os
import re
import tempfile
import zipfile
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chalkboard import jobs
from chalkboard.config import Settings
from chalkboard.jobs import JobContext
from chalkboard.models import (
    AddedChapter,
    Approval,
    PlanVersion,
    Source,
    Subject,
    Teacher,
)

PREFIX, SUFFIX = "chalkboard-my-data-", ".zip"
STAMP = "%Y%m%d-%H%M%S"  # same format as backup.STAMP
FORMAT = 1  # manifest "format" version
README = (
    "This zip is a copy of your Chalkboard data: subjects, sources, plans, students and timetable.\n"
    "manifest.json lists everything in it.\n"
    "Plan files are JSON.\n"
)


def export_dir(settings: Settings, teacher_id: int) -> Path:
    # Under the backups volume, so whole-server backups don't fill up with exports.
    return settings.backup_dir / "exports" / str(teacher_id)


def export_name(moment: datetime) -> str:
    return PREFIX + moment.strftime(STAMP) + SUFFIX


def export_time(path: Path) -> datetime | None:
    name = path.name
    if not (name.startswith(PREFIX) and name.endswith(SUFFIX)):
        return None
    try:
        return datetime.strptime(name[len(PREFIX) : -len(SUFFIX)], STAMP)
    except ValueError:
        return None


def latest_export(folder: Path) -> Path | None:
    found = [
        (moment, path)
        for path in folder.glob(PREFIX + "*" + SUFFIX)
        if (moment := export_time(path))
    ]
    return max(found)[1] if found else None


def safe_name(text: str, limit: int = 80) -> str:
    text = re.sub(r"[^A-Za-z0-9._ -]", "_", text)
    text = " ".join(text.split()).strip(" ._")[:limit]
    return text or "untitled"


def subject_folder(subject: Subject) -> str:
    return f"subjects/{subject.id}-{safe_name(subject.name, 40)}"


def source_arcname(subject: Subject, source: Source) -> str:
    suffix = Path(source.file_path).suffix
    stem = safe_name(source.name)
    if suffix and stem.lower().endswith(suffix):
        stem = stem[: -len(suffix)]
    return f"{subject_folder(subject)}/sources/{source.number}-{stem or 'untitled'}{suffix}"


def plan_arcname(subject: Subject, version: PlanVersion) -> str:
    key = f"-{safe_name(version.chapter_key, 40)}" if version.chapter_key else ""
    return f"{subject_folder(subject)}/plans/{version.kind}{key}-v{version.number}.json"


def _default(value):
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Cannot serialise {type(value).__name__}")


def _json(value) -> bytes:
    return json.dumps(value, indent=2, ensure_ascii=False, default=_default).encode()


def plan_document(version: PlanVersion, approved_at: datetime | None) -> dict:
    ordinals = {item.id: item.ordinal for item in version.items}
    return {
        "kind": version.kind,
        "chapter_key": version.chapter_key,
        "number": version.number,
        "created_at": version.created_at,
        "approved_at": approved_at,
        "change_request": version.change_request,
        "items": [
            {
                "ordinal": i.ordinal,
                "kind": i.kind,
                "title": i.title,
                "hours_estimate": i.hours_estimate,
                "unit_number": i.unit_number,
                "notes": i.notes,
            }
            for i in version.items
        ],
        "sentences": [
            {
                "ordinal": s.ordinal,
                "item_ordinal": ordinals.get(s.item_id),
                "minutes": s.minutes,
                "text": s.text,
                "check_flag": s.check_flag,
                "check_reason": s.check_reason,
                "sources": sorted({c.source_number for c in s.citations}),
            }
            for s in version.sentences
        ],
    }


def _pack_sources(
    session: Session,
    zf: zipfile.ZipFile,
    subject: Subject,
    data_root: Path,
    data_dir: Path,
) -> list[dict]:
    rows = []
    sources = session.scalars(
        select(Source).where(Source.subject_id == subject.id).order_by(Source.number)
    )
    for source in sources:
        arcname = None
        if source.file_path:
            path = (data_dir / source.file_path).resolve()
            if path.is_relative_to(data_root) and path.is_file():
                arcname = source_arcname(subject, source)
                zf.write(path, arcname)
        rows.append(
            {
                "number": source.number,
                "name": source.name,
                "origin": source.origin,
                "kind": source.kind,
                "is_syllabus": source.is_syllabus,
                "created_at": source.created_at,
                "file": arcname,
            }
        )
    return rows


def _pack_plans(session: Session, zf: zipfile.ZipFile, subject: Subject) -> list[dict]:
    versions = session.scalars(
        select(PlanVersion)
        .where(PlanVersion.subject_id == subject.id)
        .order_by(PlanVersion.kind, PlanVersion.chapter_key, PlanVersion.number)
    ).all()
    approvals = dict(
        session.execute(
            select(Approval.version_id, Approval.approved_at).where(
                Approval.version_id.in_([v.id for v in versions])
            )
        ).all()
    )
    rows = []
    for version in versions:
        arcname = plan_arcname(subject, version)
        zf.writestr(arcname, _json(plan_document(version, approvals.get(version.id))))
        rows.append(
            {
                "kind": version.kind,
                "chapter_key": version.chapter_key,
                "number": version.number,
                "approved": version.id in approvals,
                "file": arcname,
            }
        )
    return rows


def _write_zip(
    session: Session,
    part: Path,
    teacher: Teacher,
    subjects: list[Subject],
    settings: Settings,
    now: datetime,
    progress: Callable[[str, int], None],
) -> None:
    data_root = settings.data_dir.resolve()
    entries = []
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, subject in enumerate(subjects):
            progress("Packing " + subject.name, int(90 * n / max(len(subjects), 1)))
            added = session.scalars(
                select(AddedChapter)
                .where(AddedChapter.subject_id == subject.id)
                .order_by(AddedChapter.id)
            )
            entries.append(
                {
                    "name": subject.name,
                    "grade": subject.grade,
                    "class_minutes": subject.class_minutes,
                    "board": subject.board,
                    "state_board": subject.state_board,
                    "term_start": subject.term_start,
                    "term_end": subject.term_end,
                    "colour": subject.colour,
                    "web_access": subject.web_access,
                    "folder": subject_folder(subject),
                    "timetable": [
                        {"weekday": ct.weekday, "start": ct.start}
                        for ct in subject.class_times
                    ],
                    "students": [
                        {"name": s.name, "note": s.note} for s in subject.students
                    ],
                    "added_chapters": [
                        {"title": a.title, "hours": a.hours, "notes": a.notes}
                        for a in added
                    ],
                    "sources": _pack_sources(
                        session, zf, subject, data_root, settings.data_dir
                    ),
                    "plans": _pack_plans(session, zf, subject),
                }
            )
        manifest = {
            "format": FORMAT,
            "exported_at": now,
            "teacher": {"name": teacher.name, "email": teacher.email},
            "subjects": entries,
        }
        zf.writestr("manifest.json", _json(manifest))
        zf.writestr("README.txt", README)


def build_export(
    session: Session,
    teacher: Teacher,
    settings: Settings,
    now: datetime,
    progress: Callable[[str, int], None] = lambda step, percent: None,
) -> Path | None:
    # Everything below is read through these subjects only: never by any other key.
    subjects = session.scalars(
        select(Subject).where(Subject.teacher_id == teacher.id).order_by(Subject.id)
    ).all()
    folder = export_dir(settings, teacher.id)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = folder / export_name(now)
    # A file of our own, created 0600, so concurrent runs never share or expose a part file.
    fd, name = tempfile.mkstemp(dir=folder, prefix=target.name + ".", suffix=".part")
    os.close(fd)
    part = Path(name)
    try:
        _write_zip(session, part, teacher, list(subjects), settings, now, progress)
        # Held until the job commits, so "Delete everything" waits and then removes this zip.
        still_exists = session.scalar(
            select(Teacher.id)
            .where(Teacher.id == teacher.id)
            .with_for_update(read=True, key_share=True)
        )
        kept = session.scalar(
            select(func.count()).where(Subject.id.in_([s.id for s in subjects]))
        )
        if still_exists is None or kept < len(subjects):
            # The teacher deleted their data or account while this ran: publish nothing.
            part.unlink(missing_ok=True)
            return None
        part.chmod(0o600)
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    for old in folder.glob(PREFIX + "*" + SUFFIX):
        if old != target:
            old.unlink(missing_ok=True)
    for stale in folder.glob("*.part"):
        stale.unlink(missing_ok=True)
    return target


@jobs.register("export_data", needs_ollama=False)
def export_job(ctx: JobContext) -> None:
    settings = current_app.extensions["chalkboard.settings"]
    build_export(ctx.session, ctx.teacher, settings, datetime.now(), ctx.progress)
