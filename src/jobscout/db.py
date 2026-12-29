"""SQLite tracker: jobs, résumé versions, status history and runs."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterator

from . import paths

# The application workflow, in board order. The last three are "closed" lanes.
STATUSES = [
    ("new", "New", "#64748b"),
    ("shortlisted", "Shortlisted", "#a78bfa"),
    ("resume_ready", "Résumé ready", "#38bdf8"),
    ("applied", "Applied", "#22d3ee"),
    ("screening", "Screening", "#34d399"),
    ("interviewing", "Interviewing", "#a3e635"),
    ("offer", "Offer", "#facc15"),
    ("rejected", "Rejected", "#f87171"),
    ("withdrawn", "Withdrawn", "#fb923c"),
    ("skipped", "Skipped", "#475569"),
]
OPEN = [s for s, _, _ in STATUSES[:7]]
CLOSED = [s for s, _, _ in STATUSES[7:]]
LABEL = {s: l for s, l, _ in STATUSES}
COLOR = {s: c for s, _, c in STATUSES}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    source TEXT, company TEXT, title TEXT, location TEXT, remote TEXT, comp TEXT, url TEXT,
    score INTEGER, decision TEXT, reason TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    first_seen TEXT, updated_at TEXT,
    description TEXT DEFAULT '',
    fit TEXT DEFAULT '{}',            -- JSON: why, gaps, talking_points, flags
    notes TEXT DEFAULT '',            -- the user's own markdown notes
    starred INTEGER DEFAULT 0,
    next_step TEXT DEFAULT '', next_date TEXT DEFAULT '',
    application TEXT DEFAULT '{}',    -- JSON, see apply.py
    opened_at TEXT DEFAULT ''         -- when the user last opened it; '' = new to them (highlighted)
);
CREATE TABLE IF NOT EXISTS resumes (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, created_at TEXT,
    drive_url TEXT, html_path TEXT, instructions TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pinned (    -- résumés kept for reuse, see pinned.py
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL, description TEXT DEFAULT '',
    created_at TEXT, taken_at TEXT,       -- when it was pinned; when its content was last taken from the Doc
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL, version INTEGER, source_label TEXT DEFAULT '',
    source_url TEXT DEFAULT '',           -- the Google Doc it was copied from; '' = a file
    drive_url TEXT DEFAULT '', file TEXT DEFAULT '',
    state TEXT DEFAULT 'copying', error TEXT DEFAULT ''      -- copying | ready | failed
);
CREATE TABLE IF NOT EXISTS pinned_uses (
    id INTEGER PRIMARY KEY,
    pinned_id INTEGER NOT NULL REFERENCES pinned(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at TEXT, how TEXT                     -- as is | tailored
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at TEXT, kind TEXT, from_status TEXT, to_status TEXT, text TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT, finished_at TEXT, kind TEXT, prompt TEXT,
    status TEXT, exit_code INTEGER, log_path TEXT, summary TEXT DEFAULT '',
    resumes INTEGER DEFAULT 0         -- résumés this run built (for the daily limit)
);
CREATE TABLE IF NOT EXISTS build_queue (    -- résumé builds waiting their turn, see build_queue.py
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER UNIQUE NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    instructions TEXT DEFAULT '', base TEXT DEFAULT '',      -- base: JSON, the pinned résumé to start from
    state TEXT NOT NULL, error TEXT DEFAULT '',              -- queued | building | paused | failed
    added_at TEXT, started_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chats (     -- Ask Claude, see chat.py
    id INTEGER PRIMARY KEY,
    title TEXT, created_at TEXT, updated_at TEXT,
    session_id TEXT DEFAULT '',           -- the Claude Code session with Claude's own memory of the chat
    notes_seen TEXT DEFAULT ''            -- the notes as Claude last got them in this chat
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    at TEXT, role TEXT, text TEXT         -- role: user | assistant | error
);
CREATE TABLE IF NOT EXISTS chat_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS ix_chat_messages ON chat_messages(chat_id);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS ix_events_job ON events(job_id);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(paths.DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init() -> None:
    paths.ensure()
    with connect() as con:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)
        if "application" not in {r["name"] for r in con.execute("PRAGMA table_info(jobs)")}:      # added after 0.1.0
            con.execute("ALTER TABLE jobs ADD COLUMN application TEXT DEFAULT '{}'")
        if "resumes" not in {r["name"] for r in con.execute("PRAGMA table_info(runs)")}:          # added in 0.3
            con.execute("ALTER TABLE runs ADD COLUMN resumes INTEGER DEFAULT 0")
        if "opened_at" not in {r["name"] for r in con.execute("PRAGMA table_info(jobs)")}:        # added in 0.3
            con.execute("ALTER TABLE jobs ADD COLUMN opened_at TEXT DEFAULT ''")
            # Only the last day's résumés start out highlighted, not everything found before this version.
            con.execute("UPDATE jobs SET opened_at=? WHERE NOT (status='resume_ready' AND COALESCE(first_seen, '') >= ?)",
                        (now(), (date.today() - timedelta(days=1)).isoformat()))
        # A run still marked "running" from an earlier session was interrupted (app closed or PC restarted).
        con.execute("UPDATE runs SET status='interrupted', finished_at=COALESCE(finished_at, ?) WHERE status='running'",
                    (now(),))


def job_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for col in ("fit", "application"):
        try:
            d[col] = json.loads(d.get(col) or "{}")
        except json.JSONDecodeError:
            d[col] = {}
    return d


def jobs(where: str = "1=1", args: tuple = ()) -> list[dict[str, Any]]:
    with connect() as con:
        rows = con.execute(
            f"""SELECT j.*, (SELECT drive_url FROM resumes r WHERE r.job_id=j.id ORDER BY version DESC LIMIT 1) AS resume_url,
                       (SELECT COUNT(*) FROM resumes r WHERE r.job_id=j.id) AS resume_count,
                       (SELECT MIN(at) FROM events e WHERE e.job_id=j.id AND e.to_status='applied'
                            AND e.kind IN ('status', 'applied')) AS applied_at,
                       (SELECT MAX(at) FROM events e WHERE e.job_id=j.id AND e.to_status=j.status) AS stage_at,
                       (SELECT state FROM build_queue q WHERE q.job_id=j.id) AS build_state,
                       (SELECT error FROM build_queue q WHERE q.job_id=j.id) AS build_error
                FROM jobs j WHERE {where} ORDER BY COALESCE(score,0) DESC, first_seen DESC""", args).fetchall()
    return [job_dict(r) for r in rows]


def job(job_id: int) -> dict[str, Any] | None:
    r = jobs("j.id = ?", (job_id,))
    return r[0] if r else None


def resumes(job_id: int) -> list[dict[str, Any]]:
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM resumes WHERE job_id=? ORDER BY version DESC", (job_id,))]


def all_resumes() -> list[dict[str, Any]]:
    """Every résumé version with its job, newest first."""
    with connect() as con:
        return [dict(r) for r in con.execute(
            """SELECT r.*, j.company, j.title, j.score, j.status FROM resumes r JOIN jobs j ON j.id=r.job_id
               ORDER BY r.created_at DESC, r.id DESC""")]


def events(job_id: int) -> list[dict[str, Any]]:
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM events WHERE job_id=? ORDER BY at DESC, id DESC", (job_id,))]


def add_event(con: sqlite3.Connection, job_id: int, kind: str, text: str = "",
              from_status: str | None = None, to_status: str | None = None, at: str | None = None) -> None:
    con.execute("INSERT INTO events(job_id, at, kind, from_status, to_status, text) VALUES (?,?,?,?,?,?)",
                (job_id, at or now(), kind, from_status, to_status, text))


def set_status(job_id: int, status: str, note: str = "") -> None:
    with connect() as con:
        old = con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not old or old["status"] == status:
            return
        con.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=?", (status, now(), job_id))
        add_event(con, job_id, "status", note, old["status"], status)
        if status == "applied":
            record_sent(con, job_id)


def update_application(job_id: int, **values: Any) -> None:
    with connect() as con:
        merge_application(con, job_id, values)


def application(con: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    row = con.execute("SELECT application FROM jobs WHERE id=?", (job_id,)).fetchone()
    return json.loads(row["application"] or "{}") if row else {}


def merge_application(con: sqlite3.Connection, job_id: int, values: dict[str, Any]) -> None:
    con.execute("UPDATE jobs SET application=? WHERE id=?", (json.dumps(application(con, job_id) | values), job_id))


def record_sent(con: sqlite3.Connection, job_id: int) -> None:
    """Remember the prepared résumé and the chosen cover letter as the ones that were sent."""
    a = application(con, job_id)
    letter = (a.get("letter") or "") if a.get("letter_mode") in ("mine", "ai") else ""
    sent = {"sent_file": a.get("file") or "", "sent_version": a.get("version"), "sent_letter": letter,
            "sent_letter_file": (a.get("letter_file") or "") if letter else ""}
    if not (sent["sent_file"] or letter) or all((a.get(k) or "") == (v or "") for k, v in sent.items()):
        return
    merge_application(con, job_id, sent | {"sent_on": now()[:10]})
    parts = [f"résumé v{a['version']} ({a['file']})"] if a.get("file") else []
    parts += ["a cover letter"] if letter else []
    add_event(con, job_id, "resume", "Applied with " + " and ".join(parts))


def sent_summary(a: dict[str, Any]) -> str:
    """What was recorded as sent, in words: 'résumé v2 and a cover letter', or ''."""
    parts = [f"résumé v{a['sent_version']}"] if a.get("sent_version") else []
    parts += ["a cover letter"] if a.get("sent_letter") else []
    return " and ".join(parts)


def record_sent_version(job_id: int, version: int, day: str) -> None:
    """Remember which résumé version went out with an application made outside JobScout."""
    with connect() as con:
        merge_application(con, job_id, {"sent_version": version, "sent_on": day, "sent_file": ""})
        add_event(con, job_id, "resume", f"Applied with résumé v{version}")


def update_fields(job_id: int, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as con:
        con.execute(f"UPDATE jobs SET {cols}, updated_at=? WHERE id=?", (*fields.values(), now(), job_id))


def add_note_event(job_id: int, text: str) -> None:
    with connect() as con:
        add_event(con, job_id, "note", text)


def delete_job(job_id: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def counts() -> dict[str, int]:
    with connect() as con:
        return {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}


def runs(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))]


def start_run(kind: str, prompt: str, log_path: str) -> int:
    with connect() as con:
        cur = con.execute("INSERT INTO runs(started_at, kind, prompt, status, log_path) VALUES (?,?,?,?,?)",
                          (now(), kind, prompt, "running", log_path))
        return int(cur.lastrowid)


def finish_run(run_id: int, status: str, exit_code: int | None, summary: str = "", resumes: int = 0) -> None:
    with connect() as con:
        con.execute("UPDATE runs SET finished_at=?, status=?, exit_code=?, summary=?, resumes=? WHERE id=?",
                    (now(), status, exit_code, summary, resumes, run_id))


SEARCHES = ("scheduled", "manual")


def resumes_today() -> int:
    """Résumés built by searches today, for Most résumés per day."""
    with connect() as con:
        return con.execute("SELECT COALESCE(SUM(resumes), 0) FROM runs WHERE kind IN (?, ?) AND started_at >= ?",
                           (*SEARCHES, date.today().isoformat())).fetchone()[0]


def last_search_start() -> str:
    """When the last finished search that wasn't a dry run started, or ''."""
    with connect() as con:
        r = con.execute("SELECT started_at FROM runs WHERE kind IN (?, ?) AND status='done' AND prompt NOT LIKE "
                        "'%--dry-run%' ORDER BY started_at DESC LIMIT 1", SEARCHES).fetchone()
        return r[0] if r else ""


def note_run(run_id: int, text: str) -> None:
    """Add a line to a finished run's summary."""
    with connect() as con:
        con.execute("UPDATE runs SET summary=TRIM(COALESCE(summary, '') || char(10) || char(10) || ?, char(10)) WHERE id=?",
                    (text, run_id))


def mark_opened(job_id: int) -> bool:
    """Record that the user opened a job. Returns whether it was new to them."""
    with connect() as con:
        return con.execute("UPDATE jobs SET opened_at=? WHERE id=? AND COALESCE(opened_at, '')=''",
                           (now(), job_id)).rowcount > 0


def unseen_count(min_score: int = 60) -> int:
    """Open jobs the user hasn't opened yet, counted the way the Pipeline shows them (weak new jobs are hidden there)."""
    with connect() as con:
        return con.execute(
            f"""SELECT COUNT(*) FROM jobs WHERE COALESCE(opened_at, '')='' AND status IN ({",".join("?" * len(OPEN))})
                AND (status != 'new' OR COALESCE(score, 0) >= ?)""", (*OPEN, min_score)).fetchone()[0]


def mark_all_opened() -> None:
    with connect() as con:
        con.execute("UPDATE jobs SET opened_at=? WHERE COALESCE(opened_at, '')=''", (now(),))


SOURCE_LABEL = {"linkedin": "LinkedIn", "upwork": "Upwork", "indeed": "Indeed", "glassdoor": "Glassdoor", "dice": "Dice",
                "wellfound": "Wellfound", "manual": "Added by you"}


def source_label(source: str | None) -> str:
    s = (source or "").strip()
    return SOURCE_LABEL.get(s.lower(), s[:1].upper() + s[1:])


def write_seen() -> None:
    """Export every tracked key so the skill can skip jobs it has already scored."""
    with connect() as con:
        keys = [r[0] for r in con.execute("SELECT key FROM jobs ORDER BY key")]
    paths.SEEN.write_text("\n".join(keys) + ("\n" if keys else ""), encoding="utf-8")
