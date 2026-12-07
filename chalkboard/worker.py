import logging
import threading
import time

from flask import Flask
from sqlalchemy.exc import SQLAlchemyError

from chalkboard.backup import daily_backup
from chalkboard.jobs import run_once

log = logging.getLogger(__name__)

BACKUP_CHECK_SECONDS = 300


def _lane(
    app: Flask,
    poll_seconds: float,
    stop: threading.Event,
    local_only: bool,
    embed_only: bool,
) -> None:
    """Run one kind of job until `stop` is set; a job in progress is always finished first."""
    while not stop.is_set():
        try:
            worked = run_once(app, local_only, embed_only)
        except SQLAlchemyError:
            log.exception("Worker could not reach the database")
            worked = False
        except Exception:
            log.exception("Worker lane failed")
            worked = False
        if not worked:
            stop.wait(poll_seconds)


def run_worker(
    app: Flask,
    poll_seconds: float = 2.0,
    stop: threading.Event | None = None,
    local_only: bool = False,
    embed_only: bool = False,
) -> None:
    """Run jobs until `stop` is set; a job in progress is always finished first.

    Without a flag, a local lane and an embedding lane run beside the main one, so a long writing job never
    holds up reading uploads, saving pages or detecting units."""
    stop = stop or threading.Event()
    lanes = []
    if not (local_only or embed_only):
        for name, flags in (
            ("worker-local", (True, False)),
            ("worker-embed", (False, True)),
        ):
            lane = threading.Thread(
                target=_lane,
                args=(app, poll_seconds, stop, *flags),
                name=name,
                daemon=True,
            )
            lane.start()
            lanes.append(lane)
    next_check = 0.0
    try:
        while not stop.is_set():
            if not (local_only or embed_only) and time.monotonic() >= next_check:
                next_check = time.monotonic() + BACKUP_CHECK_SECONDS
                try:
                    daily_backup(app)
                except Exception:
                    log.exception("Daily backup failed")
            try:
                worked = run_once(app, local_only, embed_only)
            except SQLAlchemyError:
                log.exception("Worker could not reach the database")
                worked = False
            if not worked:
                stop.wait(poll_seconds)
    finally:
        stop.set()
        for lane in lanes:
            lane.join()
