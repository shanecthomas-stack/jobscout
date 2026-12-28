"""Résumé builds waiting their turn. Each job gets its own run, one after another, so one failure doesn't affect the rest.

A job is in the queue at most once. States: queued, building, paused (waits until the user continues) and failed (kept
until the user retries or removes it). A finished build leaves the queue; the import has already moved its job.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from typing import Any

from . import config, db, runner, schedule

BEFORE_SEARCH = timedelta(minutes=5)    # don't start a build this close to a scheduled search, or the search is skipped
AFTER_SEARCH = timedelta(minutes=2)     # time for a due search to start and take the run lock
MINUTES_EACH = (2, 4)                   # rough, for the estimate shown before starting

changes = 0                             # goes up with every change, so pages know when to redraw
_wake = threading.Event()


def _changed() -> None:
    global changes
    changes += 1
    _wake.set()


def items() -> list[dict[str, Any]]:
    """Everything in the queue with its job's name, in the order it will be built."""
    with db.connect() as con:
        return [dict(r) for r in con.execute(
            """SELECT q.*, j.company, j.title FROM build_queue q JOIN jobs j ON j.id=q.job_id
               ORDER BY q.state != 'building', q.id""")]


def add(job_ids: list[int], instructions: str = "", base: dict[str, Any] | None = None) -> int:
    """Queue builds. Jobs already waiting or building are left alone. Returns how many were added."""
    added = 0
    with db.connect() as con:
        for job_id in job_ids:
            con.execute("DELETE FROM build_queue WHERE job_id=? AND state IN ('failed', 'paused')", (job_id,))
            added += con.execute("INSERT OR IGNORE INTO build_queue(job_id, instructions, base, state, added_at) "
                                 "SELECT id, ?, ?, 'queued', ? FROM jobs WHERE id=?",
                                 (instructions, json.dumps(base) if base else "", db.now(), job_id)).rowcount
    _changed()
    return added


def _set(where: str, args: tuple, state: str, error: str = "") -> None:
    with db.connect() as con:
        con.execute(f"UPDATE build_queue SET state=?, error=? WHERE {where}", (state, error, *args))
    _changed()


def pause() -> None:
    """Hold everything that hasn't started. The build in progress finishes."""
    _set("state='queued'", (), "paused")


def resume() -> None:
    _set("state='paused'", (), "queued")


def retry(item_id: int) -> None:
    _set("id=? AND state='failed'", (item_id,), "queued")


def remove(item_id: int) -> None:
    """Take a job out of the queue, unless it's being built right now (Runs has a Stop button for that)."""
    with db.connect() as con:
        con.execute("DELETE FROM build_queue WHERE id=? AND state!='building'", (item_id,))
    _changed()


def search_near(now: datetime | None = None) -> datetime | None:
    """The scheduled search that's about to start or has only just been due, if any."""
    now = now or datetime.now()
    plan = config.load()["schedule"]
    try:
        due = schedule.upcoming(plan, now - AFTER_SEARCH, 1) if plan["enabled"] else []
    except schedule.ScheduleError:
        return None
    return due[0] if due and due[0] <= now + BEFORE_SEARCH else None


def waiting_for() -> str:
    """Why the next build can't start yet, in words, or ''."""
    run = runner.current()
    if run and run.active:
        return "" if run.kind == "build" else "Waiting for the current run to finish"
    if runner.lock_held():
        return "Waiting for a search to finish"
    near = search_near()
    return f"Waiting for the {schedule.nice(near.hour * 60 + near.minute)} search" if near else ""


# ───────────────────────────── the worker ─────────────────────────────

def _has_resume_since(job_id: int, when: str) -> bool:
    return any((r["created_at"] or "") >= when for r in db.resumes(job_id))


def recover() -> None:
    """Builds marked as running when nothing is: JobScout was closed during them. Put back, unless they did finish."""
    for q in items():
        if q["state"] == "building":
            if _has_resume_since(q["job_id"], q["started_at"]):
                _finish(q["id"])
            else:
                _set("id=?", (q["id"],), "queued")


def _finish(item_id: int) -> None:
    with db.connect() as con:
        con.execute("DELETE FROM build_queue WHERE id=?", (item_id,))
    _changed()


def step(failures: int = 0) -> int | None:
    """Build the next job, if one can start now. Returns the number of failures in a row, or None if nothing was done."""
    run = runner.current()
    if (run and run.active) or runner.lock_held():
        return None
    recover()
    item = next((q for q in items() if q["state"] == "queued"), None)
    if not item or search_near():
        return None
    job = db.job(item["job_id"])
    assert job
    before = {r["id"] for r in db.resumes(job["id"])}
    try:
        request = runner.build_request(job, item["instructions"] or "", json.loads(item["base"]) if item["base"] else None)
        run = runner.start("build", f'/job-scout --build "{request}"')
        if run is None:                 # something else started in the meantime
            return None
        with db.connect() as con:
            con.execute("UPDATE build_queue SET state='building', error='', started_at=? WHERE id=?", (db.now(), item["id"]))
        _changed()
        run.wait()
    except Exception as e:  # noqa: BLE001 - one bad build must not end the queue
        _set("id=?", (item["id"],), "failed", f"{type(e).__name__}: {e}")
        return failures + 1
    if any(r["id"] not in before for r in db.resumes(job["id"])):
        _finish(item["id"])
        return 0
    if run.status == "skipped":         # a search got in first
        _set("id=?", (item["id"],), "queued")
        return None
    if run.status == "cancelled":       # Stop means stop, not "on to the next one"
        _set("id=?", (item["id"],), "paused")
        pause()
        return 0
    errors = [text for kind, text in run.lines if kind == "error"]
    _set("id=?", (item["id"],), "failed",
         (errors[-1] if errors else run.result or "Claude finished without making a résumé.")[:500])
    if failures:                        # two in a row: probably a usage limit or a sign-in problem, not the job
        pause()
        return 0
    return failures + 1


def _work() -> None:
    failures = 0
    while True:
        try:
            done = step(failures)
        except Exception:  # noqa: BLE001 - a busy database, for example; try again shortly
            done = None
        if done is None:
            _wake.wait(3)
            _wake.clear()
        else:
            failures = done


def open_app() -> None:
    """When the app opens: hold what was left over until the user says to continue, and start the worker."""
    if not runner.lock_held():
        recover()
    pause()
    threading.Thread(target=_work, daemon=True, name="build-queue").start()
