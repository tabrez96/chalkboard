"""Job queue: the registry, claiming, running, and the status partial.

Later tickets register their job kinds with `@register(...)`; the worker
(`chalkboard.worker`) claims and runs them.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from flask import Blueprint, Flask, abort, render_template
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.orm import Session, object_session

from chalkboard.ai import Health, HealthState, model_client, record_status
from chalkboard.ai.base import (
    ModelMissing,
    OllamaError,
    OllamaTimeout,
    OllamaUnreachable,
)
from chalkboard.auth import teacher_select
from chalkboard.db import get_session
from chalkboard.models import Job, Teacher

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
OLLAMA_RECHECK_SECONDS = 30
# Longer than ai.ollama.TIMEOUT (600 s), so a slow model call is not mistaken for a dead worker.
STALE_AFTER_SECONDS = 900
ACTIVE_STATES = ("queued", "running", "waiting_ollama")
WAITING_UNREACHABLE = "Waiting for the Ollama server"
GENERIC_FAILURE = "Something went wrong. Try again."
UNKNOWN_KIND = "This kind of job is not supported"
QUEUED_BEHIND = "Queued behind other teachers"

bp = Blueprint("jobs", __name__)


class JobFailed(Exception):
    """A permanent failure: the message is shown to the teacher and the job is not retried."""


class JobLost(Exception):
    """Another worker reclaimed the job; this executor must stop and write nothing more."""


@dataclass(frozen=True)
class JobKind:
    name: str
    handler: Callable[[JobContext], None]
    needs_ollama: bool = True
    embed_only: bool = False


REGISTRY: dict[str, JobKind] = {}


def register(
    name: str, *, needs_ollama: bool = True, embed_only: bool = False
) -> Callable:
    def decorator(fn: Callable) -> Callable:
        REGISTRY[name] = JobKind(name, fn, needs_ollama, embed_only)
        return fn

    return decorator


@dataclass
class JobContext:
    """What a handler gets. Handlers may be re-run after a crash or retry, so they must be idempotent."""

    session: Session
    job: Job
    teacher: Teacher
    # The claim number this executor holds; see `Job.claims`.
    claim: int

    @property
    def payload(self) -> dict:
        return self.job.payload

    def progress(self, step: str, percent: int) -> None:
        """Save step and percent; raises `JobLost` if another worker reclaimed the job."""
        result = self.session.execute(
            update(Job)
            .where(Job.id == self.job.id, Job.claims == self.claim)
            .values(
                step=step[:80],
                progress=max(0, min(100, percent)),
                # clock_timestamp(), not now(): now() is the start of the transaction, which may be long ago.
                heartbeat_at=func.clock_timestamp(),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            self.session.rollback()
            raise JobLost
        self.session.commit()


def backoff_seconds(attempts: int) -> int:
    return min(10 * 4 ** (attempts - 1), 600)


def enqueue(
    session: Session, teacher_id: int, kind: str, payload: dict | None = None
) -> Job:
    """Add a job; the caller commits."""
    if kind not in REGISTRY:
        raise ValueError(f"Unknown job kind: {kind}")
    job = Job(teacher_id=teacher_id, kind=kind, payload=payload or {})
    session.add(job)
    session.flush()
    return job


def local_kinds() -> list[str]:
    return [k.name for k in REGISTRY.values() if not k.needs_ollama]


def embed_kinds() -> list[str]:
    return [k.name for k in REGISTRY.values() if k.embed_only]


def write_kinds() -> list[str]:
    return [k.name for k in REGISTRY.values() if k.needs_ollama and not k.embed_only]


def _stale():
    return func.now() - timedelta(seconds=STALE_AFTER_SECONDS)


def _due():
    # Due: waiting and its time has come, or running with a worker that stopped heartbeating.
    return or_(
        and_(Job.state.in_(("queued", "waiting_ollama")), Job.run_after <= func.now()),
        and_(Job.state == "running", Job.heartbeat_at < _stale()),
    )


def _busy(teacher_id, kinds: list[str]):
    """A live running job of one of `kinds` for the teacher."""
    return exists().where(
        Job.teacher_id == teacher_id,
        Job.kind.in_(kinds),
        Job.state == "running",
        Job.heartbeat_at >= _stale(),
    )


def _start(session: Session, job: Job) -> tuple[Job, int]:
    job.state = "running"
    job.claims = Job.claims + 1
    job.heartbeat_at = func.clock_timestamp()
    session.flush()
    claimed = job.claims
    session.commit()
    return job, claimed


def _claim_oldest(session: Session, kinds: list[str]) -> tuple[Job, int] | None:
    """Oldest due job whose kind is NOT in `kinds`: local and unknown kinds."""
    job = session.scalar(
        select(Job)
        .where(_due(), Job.kind.not_in(kinds))
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        session.rollback()
        return None
    return _start(session, job)


def _claim_fair(session: Session, kinds: list[str]) -> tuple[Job, int] | None:
    """Next due job of `kinds` (one class) from the teacher whose last job started longest ago,
    skipping teachers who already run a job of that class."""
    if not kinds:
        return None
    teacher = session.scalar(
        select(Teacher)
        .where(
            exists().where(Job.teacher_id == Teacher.id, Job.kind.in_(kinds), _due()),
            ~_busy(Teacher.id, kinds),
        )
        .order_by(Teacher.last_job_started_at.asc().nulls_first(), Teacher.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=Teacher)
    )
    if teacher is None:
        session.rollback()
        return None
    # Every fair claim locks the teacher row, so claims for one teacher are serialised. This is a new
    # statement, so it sees a claim another worker committed while we waited.
    if session.scalar(select(_busy(teacher.id, kinds))):
        session.rollback()
        return None
    job = session.scalar(
        select(Job)
        .where(Job.teacher_id == teacher.id, Job.kind.in_(kinds), _due())
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        session.rollback()
        return None
    teacher.last_job_started_at = func.clock_timestamp()
    return _start(session, job)


def claim(
    session: Session, local_only: bool = False, embed_only: bool = False
) -> tuple[Job, int] | None:
    """Mark the next due job running; two workers never get the same one.

    Ollama jobs go round-robin by teacher (oldest `last_job_started_at` first, at most one running
    job per teacher per class: writing, embedding). Everything else is oldest-first.
    With `local_only`, only jobs that don't call Ollama are considered.
    With `embed_only`, only kinds that call the embedding model and never the writing model are considered.
    Returns the job and its claim number, read while the row lock is held."""
    if local_only:
        return _claim_oldest(session, write_kinds() + embed_kinds())
    if embed_only:
        return _claim_fair(session, embed_kinds())
    return (
        _claim_fair(session, write_kinds())
        or _claim_fair(session, embed_kinds())
        or _claim_oldest(session, write_kinds() + embed_kinds())
    )


@bp.app_template_global()
def queued_behind(job: Job) -> bool:
    """True when this queued Ollama job waits while another teacher's job of its class runs."""
    kind = REGISTRY.get(job.kind)
    if job.state != "queued" or kind is None or not kind.needs_ollama:
        return False
    kinds = embed_kinds() if kind.embed_only else write_kinds()
    return bool(
        (object_session(job) or get_session()).scalar(
            select(
                exists().where(
                    Job.teacher_id != job.teacher_id,
                    Job.kind.in_(kinds),
                    Job.state == "running",
                    Job.heartbeat_at >= _stale(),
                )
            )
        )
    )


def _park(job: Job, message: str) -> None:
    job.state = "waiting_ollama"
    job.error = message[:500]
    job.step = ""
    job.run_after = func.clock_timestamp() + timedelta(seconds=OLLAMA_RECHECK_SECONDS)


def _fail(job: Job, message: str) -> None:
    job.state = "failed"
    job.error = message[:500]


def _retry_or_fail(job: Job, message: str) -> None:
    job.attempts += 1
    if job.attempts >= MAX_ATTEMPTS:
        _fail(job, message)
        return
    job.state = "queued"
    job.error = message[:500]
    job.run_after = func.clock_timestamp() + timedelta(
        seconds=backoff_seconds(job.attempts)
    )


def _waiting_message(health: Health) -> str:
    if health.state == HealthState.UNREACHABLE:
        return WAITING_UNREACHABLE
    return f"Waiting for {', '.join(health.missing)} on the Ollama server"


def execute(session: Session, job: Job, claimed: int) -> None:
    """Run one claimed job inside an app context and record how it ended."""
    job_id, job_kind, teacher_id = job.id, job.kind, job.teacher_id

    def lock() -> Job | None:
        # Re-read with a row lock; None (and nothing written) if the job was reclaimed or deleted meanwhile.
        fresh = session.scalar(
            select(Job)
            .where(Job.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if fresh is None or fresh.claims != claimed:
            session.rollback()
            return None
        return fresh

    kind = REGISTRY.get(job_kind)
    if kind is None:
        if (job := lock()) is not None:
            _fail(job, UNKNOWN_KIND)
            session.commit()
        return
    teacher = session.get(Teacher, teacher_id)
    if teacher is None:
        # The account was deleted while the job waited; its job row went with it.
        session.rollback()
        return
    if kind.needs_ollama:
        client = model_client(teacher)
        try:
            health = client.health()
        finally:
            client.close()
        record_status(teacher, health)
        if health.state != HealthState.OK:
            if (job := lock()) is not None:
                _park(job, _waiting_message(health))
                session.commit()
            return
        session.commit()

    def park_unreachable(job: Job, teacher: Teacher) -> None:
        record_status(teacher, Health(HealthState.UNREACHABLE))
        _park(job, WAITING_UNREACHABLE)

    def park_missing(model: str) -> Callable[[Job, Teacher], None]:
        def finish(job: Job, teacher: Teacher) -> None:
            record_status(teacher, Health(HealthState.MODEL_MISSING, (model,)))
            _park(job, f"Waiting for {model} on the Ollama server")

        return finish

    def mark_done(job: Job, teacher: Teacher) -> None:
        job.state, job.progress, job.error = "done", 100, None

    # Each outcome is applied the same way: drop unsaved handler work (except on success), lock the row,
    # check the claim, then write the final state.
    rollback = True
    try:
        kind.handler(JobContext(session, job, teacher, claimed))
        # Surface bad handler writes here, where the retry path catches them, not in lock().
        session.flush()
        finish, rollback = mark_done, False
    except JobLost:
        session.rollback()
        log.warning("Job %s (%s) was reclaimed by another worker", job_id, kind.name)
        return
    except OllamaUnreachable:
        finish = park_unreachable
    except ModelMissing as exc:
        finish = park_missing(exc.model)
    except JobFailed as exc:
        message = str(exc)
        finish = lambda job, teacher: _fail(job, message)
    except OllamaTimeout as exc:
        # A retry repeats the same slow call and holds the queue for another full timeout.
        message = str(exc)
        log.warning("Job %s (%s) timed out: %s", job_id, kind.name, exc)
        finish = lambda job, teacher: _fail(job, message)
    except OllamaError as exc:
        message = str(exc)
        log.warning("Job %s (%s) hit an Ollama error: %s", job_id, kind.name, exc)
        finish = lambda job, teacher: _retry_or_fail(job, message)
    except Exception:
        log.exception("Job %s (%s) failed", job_id, kind.name)
        finish = lambda job, teacher: _retry_or_fail(job, GENERIC_FAILURE)
    if rollback:
        session.rollback()
    job = lock()
    if job is None:
        return
    finish(job, session.get(Teacher, job.teacher_id))
    session.commit()


def run_once(app: Flask, local_only: bool = False, embed_only: bool = False) -> bool:
    """Claim and run one job; False when none is due. One app context per job, so each gets a fresh session."""
    with app.app_context():
        session = get_session()
        claimed = claim(session, local_only, embed_only)
        if claimed is None:
            return False
        execute(session, *claimed)
        return True


@bp.get("/jobs/<int:job_id>")
def status(job_id):
    job = get_session().scalar(teacher_select(Job).where(Job.id == job_id))
    if job is None:
        abort(404)
    return render_template(
        "jobs/_status.html", job=job, active=job.state in ACTIVE_STATES
    )
