import json
from datetime import datetime, timedelta

import pytest

from jobscout import build_queue as queue
from jobscout import config, db, ingest, paths, runner


@pytest.fixture
def builds(monkeypatch):
    """Stands in for Claude: `plan` says how each build in turn ends (default: with a résumé)."""
    seen, plan = [], []

    def execute(run):
        request = json.loads(open(run.prompt.split('"')[1], encoding="utf-8").read())
        seen.append(request)
        end = plan.pop(0) if plan else "done"
        if end == "done":
            job = next(j for j in db.jobs() if j["key"] == request["job"]["key"])
            ingest.attach_resume(job["id"], link=f"https://example.com/{len(seen)}")
        elif end == "failed":
            run.lines.append(("error", "Usage limit reached"))
        run.status = "done" if end == "nothing" else end
    monkeypatch.setattr(runner, "_execute_locked", execute)
    monkeypatch.setattr(runner, "_current", None)
    return seen, plan


def jobs(n):
    return [ingest.add_manual(f"Company {i}", "Engineer") for i in range(n)]


def states():
    return [q["state"] for q in queue.items()]


def test_builds_run_one_at_a_time_and_jobs_move_to_resume_ready(builds):
    seen, _ = builds
    ids = jobs(3)
    assert queue.add(ids, "One page") == 3
    assert db.job(ids[0])["build_state"] == "queued"
    assert queue.step() == 0
    assert [db.job(i)["status"] for i in ids] == ["resume_ready", "shortlisted", "shortlisted"] and states() == ["queued", "queued"]
    queue.step(), queue.step()
    assert [s["job"]["company"] for s in seen] == ["Company 0", "Company 1", "Company 2"]
    assert seen[2]["instructions"] == "One page" and states() == [] and queue.step() is None


def test_a_job_is_queued_once():
    ids = jobs(1)
    assert (queue.add(ids), queue.add(ids), queue.add([999])) == (1, 0, 0)


def test_one_failure_does_not_stop_the_others(builds):
    _, plan = builds
    plan += ["failed", "done"]
    ids = jobs(2)
    queue.add(ids)
    assert queue.step(0) == 1 and queue.step(1) == 0
    [left] = queue.items()
    assert (left["job_id"], left["state"], left["error"]) == (ids[0], "failed", "Usage limit reached")
    queue.retry(left["id"])
    assert queue.step() == 0 and states() == []


def test_two_failures_in_a_row_hold_the_rest(builds):
    _, plan = builds
    plan += ["failed", "nothing"]
    queue.add(jobs(4))
    queue.step(queue.step(0))
    assert states() == ["failed", "failed", "paused", "paused"] and queue.step() is None
    queue.resume()
    assert queue.step() == 0


def test_stopping_a_build_holds_everything(builds):
    _, plan = builds
    plan += ["cancelled"]
    queue.add(jobs(2))
    queue.step()
    assert states() == ["paused", "paused"]


def test_waits_while_another_run_is_going(builds):
    queue.add(jobs(1))
    assert runner._take_run_lock()
    try:
        assert queue.step() is None and states() == ["queued"] and "search" in queue.waiting_for()
    finally:
        runner._free_run_lock()
    assert db.runs() == [] and queue.step() == 0


def test_makes_way_for_a_scheduled_search(builds):
    cfg = config.load()
    cfg["schedule"] |= {"enabled": True, "days": ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"], "start": "09:00"}
    config.save(cfg)
    nine = datetime(2026, 12, 28, 9, 0)
    near = {m: queue.search_near(nine + timedelta(minutes=m)) for m in (-6, -5, 0, 1, 3)}
    assert near == {-6: None, -5: nine, 0: nine, 1: nine, 3: None}


def test_leftovers_wait_for_the_user_when_the_app_reopens(monkeypatch):
    monkeypatch.setattr(queue.threading, "Thread", lambda **k: type("T", (), {"start": lambda self: None})())
    ids = jobs(3)
    queue.add(ids)
    with db.connect() as con:           # the app was closed during these two; the second had finished
        con.execute("UPDATE build_queue SET state='building', started_at='2026-01-01T00:00:00' WHERE job_id IN (?,?)", ids[:2])
    ingest.attach_resume(ids[1], link="https://example.com/x")
    queue.open_app()
    assert [(q["job_id"], q["state"]) for q in queue.items()] == [(ids[0], "paused"), (ids[2], "paused")]


def test_remove_leaves_a_running_build_alone_and_deleted_jobs_drop_out():
    ids = jobs(3)
    queue.add(ids)
    with db.connect() as con:
        con.execute("UPDATE build_queue SET state='building' WHERE job_id=?", (ids[0],))
    for q in queue.items()[:2]:
        queue.remove(q["id"])
    assert [q["job_id"] for q in queue.items()] == [ids[0], ids[2]]
    db.delete_job(ids[2])
    assert [q["job_id"] for q in queue.items()] == [ids[0]]
    assert paths.DB.exists()
