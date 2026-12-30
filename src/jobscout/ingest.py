"""Bring results into the tracker: skill output (inbox/*.json), the old tracker.csv, manual adds.

Inbox file format (written by the job-scout skill, one file per run):

{
  "run":  {"started": "...", "mode": "scan" | "url" | "build", "summary_url": "...", "notes": [...], "errors": [...]},
  "jobs": [{
      "key": "...", "source": "linkedin|upwork|indeed|manual|...",
      "company": "...", "title": "...", "location": "...", "remote": "remote|hybrid|onsite|",
      "comp": "...", "url": "...", "score": 0-100,
      "decision": "tailored|next_up|below|skip", "reason": "one line",
      "description": "posting text or summary",
      "why": [...], "gaps": [...], "talking_points": [...], "flags": [...],
      "resume": {"drive_url": "...", "html_file": "resumes/<slug>/<file>.html", "instructions": "..."},
      "cover_letter": "plain text, only if the run was asked for one"
  }]
}
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import db, letters, paths

STATUS_FOR_DECISION = {"tailored": "resume_ready", "skip": "skipped"}
# File types accepted for a résumé the user adds. Nothing here can run as a program.
RESUME_TYPES = (".pdf", ".docx", ".doc", ".odt", ".rtf", ".txt", ".md", ".html", ".htm")
FIT_KEYS = ("why", "gaps", "talking_points", "flags")


def _key(j: dict[str, Any]) -> str:
    if j.get("key"):
        return str(j["key"]).strip()
    return "|".join(str(j.get(k, "")).strip().lower() for k in ("company", "title", "location"))


# Added to links by ads and emails; the same posting can have different ones.
TRACKING = re.compile(r"utm_\w+|gclid|fbclid|msclkid|gh_src|lever-source|trk|trackingid|refid", re.I)


def same_link(url: str) -> str:
    """A link in a form that's equal for two links to the same posting, or "" if it isn't a web link."""
    try:
        u = urlsplit((url or "").strip())
    except ValueError:
        return ""
    if u.scheme.lower() not in ("http", "https") or not u.netloc:
        return ""
    query = sorted((k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACKING.fullmatch(k))
    # Some job sites have the job after the #: a path ("#/job/1") or an id ("#job-1"). Others ("#top") are just a place.
    page = u.fragment if u.fragment.startswith(("/", "!")) or re.search(r"\d", u.fragment) else ""
    return f"{u.netloc.lower()}{u.path.rstrip('/')}?{urlencode(query)}#{page}"


def _tracked_as(j: dict[str, Any], con) -> dict[str, Any]:
    """A job the user gave the skill as a link may be tracked already under another key: found by its link, it keeps
    that key and where it came from, so it doesn't show up twice."""
    link = same_link(j.get("url", ""))
    if not link or con.execute("SELECT 1 FROM jobs WHERE key=?", (_key(j),)).fetchone():
        return j
    for r in con.execute("SELECT key, url FROM jobs WHERE COALESCE(url,'') <> '' ORDER BY id"):
        if same_link(r["url"]) == link:
            return {k: v for k, v in j.items() if k != "source"} | {"key": r["key"]}
    return j


def upsert(j: dict[str, Any], con) -> tuple[int, bool]:
    """Insert or merge one job. Never overwrites the user's status or notes. Returns (id, created)."""
    key = _key(j)
    fit = {k: j[k] for k in FIT_KEYS if j.get(k)}
    row = con.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
    if row is None:
        status = j.get("status") or STATUS_FOR_DECISION.get(j.get("decision", ""), "new")
        cur = con.execute(
            """INSERT INTO jobs(key, source, company, title, location, remote, comp, url, score, decision, reason,
                                status, first_seen, updated_at, description, fit, notes)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, j.get("source", ""), j.get("company", ""), j.get("title", ""), j.get("location", ""),
             j.get("remote", ""), j.get("comp", ""), j.get("url", ""), j.get("score"), j.get("decision", ""),
             j.get("reason", ""), status, j.get("first_seen") or db.now()[:10], db.now(),
             j.get("description", ""), json.dumps(fit), j.get("notes", "")))
        job_id = int(cur.lastrowid)
        db.add_event(con, job_id, "found", f"Found via {j.get('source') or 'unknown'}"
                     + (f", score {j['score']}" if j.get("score") is not None else ""), None, status)
        return job_id, True

    job_id = row["id"]
    merged_fit = json.loads(row["fit"] or "{}") | fit
    updates = {"fit": json.dumps(merged_fit), "updated_at": db.now()}
    for col in ("source", "company", "title", "location", "remote", "comp", "url", "score", "decision", "reason",
                "description"):
        if j.get(col) not in (None, ""):
            updates[col] = j[col]
    con.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in updates)} WHERE id=?", (*updates.values(), job_id))
    return job_id, False


def add_resume(con, job_id: int, drive_url: str, html_file: str, instructions: str = "") -> None:
    if not (drive_url or html_file):
        return
    exists = con.execute("SELECT 1 FROM resumes WHERE job_id=? AND (drive_url=? AND html_path=?)",
                         (job_id, drive_url, html_file)).fetchone()
    if exists:
        return
    if drive_url:   # same Drive doc seen before without a local copy (e.g. from the old tracker): fill it in
        old = con.execute("SELECT id, html_path FROM resumes WHERE job_id=? AND drive_url=?", (job_id, drive_url)).fetchone()
        if old:
            if html_file and not old["html_path"]:
                con.execute("UPDATE resumes SET html_path=? WHERE id=?", (html_file, old["id"]))
            return
    v = _next_version(con, job_id)
    _insert_resume(con, job_id, v, drive_url, html_file, instructions,
                   f"Résumé v{v} built" + (f": {instructions}" if instructions else ""))
    con.execute("UPDATE jobs SET opened_at='' WHERE id=?", (job_id,))      # highlight it until the user looks


def _next_version(con, job_id: int) -> int:
    return con.execute("SELECT COALESCE(MAX(version),0)+1 FROM resumes WHERE job_id=?", (job_id,)).fetchone()[0]


def _insert_resume(con, job_id: int, v: int, drive_url: str, html_file: str, instructions: str, event: str) -> None:
    con.execute("INSERT INTO resumes(job_id, version, created_at, drive_url, html_path, instructions) VALUES (?,?,?,?,?,?)",
                (job_id, v, db.now(), drive_url, html_file, instructions))
    db.add_event(con, job_id, "resume", event)
    st = con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()["status"]
    if st in ("new", "shortlisted"):
        con.execute("UPDATE jobs SET status='resume_ready' WHERE id=?", (job_id,))
        db.add_event(con, job_id, "status", "", st, "resume_ready")


def _unskip(con, job_id: int) -> None:
    """The user asked for a résumé for a job that was skipped, so it goes back on the board."""
    if con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()["status"] == "skipped":
        con.execute("UPDATE jobs SET status='resume_ready' WHERE id=?", (job_id,))
        db.add_event(con, job_id, "status", "", "skipped", "resume_ready")


def attach_resume(job_id: int, link: str = "", filename: str = "", content: bytes = b"") -> int | None:
    """Add a résumé the user already has, as a link, a file or both. Returns the new version, or None if that link
    is already on the job. The file is copied into the data home, so the original can be moved or deleted."""
    link, name = link.strip(), Path(filename.replace("\\", "/")).name
    if not (link or content):
        raise ValueError("Add a link or choose a file.")
    if content and Path(name).suffix.lower() not in RESUME_TYPES:
        raise ValueError("That file type isn't supported. Use PDF, Word, ODT, RTF, text or HTML.")
    with db.connect() as con:
        if not content and con.execute("SELECT 1 FROM resumes WHERE job_id=? AND drive_url=?", (job_id, link)).fetchone():
            return None
        v = _next_version(con, job_id)
        rel = ""
        if content:
            stem = re.sub(r"[^\w .()-]", "_", Path(name).stem).strip(" .")[:80] or "resume"
            rel = f"resumes/added/job-{job_id}/v{v}/{stem}{Path(name).suffix.lower()}"
            dest = paths.DATA / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        _insert_resume(con, job_id, v, link, rel, "", f"Résumé v{v} added: {name if content else link}")
    return v


def import_payload(data: dict[str, Any]) -> dict[str, Any]:
    errors = (data.get("run") or {}).get("errors") or []
    stats: dict[str, Any] = {"new": 0, "updated": 0, "resumes": 0, "job_ids": [],
                             "problems": [str(e) for e in (errors if isinstance(errors, list) else [errors])]}
    with db.connect() as con:
        from_link = (data.get("run") or {}).get("mode") == "url"
        for j in data.get("jobs", []):
            if from_link:
                j = _tracked_as(j, con)
            job_id, created = upsert(j, con)
            stats["new" if created else "updated"] += 1
            stats["job_ids"].append(job_id)
            letter = letters.clean(j.get("cover_letter"))
            if 0 < len(letter) <= letters.MAX_CHARS and not db.application(con, job_id).get("letter_ai"):
                db.merge_application(con, job_id, {"letter_ai": letter})      # never replaces one that exists
            r = j.get("resume") or {}
            if r.get("drive_url") or r.get("html_file"):
                add_resume(con, job_id, r.get("drive_url", ""), r.get("html_file", ""), r.get("instructions", ""))
                if from_link:
                    _unskip(con, job_id)
                stats["resumes"] += 1
    return stats


def import_inbox() -> dict[str, Any]:
    """Import every pending inbox file, then move it to inbox/processed."""
    total: dict[str, Any] = {"files": 0, "new": 0, "updated": 0, "resumes": 0, "errors": 0, "job_ids": [], "problems": []}
    for f in sorted(paths.INBOX.glob("*.json")):
        try:
            stats = import_payload(json.loads(f.read_text(encoding="utf-8")))
            for k, v in stats.items():
                total[k] += v
            total["files"] += 1
            shutil.move(str(f), paths.INBOX / "processed" / f.name)
        except (json.JSONDecodeError, OSError, KeyError, TypeError) as e:
            total["errors"] += 1
            f.rename(f.with_suffix(".bad"))
            print(f"Could not import {f.name}: {e}")
    db.write_seen()
    return total


LEGACY_STATUS = {"new": None, "applied": "applied", "skipped": "skipped", "interviewing": "interviewing",
                 "rejected": "rejected"}


def import_legacy_tracker(path: Path = paths.LEGACY_TRACKER) -> int:
    """One-time import of the original skill's tracker.csv. Safe to run again."""
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8", newline="") as fh, db.connect() as con:
        for r in csv.DictReader(fh):
            j = {k: r.get(k, "") for k in ("key", "source", "company", "title", "location", "remote", "comp", "url",
                                            "decision", "first_seen")}
            j["score"] = int(r["score"]) if (r.get("score") or "").isdigit() else None
            j["decision"] = {"next up": "next_up", "below threshold": "below"}.get(j["decision"], j["decision"])
            j["reason"] = r.get("notes", "")
            st = LEGACY_STATUS.get((r.get("status") or "").strip().lower())
            if st:
                j["status"] = st
            job_id, created = upsert(j, con)
            n += created
            if r.get("resume_url"):
                add_resume(con, job_id, r["resume_url"], "")
    db.write_seen()
    return n


def add_manual(company: str, title: str, url: str = "", location: str = "", comp: str = "",
               description: str = "", remote: str = "", applied_on: str = "") -> int:
    """Track a job the user found. applied_on (YYYY-MM-DD) puts it straight into Applied with that date."""
    if applied_on and date.fromisoformat(applied_on) > date.today():
        raise ValueError("The applied date can't be in the future.")
    base = url or f"{company}|{title}|{location}"
    key = "manual-" + hashlib.sha1(base.lower().encode()).hexdigest()[:12]
    with db.connect() as con:
        job_id, _ = upsert({"key": key, "source": "manual", "company": company, "title": title, "url": url,
                            "location": location, "comp": comp, "description": description, "remote": remote,
                            "decision": "", "status": "applied" if applied_on else "shortlisted"}, con)
        if applied_on:
            con.execute("DELETE FROM events WHERE job_id=? AND kind='applied'", (job_id,))   # same job added again
            con.execute("UPDATE jobs SET status='applied' WHERE id=? AND status IN ('new', 'shortlisted', 'resume_ready')",
                        (job_id,))
            db.add_event(con, job_id, "applied", "Applied", None, "applied", at=applied_on)
    db.write_seen()
    return job_id
