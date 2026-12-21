"""Windows integration: scheduled runs (Task Scheduler), skill install, and the setup check."""
from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import paths, runner

TASK_NAME = "JobScout daily run"
CREATE_NO_WINDOW = runner.CREATE_NO_WINDOW


def _sh(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def schedule_set(time_hhmm: str, days: list[str]) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Scheduling is supported on Windows only for now."
    if not days:
        return False, "Pick at least one day."
    tr = f'"{_pythonw()}" -m jobscout run --scheduled'
    args = ["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/TR", tr, "/ST", time_hhmm]
    args += ["/SC", "DAILY"] if len(days) == 7 else ["/SC", "WEEKLY", "/D", ",".join(days)]
    r = _sh(args)
    return r.returncode == 0, (r.stdout or r.stderr).strip()


def schedule_clear() -> tuple[bool, str]:
    if os.name != "nt":
        return True, ""
    r = _sh(["schtasks", "/Delete", "/F", "/TN", TASK_NAME])
    return r.returncode == 0 or "cannot find" in (r.stderr or "").lower(), (r.stdout or r.stderr).strip()


def schedule_info() -> dict[str, str]:
    if os.name != "nt":
        return {}
    r = _sh(["schtasks", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"])
    if r.returncode != 0:
        return {}
    info = {}
    for line in r.stdout.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip()] = v.strip()
    return info


def skill_status() -> str:
    """'missing', 'outdated' or 'ok' for the installed copy of the skill."""
    src = paths.SKILL_SRC / "SKILL.md"
    dest = paths.SKILL_DEST / "SKILL.md"
    if not dest.exists():
        return "missing"
    return "ok" if src.exists() and filecmp.cmp(src, dest, shallow=False) else "outdated"


def install_skill() -> None:
    """Copy the bundled skill into ~/.claude/skills/job-scout (backing up an edited copy first)."""
    if paths.SKILL_DEST.exists() and skill_status() == "outdated":
        backup = paths.DATA / "skill-backup"   # outside skills/, so Claude does not load it as a second skill
        shutil.rmtree(backup, ignore_errors=True)
        shutil.copytree(paths.SKILL_DEST, backup)
    paths.SKILL_DEST.mkdir(parents=True, exist_ok=True)
    for f in paths.SKILL_SRC.iterdir():
        if f.is_file():
            shutil.copy2(f, paths.SKILL_DEST / f.name)


def todo_count(text: str) -> int:
    """Unfilled fields: list lines that still say TODO (the file's own instructions don't count)."""
    return sum(1 for line in text.splitlines() if line.lstrip().startswith("-") and "TODO" in line)


def checks() -> list[dict[str, Any]]:
    """The setup check shown in Settings and on first launch."""
    out = []
    claude = runner.find_claude()
    version = ""
    if claude:
        r = _sh([claude, "--version"])
        version = (r.stdout or "").strip()
    out.append({"name": "Claude Code installed", "ok": bool(claude),
                "detail": version or "Not found. Rerun the installer, or install from claude.com/claude-code."})
    st = skill_status()
    out.append({"name": "job-scout skill installed", "ok": st == "ok",
                "detail": {"ok": "Up to date", "missing": "Not installed", "outdated": "A different version is installed"}[st],
                "fix": "skill" if st != "ok" else None})
    req = paths.REQUIREMENTS.read_text(encoding="utf-8") if paths.REQUIREMENTS.exists() else ""
    todo = todo_count(req)
    out.append({"name": "Requirements filled in", "ok": bool(req) and todo == 0,
                "detail": "Ready" if req and not todo else f"{todo} TODO field(s) left in Settings › Requirements",
                "fix": "import" if todo else None})
    prof = paths.PROFILE.read_text(encoding="utf-8") if paths.PROFILE.exists() else ""
    ptodo = todo_count(prof)
    out.append({"name": "Profile filled in", "ok": bool(prof) and ptodo == 0,
                "detail": "Ready" if prof and not ptodo else f"{ptodo} TODO field(s) left in Settings › Profile",
                "fix": "import" if ptodo and not todo else None})
    return out
