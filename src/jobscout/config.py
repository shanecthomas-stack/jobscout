"""App settings (settings.json in the data home)."""
from __future__ import annotations

import json
from typing import Any

from . import paths

# Tools a background Claude run may use without asking. Kept narrow on purpose: job postings are
# untrusted text, so a run gets read/search connectors, Drive file creation and local file writes,
# but no email sending, no messaging and no general shell.
DEFAULT_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep",
    "Bash(python:*)", "Bash(py:*)", "Bash(uv run:*)",
    "WebFetch", "WebSearch", "PushNotification", "Agent", "ToolSearch",
    "mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread",
    "mcp__claude_ai_Google_Drive__read_file_content", "mcp__claude_ai_Google_Drive__create_file",
    "mcp__claude_ai_Google_Drive__update_file", "mcp__claude_ai_Google_Drive__search_files",
    "mcp__claude_ai_Upwork__upwork__find_jobs", "mcp__claude_ai_Upwork__upwork__list_accounts",
    "mcp__claude_ai_Upwork__upwork__get_tool_help",
]

DEFAULTS: dict[str, Any] = {
    "run": {"max": 5, "min_score": 70, "since": "2d", "sources": ["gmail", "upwork"]},
    "schedule": {"enabled": False, "time": "07:30", "days": ["MON", "TUE", "WED", "THU", "FRI"]},
    "app": {"native_window": True, "claude_path": "", "model": ""},
    "allowed_tools": DEFAULT_TOOLS,
    "setup_done": False,
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load() -> dict[str, Any]:
    if paths.SETTINGS.exists():
        try:
            return _merge(DEFAULTS, json.loads(paths.SETTINGS.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass
    return json.loads(json.dumps(DEFAULTS))


def save(cfg: dict[str, Any]) -> None:
    paths.SETTINGS.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
