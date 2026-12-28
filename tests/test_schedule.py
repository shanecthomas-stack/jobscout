import json
import os
import threading
import time
from datetime import datetime, timedelta

import pytest

from jobscout import config, db, paths, runner, schedule, system

WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI"]


def plan(**kw):
    return {"enabled": True, "days": WEEKDAYS, "start": "07:30", "repeat": 0, "until": "19:00", "per_day": False,
            "day": {}} | kw


def test_once_a_day_is_one_task_like_before():
    (g,) = schedule.groups(plan())
    assert g["days"] == WEEKDAYS and g["times"] == [450]
    assert schedule.task_args(g, "run") == ["schtasks", "/Create", "/F", "/TN", "JobScout run (Mon-Fri)", "/TR", "run",
                                            "/ST", "07:30", "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI"]


def test_repeating_runs_use_the_tasks_own_repetition():
    (g,) = schedule.groups(plan(days=schedule.DAYS, repeat=4, until="19:30"))
    assert [schedule.nice(t) for t in g["times"]] == ["7:30 AM", "11:30 AM", "3:30 PM", "7:30 PM"]
    args = schedule.task_args(g, "run")
    assert args[args.index("/SC") + 1] == "DAILY" and args[-4:] == ["/RI", "240", "/DU", "0012:01"]
    assert schedule.summary(plan(days=schedule.DAYS, repeat=4, until="19:30"))[-1].startswith("28 runs a week")


def test_days_with_the_same_plan_share_a_task():
    day = {d: {"on": True, "start": "07:30", "repeat": 4, "until": "19:30"} for d in WEEKDAYS}
    day |= {"SAT": {"on": True, "start": "09:00", "repeat": 0, "until": "19:00"}, "SUN": {"on": False}}
    gs = schedule.groups(plan(per_day=True, day=day))
    assert [g["days"] for g in gs] == [WEEKDAYS, ["SAT"]]
    assert [schedule.task_name(g["days"]) for g in gs] == ["JobScout run (Mon-Fri)", "JobScout run (Sat)"]


@pytest.mark.parametrize("bad,message", [({"until": "07:00", "repeat": 2}, "later than the start"),
                                         ({"start": "25:00"}, "isn't a time"), ({"days": []}, "at least one day")])
def test_plans_that_cant_work_are_explained(bad, message):
    with pytest.raises(schedule.ScheduleError, match=message):
        schedule.groups(plan(**bad))


@pytest.mark.parametrize("hours", range(1, 13))
def test_every_interval_up_to_12_hours(hours):
    assert hours in schedule.REPEATS
    (g,) = schedule.groups(plan(start="06:00", repeat=hours, until="20:00"))
    assert len(g["times"]) == 14 // hours + 1
    args = schedule.task_args(g, "run")
    assert args[args.index("/RI") + 1] == str(hours * 60)


def test_an_interval_longer_than_the_window_is_a_single_run():
    (g,) = schedule.groups(plan(repeat=11, until="11:30"))
    assert g["times"] == [450] and "/RI" not in schedule.task_args(g, "run")


def test_upcoming_runs():
    monday_noon = datetime(2026, 12, 21, 12, 0)
    soon = schedule.upcoming(plan(repeat=4, until="19:30"), now=monday_noon, count=3)
    assert soon == [datetime(2026, 12, 21, 15, 30), datetime(2026, 12, 21, 19, 30), datetime(2026, 12, 22, 7, 30)]


def test_saving_replaces_every_jobscout_task(monkeypatch):
    calls = []
    monkeypatch.setattr(system.os, "name", "nt")
    monkeypatch.setattr(system, "tasks", lambda fresh=False: [{"name": "JobScout run (Mon-Fri)"}])
    monkeypatch.setattr(system, "_sh", lambda args: calls.append(args) or type("R", (), {"returncode": 0, "stdout": "",
                                                                                         "stderr": ""})())
    ok, _ = system.schedule_apply(plan(per_day=True, day={"MON": {"on": True, "start": "07:30", "repeat": 0},
                                                          "SAT": {"on": True, "start": "09:00", "repeat": 0}}))
    deleted = sorted(c[c.index("/TN") + 1] for c in calls if "/Delete" in c)
    made = [c[c.index("/TN") + 1] for c in calls if "/Create" in c]
    assert ok and deleted == ["JobScout daily run", "JobScout run (Mon-Fri)"] and made == ["JobScout run (Mon)",
                                                                                          "JobScout run (Sat)"]


def test_a_bad_plan_changes_nothing_in_windows(monkeypatch):
    calls = []
    monkeypatch.setattr(system.os, "name", "nt")
    monkeypatch.setattr(system, "_sh", lambda args: calls.append(args))
    with pytest.raises(schedule.ScheduleError):
        system.schedule_apply(plan(start="7"))
    assert calls == []


def test_settings_with_one_time_become_a_start():
    paths.SETTINGS.write_text(json.dumps({"schedule": {"enabled": True, "time": "06:45", "days": ["MON"]}}),
                              encoding="utf-8")
    s = config.load()["schedule"]
    assert s["start"] == "06:45" and "time" not in s and s["repeat"] == 0 and s["days"] == ["MON"]


def finished_search(resumes, started=None, prompt="/job-scout --max 5"):
    run_id = db.start_run("scheduled", prompt, "")
    db.finish_run(run_id, "done", 0, "", resumes=resumes)
    if started:
        with db.connect() as con:
            con.execute("UPDATE runs SET started_at=? WHERE id=?", (started, run_id))


def test_daily_limit_lowers_the_runs_own_limit():
    cfg = config.load()
    cfg["run"] |= {"max": 5, "max_per_day": 10}
    assert "--max 5 " in runner.scan_prompt(cfg)
    finished_search(7)
    assert "--max 3 " in runner.scan_prompt(cfg)
    finished_search(4)
    assert "--max 0 " in runner.scan_prompt(cfg) and "--max 5 " in runner.scan_prompt(cfg, dry_run=True)
    finished_search(9, started=(datetime.now() - timedelta(days=1)).isoformat(timespec="seconds"))
    assert db.resumes_today() == 11                                     # yesterday's don't count


def test_scheduled_runs_look_back_to_the_last_search():
    cfg = config.load()
    assert "--after" not in runner.scan_prompt(cfg, scheduled=True)     # no search yet: the usual --since
    started = datetime.now() - timedelta(hours=3)
    finished_search(0, started=started.isoformat(timespec="seconds"))
    finished_search(0, prompt="/job-scout --dry-run")                    # dry runs don't count
    prompt = runner.scan_prompt(cfg, scheduled=True)
    after = int(prompt.split("--after ")[1].split()[0])
    assert abs(after - (started - runner.LOOKBACK_MARGIN).timestamp()) < 2
    assert "--after" not in runner.scan_prompt(cfg)                     # searches from the app keep --since


def test_one_run_at_a_time_even_across_processes():
    assert runner._take_run_lock()
    try:
        assert not runner._take_run_lock()                                       # this process holds it
        run = runner.Run(kind="scheduled", prompt="/job-scout")
        runner._execute(run)
        assert run.status == "skipped" and db.runs(1)[0]["status"] == "skipped"
    finally:
        runner._free_run_lock()
    lock = paths.DATA / "run.lock"
    lock.write_text(json.dumps({"pid": 999999, "at": datetime.now().isoformat()}), encoding="utf-8")
    assert runner._take_run_lock()                                               # left by a process that's gone
    runner._free_run_lock()
    lock.write_text(json.dumps({"pid": os.getpid(), "at": (datetime.now() - timedelta(hours=4)).isoformat()}),
                    encoding="utf-8")
    assert runner._take_run_lock()                                               # too old to be a real run
    runner._free_run_lock()


def test_the_app_can_start_a_run(monkeypatch):
    """The app's buttons go through start(), scheduled runs through run_blocking()."""
    release, ran = threading.Event(), []

    def execute(run):
        release.wait(10)
        ran.append(run.kind)
        run.status = "done"
    monkeypatch.setattr(runner, "_execute_locked", execute)
    monkeypatch.setattr(runner, "_current", None)
    run = runner.start("import", "x")
    assert run and runner.current() is run
    assert runner.start("manual", "y") is None                          # one at a time
    release.set()
    for _ in range(200):
        if not run.active and not (paths.DATA / "run.lock").exists():
            break
        time.sleep(0.02)
    assert ran == ["import"] and run.status == "done" and not (paths.DATA / "run.lock").exists()
