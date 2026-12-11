"""Delete one subject, or all of a teacher's data, together with the stored files."""

import errno
import shutil

from flask import current_app
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from chalkboard.models import (
    AllowedSite,
    Invite,
    Job,
    PlanVersion,
    Source,
    Student,
    Subject,
    Teacher,
)
from chalkboard.my_data import export_dir
from chalkboard.sources import data_dir


def subject_counts(session: Session, subject: Subject) -> dict[str, int]:
    def count(model) -> int:
        return session.scalar(
            select(func.count())
            .select_from(model)
            .where(model.subject_id == subject.id)
        )

    return {
        "sources": count(Source),
        "plans": count(PlanVersion),
        "students": count(Student),
    }


def _remove_files(paths: list[str]) -> None:
    root = data_dir()
    for path in paths:
        if path:
            (root / path).unlink(missing_ok=True)


def _run(session: Session, statement) -> None:
    session.execute(statement.execution_options(synchronize_session=False))


def delete_subject(session: Session, subject: Subject) -> None:
    # Waits for a running export to publish (same lock order as delete_everything), so its zip is discarded.
    session.execute(
        select(Teacher.id).where(Teacher.id == subject.teacher_id).with_for_update()
    )
    # The lock an upload holds while it writes its file: no source can slip in after the paths are read.
    session.execute(
        select(Subject.id).where(Subject.id == subject.id).with_for_update()
    )
    paths = session.scalars(
        select(Source.file_path).where(Source.subject_id == subject.id)
    ).all()
    teacher_id = subject.teacher_id
    _run(session, delete(Subject).where(Subject.id == subject.id))
    session.commit()
    session.expire_all()
    _remove_files(list(paths))
    # An earlier download still holds this subject's data.
    _remove_export(teacher_id)


def _remove_export(teacher_id: int) -> None:
    try:
        shutil.rmtree(
            export_dir(current_app.extensions["chalkboard.settings"], teacher_id)
        )
    except FileNotFoundError:
        pass
    except OSError as error:
        # A .part file created mid-removal is harmless; any other failure is real.
        if error.errno != errno.ENOTEMPTY:
            raise


def delete_everything(session: Session, teacher: Teacher) -> None:
    # Waits for a running export to publish (it holds a share lock on this row), so none lands later.
    session.execute(
        select(Teacher.id).where(Teacher.id == teacher.id).with_for_update()
    )
    ids = select(Subject.id).where(Subject.teacher_id == teacher.id)
    session.execute(ids.order_by(Subject.id).with_for_update())
    paths = session.scalars(select(Source.file_path).where(Source.subject_id.in_(ids)))
    paths = list(paths.all())
    # Subjects first, so no plan version sees its status job disappear.
    _run(session, delete(Subject).where(Subject.teacher_id == teacher.id))
    _run(session, delete(AllowedSite).where(AllowedSite.teacher_id == teacher.id))
    _run(
        session,
        delete(Job).where(Job.teacher_id == teacher.id, Job.state != "running"),
    )
    session.commit()
    session.expire_all()
    _remove_files(paths)
    _remove_export(teacher.id)


class OwnerHasTeachers(Exception):
    """The owner can't leave while other teachers depend on the server."""


def other_teacher_count(session: Session, teacher: Teacher) -> int:
    return session.scalar(
        select(func.count()).select_from(Teacher).where(Teacher.id != teacher.id)
    )


def delete_account(session: Session, teacher: Teacher) -> None:
    if teacher.is_owner:
        # Lock the owner row first so the count and the invite cleanup see one state.
        session.execute(
            select(Teacher.id).where(Teacher.id == teacher.id).with_for_update()
        )
        if other_teacher_count(session, teacher):
            session.rollback()
            raise OwnerHasTeachers
        # No one is left to accept the owner's open invites.
        _run(session, delete(Invite))
        # The delete waited for any invite being accepted: count again to see its new teacher.
        if other_teacher_count(session, teacher):
            session.rollback()
            raise OwnerHasTeachers
        session.commit()
    teacher_id = teacher.id
    delete_everything(session, teacher)
    _run(session, delete(Teacher).where(Teacher.id == teacher_id))
    session.commit()
    session.expire_all()
    # After the row is gone: an export that locked the teacher earlier has published by now.
    _remove_export(teacher_id)
