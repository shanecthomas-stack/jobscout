"""When scheduled searches run: the same plan every day, or a plan per day. Pure logic; system.py makes the tasks.

A plan is a start time, a repeat interval in hours (0 = once) and an end time. Days that share a plan become one
Windows task that repeats, so a usual schedule needs one or two tasks rather than one per run.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_NAMES = {"MON": "Mon", "TUE": "Tue", "WED": "Wed", "THU": "Thu", "FRI": "Fri", "SAT": "Sat", "SUN": "Sun"}
REPEATS = {0: "Once", 1: "Every hour", 2: "Every 2 hours", 3: "Every 3 hours", 4: "Every 4 hours",
           6: "Every 6 hours", 8: "Every 8 hours", 12: "Every 12 hours"}
COST_PER_RUN = (0.5, 1.5)        # rough range of Claude usage for one search, in dollars


class ScheduleError(ValueError):
    """A problem to show the user as is."""


def minutes(hhmm: str) -> int:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (hhmm or "").strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ScheduleError(f"“{hhmm}” isn't a time. Use the 24-hour clock, such as 07:30 or 19:00.")
    return int(m[1]) * 60 + int(m[2])


def hhmm(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def nice(total: int) -> str:
    """7:30 AM, 3 PM."""
    h, m = divmod(total, 60)
    return f"{(h % 12) or 12}{f':{m:02d}' if m else ''} {'AM' if h < 12 else 'PM'}"


def day_plan(s: dict[str, Any], day: str) -> dict[str, Any] | None:
    """The plan for one day, or None if there's no run that day."""
    if s.get("per_day"):
        p = (s.get("day") or {}).get(day) or {}
        if not p.get("on"):
            return None
        return {"start": p.get("start", s["start"]), "repeat": int(p.get("repeat", 0)), "until": p.get("until", s["until"])}
    if day not in s.get("days", []):
        return None
    return {"start": s["start"], "repeat": int(s.get("repeat", 0)), "until": s.get("until", "19:00")}


def times(plan: dict[str, Any]) -> list[int]:
    """Run times in minutes after midnight. Checks the plan."""
    start = minutes(plan["start"])
    if plan["repeat"] not in REPEATS:
        raise ScheduleError("Choose how often to repeat.")
    if not plan["repeat"]:
        return [start]
    until = minutes(plan["until"])
    if until <= start:
        raise ScheduleError(f"The end time ({nice(until)}) must be later than the start ({nice(start)}) on the same day.")
    return list(range(start, until + 1, plan["repeat"] * 60))


def groups(s: dict[str, Any]) -> list[dict[str, Any]]:
    """Days that share a plan, in week order: [{"days": [...], "start", "repeat", "until", "times": [...]}]."""
    out: list[dict[str, Any]] = []
    for d in DAYS:
        p = day_plan(s, d)
        if not p:
            continue
        key = (p["start"], p["repeat"], p["until"] if p["repeat"] else "")
        g = next((g for g in out if (g["start"], g["repeat"], g["until"] if g["repeat"] else "") == key), None)
        if g:
            g["days"].append(d)
        else:
            out.append({**p, "days": [d], "times": times(p)})
    if not out:
        raise ScheduleError("Turn on at least one day.")
    return out


def days_label(days: list[str]) -> str:
    """MON..FRI → Mon–Fri; MON,WED → Mon, Wed."""
    idx = [DAYS.index(d) for d in days]
    if len(idx) == 7:
        return "Every day"
    if len(idx) > 2 and idx == list(range(idx[0], idx[-1] + 1)):
        return f"{DAY_NAMES[days[0]]}–{DAY_NAMES[days[-1]]}"
    return ", ".join(DAY_NAMES[d] for d in days)


def summary(s: dict[str, Any]) -> list[str]:
    """One line per group, then the week's total and a rough cost."""
    gs = groups(s)
    lines = []
    for g in gs:
        when = ", ".join(nice(t) for t in g["times"])
        lines.append(f"{days_label(g['days'])}: {len(g['times'])} run{'s' if len(g['times']) > 1 else ''} a day ({when})")
    week = sum(len(g["times"]) * len(g["days"]) for g in gs)
    lo, hi = (round(week * c) for c in COST_PER_RUN)
    lines.append(f"{week} run{'s' if week != 1 else ''} a week, very roughly ${lo}–{hi} of Claude usage.")
    return lines


def upcoming(s: dict[str, Any], now: datetime | None = None, count: int = 5) -> list[datetime]:
    now = now or datetime.now()
    out: list[datetime] = []
    for offset in range(8):
        day = date.fromordinal(now.date().toordinal() + offset)
        p = day_plan(s, DAYS[day.weekday()])
        for t in times(p) if p else []:
            when = datetime.combine(day, datetime.min.time()) + timedelta(minutes=t)
            if when > now:
                out.append(when)
    return sorted(out)[:count]


def task_name(days: list[str]) -> str:
    return f"JobScout run ({days_label(days)})".replace("–", "-")


def task_args(g: dict[str, Any], command: str) -> list[str]:
    """schtasks /Create arguments for one group. Repeats use the task's own repetition, so it's one task per group."""
    args = ["schtasks", "/Create", "/F", "/TN", task_name(g["days"]), "/TR", command, "/ST", g["start"]]
    args += ["/SC", "DAILY"] if len(g["days"]) == 7 else ["/SC", "WEEKLY", "/D", ",".join(g["days"])]
    if g["repeat"]:
        span = minutes(g["until"]) - minutes(g["start"]) + 1       # +1 so the run at the end time still happens
        args += ["/RI", str(g["repeat"] * 60), "/DU", f"{span // 60:04d}:{span % 60:02d}"]
    return args
