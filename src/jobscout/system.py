"""Windows integration: scheduled runs (Task Scheduler), skill install, and the setup check."""
from __future__ import annotations

import filecmp
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths, runner, schedule

TASK_NAME = "JobScout daily run"           # the single task of versions before repeating runs
_info_cache: dict[str, Any] = {"at": 0.0, "tasks": None}
CREATE_NO_WINDOW = runner.CREATE_NO_WINDOW


def _sh(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def schedule_apply(s: dict[str, Any]) -> tuple[bool, str]:
    """Replace JobScout's tasks with one per group of days that share a plan."""
    if os.name != "nt":
        return False, "Scheduling is supported on Windows only for now."
    command = f'"{_pythonw()}" -m jobscout run --scheduled'
    made = [schedule.task_args(g, command) for g in schedule.groups(s)]       # checks the plan before changing anything
    ok, msg = schedule_clear()
    if not ok:
        return False, msg
    for args in made:
        r = _sh(args)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()
    return True, ""


def schedule_clear() -> tuple[bool, str]:
    """Delete every JobScout task, including the single one of older versions."""
    _info_cache["tasks"] = None
    if os.name != "nt":
        return True, ""
    for t in {t["name"] for t in tasks(fresh=True)} | {TASK_NAME}:
        r = _sh(["schtasks", "/Delete", "/F", "/TN", t])
        if r.returncode != 0 and "cannot find" not in (r.stderr or "").lower():
            return False, (r.stderr or r.stdout).strip()
    _info_cache["tasks"] = None
    return True, ""


def tasks(fresh: bool = False) -> list[dict[str, Any]]:
    """JobScout's Windows tasks with their next and last run. Takes a second or two, so the result is kept 30 s."""
    if os.name != "nt":
        return []
    if not fresh and _info_cache["tasks"] is not None and time.time() - _info_cache["at"] < 30:
        return _info_cache["tasks"]
    script = ("Get-ScheduledTask -TaskName 'JobScout*' -ErrorAction SilentlyContinue | ForEach-Object { "
              "$i = $_ | Get-ScheduledTaskInfo; [pscustomobject]@{ name = $_.TaskName; state = [string]$_.State; "
              "next = if ($i.NextRunTime) { $i.NextRunTime.ToString('s') } else { '' }; "
              "last = if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime.ToString('s') } else { '' }; "
              "result = $i.LastTaskResult } } | ConvertTo-Json -Compress")
    r = _sh(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    try:
        data = json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except ValueError:
        data = []
    found = [data] if isinstance(data, dict) else [t for t in data if isinstance(t, dict)]
    _info_cache.update(at=time.time(), tasks=found)
    return found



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
