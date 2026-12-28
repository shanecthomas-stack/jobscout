"""The text of the user's work history, wherever the profile says it is, for the chat to read.

JobScout's own copy and local files are read directly. A Google Doc takes a while to fetch, so its text is kept in
chat/work-history.json and fetched again when it's a day old, or when the user says they've edited it.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path

from . import importer, paths

CACHE = paths.CHAT / "work-history.json"
MAX_AGE = timedelta(days=1)
_fetching = threading.Lock()


class HistoryError(ValueError):
    """A problem to show the user as is."""


def source() -> tuple[str, str]:
    """Where the profile says the history is: ("file", path), ("doc", id) or ("", why there is none)."""
    profile = paths.PROFILE.read_text(encoding="utf-8") if paths.PROFILE.exists() else ""
    value = importer.get_line(importer.section(profile, "Master work history"), "Source") or ""
    if not value or value.startswith("TODO"):
        return ("file", str(paths.HISTORY)) if paths.HISTORY.exists() else ("", "No work history has been set up yet.")
    if value.startswith(paths.HISTORY.name):
        return "file", str(paths.HISTORY)
    path = value.strip("\"'` ")
    if re.match(r"[A-Za-z]:[\\/]|[/~]", path):
        return "file", path
    m = re.search(r"/document/(?:u/\d+/)?d/([\w-]{20,})", value) or re.search(r"\b([\w-]{30,})", value)
    return ("doc", m[1]) if m else ("", f"The profile's work history source isn't something JobScout can read: {value}")


def _cached(doc: str) -> dict[str, str] | None:
    try:
        c = json.loads(CACHE.read_text(encoding="utf-8"))
        return c if c["doc"] == doc and c["text"] and c["at"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _stale(c: dict[str, str]) -> bool:
    return datetime.now() - datetime.fromisoformat(c["at"]) > MAX_AGE


def _fetch(doc: str) -> dict[str, str]:
    from . import apply
    asked = datetime.now().isoformat()
    with _fetching:
        c = _cached(doc)
        if c and c["at"] >= asked:              # another thread fetched it while this one waited
            return c
        try:
            out = apply.drive_session(f'Call {importer.DRIVE_READ} exactly once with fileId "{doc}". Then reply only: done',
                                      [importer.DRIVE_READ])
        except apply.ApplyError as e:
            raise HistoryError(str(e)) from e
        text = importer.doc_text(out, doc)
        if not text.strip():
            raise HistoryError("The work history Google Doc couldn't be read. Check that the Google Drive connector is on.")
        c = {"doc": doc, "at": datetime.now().isoformat(), "text": text}
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)
        return c


def load(refresh: bool = False) -> tuple[str, str]:
    """The text, and where it came from in words."""
    kind, where = source()
    if kind == "file":
        p = Path(where).expanduser()
        try:
            return importer.extract_text(p.name, p.read_bytes()), "the user's work history file"
        except OSError as e:
            raise HistoryError(f"The work history file couldn't be opened: {p}") from e
        except importer.ImportFailed as e:
            raise HistoryError(str(e)) from e
    if kind != "doc":
        raise HistoryError(where)
    c = _cached(where)
    if refresh or not c:
        c = _fetch(where)
    return c["text"], f"the user's Google Doc as of {c['at'][:16].replace('T', ' ')}"


def prepare() -> None:
    """Fetch a missing or old copy in the background, so the first question about it isn't slow."""
    kind, where = source()
    c = _cached(where) if kind == "doc" else None
    if kind != "doc" or (c and not _stale(c)) or _fetching.locked():
        return

    def go() -> None:
        try:
            _fetch(where)
        except HistoryError:
            pass                # the user hears about it if they ask something that needs it
    threading.Thread(target=go, daemon=True).start()
