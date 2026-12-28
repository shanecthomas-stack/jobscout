"""Where JobScout keeps things.

Personal data lives in the user's home folder, never in the app folder, so the app can be
updated or reinstalled without touching it:

    ~/JobScout/                    data home (shared with the job-scout Claude skill). Not under ~/.claude:
                                   Claude Code protects that folder, so background runs could not write there.
        requirements.md            what jobs to look for (user edits)
        profile.md                 master history source + private résumé rules (user edits)
        work-history.md            JobScout's own copy of the master work history (import or user edits)
        cover-letter.txt           the user's own cover letter, if they have one (user edits)
        settings.json              app settings (schedule, run options)
        state.json                 skill state (Drive folder id, last run)
        jobscout.db                the tracker database (SQLite)
        seen.txt                   every job key already tracked (the skill reads it to skip repeats)
        inbox/                     results the skill writes, imported by the app
        requests/                  one-off résumé build requests from the app to the skill
        resumes/                   local HTML copy of every résumé version (for previews)
        Applications/              one folder per job applied to, with the files that were sent
        pdf-cache/                 résumés as downloaded, so a cover letter can be added or removed quickly
        outbox/                    the results email while it is being sent
        imports/                   work-history imports waiting for review, and backups
        chat/                      what the Ask Claude panel needs, and a copy of a Google Docs work history for it
        runs/                      log of every run
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]          # repo / install folder
PKG_DIR = Path(__file__).resolve().parent
TEMPLATES = APP_DIR / "templates"
SKILL_SRC = APP_DIR / "skill" / "job-scout"

CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
DATA = Path(os.environ.get("JOBSCOUT_HOME", Path.home() / "JobScout"))
OLD_DATA = CLAUDE_HOME / "job-scout"                   # where early versions kept data
SKILL_DEST = CLAUDE_HOME / "skills" / "job-scout"

DB = DATA / "jobscout.db"
SETTINGS = DATA / "settings.json"
REQUIREMENTS = DATA / "requirements.md"
PROFILE = DATA / "profile.md"
HISTORY = DATA / "work-history.md"
LETTER = DATA / "cover-letter.txt"
STATE = DATA / "state.json"
SEEN = DATA / "seen.txt"
INBOX = DATA / "inbox"
REQUESTS = DATA / "requests"
RESUMES = DATA / "resumes"
RUNS = DATA / "runs"
IMPORTS = DATA / "imports"
APPLICATIONS = DATA / "Applications"
PDFS = DATA / "pdf-cache"
OUTBOX = DATA / "outbox"
CHAT = DATA / "chat"
WORK = DATA / "work"                                   # run scratch space, emptied after every run
LEGACY_TRACKER = DATA / "tracker.csv"


def ensure() -> None:
    migrate_old_home()
    for d in (DATA, INBOX, INBOX / "processed", REQUESTS, RESUMES, RUNS, IMPORTS, APPLICATIONS, PDFS):
        d.mkdir(parents=True, exist_ok=True)
    for name, dest in (("requirements.md", REQUIREMENTS), ("profile.md", PROFILE)):
        if not dest.exists() and (TEMPLATES / name).exists():
            dest.write_text((TEMPLATES / name).read_text(encoding="utf-8"), encoding="utf-8")


def migrate_old_home() -> None:
    """Copy data from the old ~/.claude/job-scout location once. The old folder is left in place."""
    import shutil
    if "JOBSCOUT_HOME" in os.environ or DATA.exists() or not OLD_DATA.exists():
        return
    shutil.copytree(OLD_DATA, DATA, ignore=shutil.ignore_patterns("*.tmp.md", "*-wal", "*-shm"))
    (DATA / "MOVED-FROM.txt").write_text(f"Copied from {OLD_DATA}. You can delete that folder.\n", encoding="utf-8")
