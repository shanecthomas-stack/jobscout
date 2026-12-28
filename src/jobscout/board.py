"""How each Pipeline list is ordered: what it can be sorted by, and the choice remembered for it in settings.json."""
from __future__ import annotations

from typing import Any

from . import config, db

# sort: (name in the menu, normal direction, reversed direction)
SORTS = {
    "score": ("Score", "Highest first", "Lowest first"),
    "found": ("Date found", "Newest first", "Oldest first"),
    "applied": ("Date applied", "Newest first", "Oldest first"),
    "moved": ("Date moved here", "Newest first", "Oldest first"),
    "follow_up": ("Follow-up date", "Soonest first", "Latest first"),
}
FIELD = {"score": "score", "found": "first_seen", "applied": "applied_at", "moved": "stage_at", "follow_up": "next_date"}


def choices(status: str) -> list[str]:
    """The sorts a list offers; the first is what it uses until the user picks one."""
    if status == "new":
        return ["score", "found"]
    if status in ("shortlisted", "resume_ready"):
        return ["score", "found", "moved", "follow_up"]
    if status == "applied":             # no "moved": the applied date is the one that counts, and it can be back-dated
        return ["applied", "found", "score", "follow_up"]
    if status in db.CLOSED:
        return ["moved", "applied", "found", "score"]
    return ["moved", "applied", "found", "score", "follow_up"]


def current(cfg: dict[str, Any], status: str) -> tuple[str, bool]:
    """(sort, reversed) for a list. Anything unusable in the settings file means the default."""
    saved = cfg.get("board")
    saved = saved.get(status) if isinstance(saved, dict) else None
    if isinstance(saved, dict) and saved.get("sort") in choices(status):
        return saved["sort"], bool(saved.get("reverse"))
    return choices(status)[0], False


def remember(status: str, sort: str, reverse: bool) -> None:
    cfg = config.load()
    lists = cfg["board"] if isinstance(cfg.get("board"), dict) else {}
    cfg["board"] = lists | {status: {"sort": sort, "reverse": reverse}}
    config.save(cfg)


def order(jobs: list[dict[str, Any]], sort: str, reverse: bool = False) -> list[dict[str, Any]]:
    """Jobs without a value always go last, and jobs that tie are ordered by score."""
    def value(j: dict[str, Any]) -> Any:
        v = j.get(FIELD[sort])
        return v[:10] if sort == "found" and v else v           # by day, as shown on the tile

    by_score = sorted(jobs, key=lambda j: j.get("score") or 0, reverse=True)
    known = [j for j in by_score if value(j) not in (None, "")]
    down = (sort != "follow_up") != reverse                     # follow-ups normally start with the earliest
    return sorted(known, key=value, reverse=down) + [j for j in by_score if value(j) in (None, "")]
