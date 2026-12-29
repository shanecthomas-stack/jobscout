"""App settings (settings.json in the data home)."""
from __future__ import annotations

import json
from typing import Any

from . import paths

# Tools a background Claude run may use without asking. Kept narrow on purpose: job postings are
# untrusted text, so a run gets read/search connectors, Drive file creation and writes to the few data
# folders below, but no shell, no email sending and no messaging. Settings, requirements and the profile
# are deliberately not writable: a run must not be able to change its own permissions.
# Edit(...) rules cover every file-writing tool, Write included.
DEFAULT_TOOLS = [
    "Read", "Glob", "Grep",
    "Edit(./inbox/**)", "Edit(./resumes/**)", "Edit(./work/**)", "Edit(./seen.txt)", "Edit(./state.json)",
    "WebFetch", "WebSearch", "PushNotification", "Agent", "ToolSearch",
    "mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread",
    "mcp__claude_ai_Google_Drive__read_file_content", "mcp__claude_ai_Google_Drive__create_file",
    "mcp__claude_ai_Google_Drive__search_files",
    "mcp__claude_ai_Upwork__upwork__find_jobs", "mcp__claude_ai_Upwork__upwork__list_accounts",
    "mcp__claude_ai_Upwork__upwork__get_tool_help",
    "mcp__claude_ai_Indeed__search_jobs", "mcp__claude_ai_Indeed__get_job_details",
]

TOOLS_VERSION = 3
# Defaults added in each version, given to settings saved before it (the user's own list is otherwise kept as is).
ADDED_TOOLS = {3: ["mcp__claude_ai_Indeed__search_jobs", "mcp__claude_ai_Indeed__get_job_details"]}
# Defaults in version 1 that allowed far more than intended (any Python code, writing any file).
RETIRED_TOOLS = {"Write", "Edit", "Bash(python:*)", "Bash(py:*)", "Bash(uv run:*)",
                 "mcp__claude_ai_Google_Drive__update_file"}

DEFAULTS: dict[str, Any] = {
    "run": {"max": 5, "max_per_day": 10, "min_score": 70, "since": "2d", "sources": ["gmail", "upwork"]},
    # start/repeat (hours, 0 = once)/until apply to the ticked days, or per_day uses "day": {"MON": {...}, ...}
    "schedule": {"enabled": False, "days": ["MON", "TUE", "WED", "THU", "FRI"], "start": "07:30", "repeat": 0,
                 "until": "19:00", "per_day": False, "day": {}},
    "app": {"native_window": True, "claude_path": "", "model": ""},
    "board": {},                                          # how each Pipeline list is sorted, see board.py
    "custom_sources": [],                                 # websites, connectors and alert senders the user added
    # when: off | scheduled | all; to: empty = résumé header; only_new: skip runs with nothing new (failures still go)
    "email": {"when": "off", "to": "", "only_new": False},
    "letters": {"default": "none", "auto": False},      # default: none | mine | ai; auto: one with every résumé
    "allowed_tools": DEFAULT_TOOLS,
    "tools_version": TOOLS_VERSION,
    "setup_done": False,
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _upgrade_tools(saved: dict[str, Any]) -> dict[str, Any]:
    """Settings saved by an older version keep the user's own additions, lose the retired defaults and get new ones."""
    if "allowed_tools" not in saved:
        return saved
    version = saved.get("tools_version", 1)
    if version < 2:
        extra = [t for t in saved["allowed_tools"] if t not in RETIRED_TOOLS and t not in DEFAULT_TOOLS]
        return saved | {"allowed_tools": DEFAULT_TOOLS + extra, "tools_version": TOOLS_VERSION}
    tools = list(saved["allowed_tools"])
    for v in range(version + 1, TOOLS_VERSION + 1):
        tools += [t for t in ADDED_TOOLS.get(v, []) if t not in tools]
    return saved | {"allowed_tools": tools, "tools_version": TOOLS_VERSION}


def _upgrade_schedule(saved: dict[str, Any]) -> dict[str, Any]:
    """Before repeating runs, a schedule had one "time"; it becomes the start."""
    s = saved.get("schedule")
    if isinstance(s, dict) and "time" in s:
        s = {k: v for k, v in s.items() if k != "time"} | {"start": s.get("start", s["time"])}
        saved = saved | {"schedule": s}
    return saved


def load() -> dict[str, Any]:
    if paths.SETTINGS.exists():
        try:
            return _merge(DEFAULTS, _upgrade_schedule(_upgrade_tools(json.loads(paths.SETTINGS.read_text(encoding="utf-8")))))
        except (json.JSONDecodeError, OSError):
            pass
    return json.loads(json.dumps(DEFAULTS))


def save(cfg: dict[str, Any]) -> None:
    paths.SETTINGS.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
