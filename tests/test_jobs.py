import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from chalkboard import create_app, jobs, worker
from chalkboard.ai.base import ModelMissing, OllamaTimeout, OllamaUnreachable
from chalkboard.ai.ollama import TOO_SLOW
from chalkboard.config import Settings
from chalkboard.db import get_session
from chalkboard.models import Job, Teacher
from chalkboard.worker import run_worker
from tests.conftest import TEST_DATABASE_URL, sign_in
from tests.test_settings_ollama import serve

LONG_AGO = datetime(2000, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(jobs, "REGISTRY", {})


@pytest.fixture
def committed_teacher(engine):
    """A teacher committed for real (separate connections need to see it); removed with its jobs afterwards."""
    with Session(engine) as session:
        teacher = Teacher(email="conc@example.com", name="Conc", password_hash="x")
        session.add(teacher)
        session.commit()
        teacher_id = teacher.id
    yield teacher_id
    with Session(engine) as session:
        session.delete(session.get(Teacher, teacher_id))
        session.commit()


def make_job(db_session, teacher, kind="demo", **fields):
    job = Job(teacher_id=teacher.id, kind=kind, **fields)
    db_session.add(job)
    db_session.commit()
    return job


def run(app, db_session, job):
    result = jobs.run_once(app)
    db_session.refresh(job)
    return result


def test_backoff_seconds():
    assert [jobs.backoff_seconds(n) for n in (1, 2, 3, 10)] == [10, 40, 160, 600]


def test_enqueue_unknown_kind_raises(db_session, teacher):
    with pytest.raises(ValueError):
        jobs.enqueue(db_session, teacher.id, "nope")


def test_enqueue_adds_queued_job(db_session, teacher):
    jobs.register("demo")(lambda ctx: None)
    job = jobs.enqueue(db_session, teacher.id, "demo", {"a": 1})
    db_session.commit()
    db_session.refresh(job)
    assert (job.state, job.payload, job.progress) == ("queued", {"a": 1}, 0)


def test_claim_skips_row_locked_by_another_worker(engine, committed_teacher):
    with Session(engine) as setup:
        setup.add_all(Job(teacher_id=committed_teacher, kind="demo") for _ in range(2))
        setup.commit()
        first, second = setup.scalars(
            select(Job.id).where(Job.teacher_id == committed_teacher).order_by(Job.id)
        )
    with engine.connect() as holder:
        holder.begin()
        holder.execute(select(Job).where(Job.id == first).with_for_update())
        with Session(engine) as worker:
            job, _ = jobs.claim(worker)
            assert (job.id, job.state) == (second, "running")
        holder.rollback()


def test_two_workers_never_run_the_same_job(engine, committed_teacher):
    with Session(engine) as setup:
        setup.add_all(Job(teacher_id=committed_teacher, kind="demo") for _ in range(20))
        setup.commit()
    barrier = threading.Barrier(2)
    claimed: list[list[int]] = [[], []]

    def work(index):
        with Session(engine) as session:
            barrier.wait()
            while (got := jobs.claim(session)) is not None:
                claimed[index].append(got[0].id)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not set(claimed[0]) & set(claimed[1])
    assert len(claimed[0]) + len(claimed[1]) == 20


def test_claim_ignores_future_and_finished_jobs(db_session, teacher):
    from sqlalchemy import func

    make_job(db_session, teacher, run_after=func.now() + func.make_interval(0, 0, 0, 1))
    make_job(db_session, teacher, state="done")
    make_job(db_session, teacher, state="failed")
    make_job(db_session, teacher, state="running", heartbeat_at=func.now())
    assert jobs.claim(db_session) is None


def test_claim_reclaims_stale_running_job(db_session, teacher):
    job = make_job(db_session, teacher, state="running", heartbeat_at=LONG_AGO)
    claimed, _ = jobs.claim(db_session)
    assert claimed.id == job.id


def test_run_once_runs_handler_and_marks_done(app, db_session, teacher):
    serve(app)
    seen = []
    jobs.register("demo")(lambda ctx: seen.append(ctx.payload))
    job = make_job(db_session, teacher, payload={"x": 1})
    assert run(app, db_session, job) is True
    db_session.refresh(teacher)
    assert seen == [{"x": 1}]
    assert (job.state, job.progress, job.error) == ("done", 100, None)
    assert teacher.ollama_status == "ok"
    assert jobs.run_once(app) is False


def test_progress_reports_step_and_percent(app, db_session, teacher):
    serve(app)
    stored = []

    @jobs.register("demo")
    def handler(ctx):
        ctx.progress("Reading pages", 40)
        stored.append(
            db_session.execute(
                select(Job.step, Job.progress).where(Job.id == ctx.job.id)
            ).one()
        )
        ctx.progress("x", 150)
        stored.append(
            db_session.execute(select(Job.progress).where(Job.id == ctx.job.id)).one()
        )

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert tuple(stored[0]) == ("Reading pages", 40)
    assert tuple(stored[1]) == (100,)


def test_progress_heartbeat_uses_wall_clock_not_transaction_start(
    app, db_session, teacher
):
    serve(app)
    later = []

    @jobs.register("demo")
    def handler(ctx):
        ctx.progress("Step", 10)
        later.append(
            db_session.scalar(
                select(Job.heartbeat_at > func.now()).where(Job.id == ctx.job.id)
            )
        )

    run(app, db_session, make_job(db_session, teacher))
    assert later == [True]


def reclaim(session, job_id):
    """Simulate another worker claiming the job while this one still runs it."""
    session.execute(update(Job).where(Job.id == job_id).values(claims=Job.claims + 1))
    session.commit()


def test_claim_increments_claims(db_session, teacher):
    make_job(db_session, teacher)
    assert jobs.claim(db_session)[1] == 1
    db_session.execute(update(Job).values(heartbeat_at=LONG_AGO))
    db_session.commit()
    assert jobs.claim(db_session)[1] == 2


def test_reclaimed_job_ignores_old_executors_progress(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        reclaim(ctx.session, ctx.job.id)
        ctx.progress("late", 90)

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.step, job.progress, job.claims) == ("running", "", 0, 2)


def test_reclaimed_job_ignores_old_executors_final_state(app, db_session, teacher):
    serve(app)
    jobs.register("demo")(lambda ctx: reclaim(ctx.session, ctx.job.id))
    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.progress, job.claims) == ("running", 0, 2)


def test_reclaimed_job_ignores_old_executors_failure(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        reclaim(ctx.session, ctx.job.id)
        raise RuntimeError("boom")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.attempts, job.error) == ("running", 0, None)


def test_unreachable_ollama_parks_job_and_resumes(app, db_session, teacher):
    serve(app, models=None)
    calls = []
    jobs.register("demo")(lambda ctx: calls.append(1))
    job = make_job(db_session, teacher)
    run(app, db_session, job)
    db_session.refresh(teacher)
    assert job.state == "waiting_ollama"
    assert job.error == jobs.WAITING_UNREACHABLE
    assert calls == [] and job.attempts == 0
    assert teacher.ollama_status == "unreachable"
    assert job.run_after > job.created_at

    serve(app)
    job.run_after = LONG_AGO
    db_session.commit()
    run(app, db_session, job)
    db_session.refresh(teacher)
    assert job.state == "done"
    assert calls == [1]
    assert teacher.ollama_status == "ok"


def test_model_missing_parks_job(app, db_session, teacher):
    serve(app, models=["qwen3.5:9b"])
    jobs.register("demo")(lambda ctx: None)
    job = make_job(db_session, teacher)
    run(app, db_session, job)
    db_session.refresh(teacher)
    assert job.state == "waiting_ollama"
    assert "qwen3-embedding:0.6b" in job.error
    assert teacher.ollama_status == "model_missing"


def test_handler_losing_ollama_parks_job(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise OllamaUnreachable

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    db_session.refresh(teacher)
    assert (job.state, job.attempts) == ("waiting_ollama", 0)
    assert teacher.ollama_status == "unreachable"


def test_handler_missing_model_parks_job(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise ModelMissing("qwen3.5:9b")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    db_session.refresh(teacher)
    assert job.state == "waiting_ollama"
    assert job.error == "Waiting for qwen3.5:9b on the Ollama server"
    assert teacher.ollama_status == "model_missing"


def test_failing_job_retries_with_backoff_then_fails(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise RuntimeError("boom")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.attempts, job.error) == ("queued", 1, jobs.GENERIC_FAILURE)
    assert jobs.run_once(app) is False  # backing off
    job.run_after = LONG_AGO
    db_session.commit()
    run(app, db_session, job)
    assert (job.state, job.attempts) == ("queued", 2)
    job.run_after = LONG_AGO
    db_session.commit()
    run(app, db_session, job)
    assert (job.state, job.attempts) == ("failed", 3)
    assert job.error == jobs.GENERIC_FAILURE


def test_job_failed_is_not_retried(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise jobs.JobFailed("Couldn't read the file")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.error) == ("failed", "Couldn't read the file")


def test_ollama_error_retries_with_its_message(app, db_session, teacher):
    from chalkboard.ai.base import OllamaError

    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise OllamaError("Ollama sent an unreadable answer")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.error) == ("queued", "Ollama sent an unreadable answer")


def test_handler_work_after_last_progress_is_rolled_back(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        ctx.progress("Step", 30)
        ctx.job.step = "unsaved"
        raise RuntimeError("boom")

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.step, job.progress) == ("Step", 30)


def test_unknown_kind_fails(app, db_session, teacher):
    job = make_job(db_session, teacher, kind="gone")
    run(app, db_session, job)
    assert (job.state, job.error) == ("failed", jobs.UNKNOWN_KIND)


def test_job_without_ollama_skips_health_check(app, db_session, teacher):
    serve(app, models=None)
    jobs.register("demo", needs_ollama=False)(lambda ctx: None)
    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert job.state == "done"


def test_ollama_timeout_fails_at_once(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        raise OllamaTimeout(TOO_SLOW)

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.attempts, job.error) == ("failed", 0, TOO_SLOW)


def test_local_only_worker_skips_ollama_jobs(app, db_session, teacher):
    serve(app)
    jobs.register("slow")(lambda ctx: None)
    jobs.register("local", needs_ollama=False)(lambda ctx: None)
    slow = make_job(db_session, teacher, kind="slow")
    local = make_job(db_session, teacher, kind="local")
    assert jobs.run_once(app, local_only=True) is True
    db_session.refresh(slow)
    db_session.refresh(local)
    assert (local.state, slow.state) == ("done", "queued")
    assert jobs.run_once(app, local_only=True) is False


def test_embed_only_worker_runs_only_embed_jobs(app, db_session, teacher):
    serve(app)
    jobs.register("emb", embed_only=True)(lambda ctx: None)
    jobs.register("slow")(lambda ctx: None)
    slow = make_job(db_session, teacher, kind="slow")
    emb = make_job(db_session, teacher, kind="emb")
    assert jobs.run_once(app, embed_only=True) is True
    db_session.refresh(slow)
    db_session.refresh(emb)
    assert (emb.state, slow.state) == ("done", "queued")
    assert jobs.run_once(app, embed_only=True) is False


def test_ingest_and_reembed_are_embed_jobs(monkeypatch):
    monkeypatch.undo()  # the autouse fixture emptied the registry; read the one the app populated
    assert jobs.REGISTRY["ingest_source"].embed_only
    assert jobs.REGISTRY["reembed_all"].embed_only
    assert not jobs.REGISTRY["generate_overview"].embed_only


def test_normal_worker_still_runs_local_jobs(app, db_session, teacher):
    jobs.register("local", needs_ollama=False)(lambda ctx: None)
    job = make_job(db_session, teacher, kind="local")
    run(app, db_session, job)
    assert job.state == "done"


def signed_in(client, teacher):
    sign_in(client)
    return client


def test_status_partial_for_running_job(client, db_session, teacher):
    job = make_job(
        db_session, teacher, state="running", step="Reading pages", progress=40
    )
    signed_in(client, teacher)
    html = client.get(f"/jobs/{job.id}").get_data(as_text=True)
    assert 'role="status"' in html
    assert "Reading pages · 40%" in html
    assert 'hx-trigger="every 2s"' in html
    assert f'hx-get="/jobs/{job.id}"' in html


def test_status_partial_for_finished_job_stops_polling(client, db_session, teacher):
    done = make_job(db_session, teacher, state="done")
    failed = make_job(
        db_session, teacher, state="failed", error="Couldn't read the file"
    )
    signed_in(client, teacher)
    html = client.get(f"/jobs/{done.id}").get_data(as_text=True)
    assert "Done" in html and "hx-trigger" not in html
    html = client.get(f"/jobs/{failed.id}").get_data(as_text=True)
    assert 'role="alert"' in html and "Couldn&#39;t read the file" in html
    assert "hx-trigger" not in html


def test_status_partial_waiting_ollama(client, db_session, teacher):
    job = make_job(db_session, teacher, state="waiting_ollama")
    signed_in(client, teacher)
    html = client.get(f"/jobs/{job.id}").get_data(as_text=True)
    assert "Saved · waiting for Ollama" in html
    assert "hx-trigger" in html


def test_status_partial_queued(client, db_session, teacher):
    job = make_job(db_session, teacher)
    signed_in(client, teacher)
    assert "Queued" in client.get(f"/jobs/{job.id}").get_data(as_text=True)


def test_status_of_other_teachers_job_is_404(client, db_session, teacher):
    other = Teacher(email="b@example.com", name="B", password_hash="x")
    db_session.add(other)
    db_session.commit()
    job = make_job(db_session, other)
    response = client.get(f"/jobs/{job.id}")
    assert response.status_code == 302 and "/login" in response.headers["Location"]
    signed_in(client, teacher)
    assert client.get(f"/jobs/{job.id}").status_code == 404
    assert client.get("/jobs/999999").status_code == 404


def test_worker_loop_stops(threaded_app):
    stop = threading.Event()
    thread = threading.Thread(target=run_worker, args=(threaded_app, 0.01, stop))
    thread.start()
    stop.set()
    thread.join(2)
    assert not thread.is_alive()


def test_worker_command_registered(app):
    assert app.cli.get_command(None, "worker") is not None


def test_stale_claim_number_does_not_park_job(app, db_session, teacher):
    # The claim number comes from claim(), not from the job row at execute time:
    # an executor holding an old number writes nothing, even when it parks before the handler.
    serve(app, models=None)
    jobs.register("demo")(lambda ctx: pytest.fail("handler must not run"))
    job = make_job(db_session, teacher)
    _, claimed = jobs.claim(db_session)
    reclaim(db_session, job.id)
    with app.app_context():
        session = get_session()
        jobs.execute(session, session.get(Job, job.id), claimed)
    db_session.refresh(job)
    assert (job.state, job.error, job.claims) == ("running", None, claimed + 1)


def test_unknown_kind_with_stale_claim_writes_nothing(db_session, teacher):
    job = make_job(db_session, teacher, kind="gone")
    _, claimed = jobs.claim(db_session)
    reclaim(db_session, job.id)
    jobs.execute(db_session, job, claimed)
    db_session.refresh(job)
    assert (job.state, job.error) == ("running", None)


def test_unflushed_bad_row_is_retried(app, db_session, teacher):
    serve(app)

    @jobs.register("demo")
    def handler(ctx):
        ctx.session.add(Job(teacher_id=teacher.id, kind="demo", state="bogus"))

    job = make_job(db_session, teacher)
    run(app, db_session, job)
    assert (job.state, job.attempts, job.error) == (
        "queued",
        1,
        jobs.GENERIC_FAILURE,
    )


@pytest.fixture
def threaded_app(engine, committed_teacher):
    """An app on its own connections: lane threads cannot share the per-test transaction."""
    app = create_app(
        Settings(database_url=TEST_DATABASE_URL, secret_key="test", daily_backup=False)
    )
    serve(app)
    return app


def run_lane_test(app, teacher_id, engine, second_kind, **options):
    """A job of kind `slow` holds the main loop; a second job must still run in its own lane."""
    entered, release, second_ran = (threading.Event() for _ in range(3))

    def slow(ctx):
        entered.set()
        release.wait(30)

    jobs.register("slow")(slow)
    jobs.register(second_kind, **options)(lambda ctx: second_ran.set())
    with Session(engine) as session:
        jobs.enqueue(session, teacher_id, "slow")
        session.commit()
        jobs.enqueue(session, teacher_id, second_kind)
        session.commit()
    stop = threading.Event()
    thread = threading.Thread(target=run_worker, args=(app, 0.01, stop))
    thread.start()
    try:
        assert entered.wait(5)
        assert second_ran.wait(5)
        assert not release.is_set()
    finally:
        release.set()
        stop.set()
        thread.join(5)
    assert not thread.is_alive()


def test_default_worker_runs_embedding_lane(threaded_app, committed_teacher, engine):
    run_lane_test(threaded_app, committed_teacher, engine, "emb", embed_only=True)


def test_default_worker_runs_local_lane(threaded_app, committed_teacher, engine):
    run_lane_test(threaded_app, committed_teacher, engine, "loc", needs_ollama=False)


def test_flagged_worker_starts_no_lanes(threaded_app, monkeypatch):
    started = []
    monkeypatch.setattr(worker, "_lane", lambda *args: started.append(args))
    stop = threading.Event()
    stop.set()
    run_worker(threaded_app, 0.01, stop, embed_only=True)
    assert started == []


def test_default_worker_starts_both_lanes(threaded_app, monkeypatch):
    started = []
    monkeypatch.setattr(worker, "_lane", lambda *args: started.append(args[3:]))
    stop = threading.Event()
    stop.set()
    run_worker(threaded_app, 0.01, stop)
    assert sorted(started) == [(False, True), (True, False)]


def other_teacher(db_session, email="b@example.com"):
    other = Teacher(email=email, name="B", password_hash="x")
    db_session.add(other)
    db_session.commit()
    return other


def register_w():
    jobs.register("w")(lambda ctx: None)


def test_claim_round_robins_between_teachers(db_session, teacher):
    register_w()
    b = other_teacher(db_session)
    a_jobs = [make_job(db_session, teacher, "w") for _ in range(3)]
    b_job = make_job(db_session, b, "w")
    teacher.last_job_started_at = LONG_AGO
    b.last_job_started_at = LONG_AGO + timedelta(days=1)
    db_session.commit()
    order = []
    while (got := jobs.claim(db_session)) is not None:
        got[0].state = "done"
        db_session.commit()
        order.append(got[0].id)
    assert order == [a_jobs[0].id, b_job.id, a_jobs[1].id, a_jobs[2].id]


def test_claim_runs_one_writing_job_per_teacher(db_session, teacher):
    register_w()
    b = other_teacher(db_session)
    make_job(db_session, teacher, "w", state="running", heartbeat_at=func.now())
    make_job(db_session, teacher, "w")
    b_job = make_job(db_session, b, "w")
    claimed, _ = jobs.claim(db_session)
    assert claimed.id == b_job.id
    assert jobs.claim(db_session) is None


def test_stale_running_job_does_not_block_its_teacher(db_session, teacher):
    register_w()
    make_job(db_session, teacher, "w", state="running", heartbeat_at=LONG_AGO)
    make_job(db_session, teacher, "w")
    got = jobs.claim(db_session)
    assert got is not None and got[0].teacher_id == teacher.id


def test_claim_sets_last_job_started_at(db_session, teacher):
    register_w()
    make_job(db_session, teacher, "w")
    assert jobs.claim(db_session) is not None
    db_session.refresh(teacher)
    assert teacher.last_job_started_at is not None


def test_embedding_job_runs_beside_writing_job_of_same_teacher(db_session, teacher):
    register_w()
    jobs.register("emb", embed_only=True)(lambda ctx: None)
    make_job(db_session, teacher, "w", state="running", heartbeat_at=func.now())
    emb = make_job(db_session, teacher, "emb")
    make_job(db_session, teacher, "emb")
    claimed, _ = jobs.claim(db_session, embed_only=True)
    assert claimed.id == emb.id
    assert jobs.claim(db_session, embed_only=True) is None


def test_local_jobs_ignore_the_teacher_cap(db_session, teacher):
    register_w()
    jobs.register("loc", needs_ollama=False)(lambda ctx: None)
    make_job(db_session, teacher, "w", state="running", heartbeat_at=func.now())
    make_job(db_session, teacher, "loc")
    make_job(db_session, teacher, "loc")
    assert jobs.claim(db_session, local_only=True)[0].kind == "loc"
    assert jobs.claim(db_session)[0].kind == "loc"


def test_two_workers_never_run_two_jobs_of_one_teacher(engine, committed_teacher):
    register_w()
    with Session(engine) as setup:
        setup.add_all(Job(teacher_id=committed_teacher, kind="w") for _ in range(2))
        setup.commit()
    barrier = threading.Barrier(2)
    claimed = []

    def work():
        with Session(engine) as session:
            barrier.wait()
            got = jobs.claim(session)
            if got is not None:
                claimed.append(got[0].id)

    threads = [threading.Thread(target=work) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(claimed) == 1


def test_status_partial_queued_behind_other_teachers(client, db_session, teacher):
    register_w()
    b = other_teacher(db_session)
    make_job(db_session, b, "w", state="running", heartbeat_at=func.now())
    job = make_job(db_session, teacher, "w")
    signed_in(client, teacher)
    assert "Queued behind other teachers" in client.get(f"/jobs/{job.id}").get_data(
        as_text=True
    )


def test_status_partial_queued_without_others(client, db_session, teacher):
    register_w()
    job = make_job(db_session, teacher, "w")
    signed_in(client, teacher)
    text = client.get(f"/jobs/{job.id}").get_data(as_text=True)
    assert "Queued" in text and "behind" not in text


def test_execute_skips_job_of_deleted_teacher(app, db_session, teacher):
    jobs.register("demo")(lambda ctx: pytest.fail("handler must not run"))
    make_job(db_session, teacher)
    claimed, claims = jobs.claim(db_session)
    seen = SimpleNamespace(id=claimed.id, kind="demo", teacher_id=teacher.id)
    db_session.execute(delete(Teacher).where(Teacher.id == teacher.id))
    db_session.commit()
    db_session.expunge_all()
    jobs.execute(db_session, seen, claims)
    assert db_session.scalar(select(func.count()).select_from(Job)) == 0
