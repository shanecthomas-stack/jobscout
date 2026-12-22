"""Job sources the user adds themselves: a website, a claude.ai connector, or the alert emails of another site.

They're kept in settings.json under "custom_sources". Before each search JobScout writes them to sources.json in the
data home, where the skill reads them, and names the ones to use as custom:<id> in --sources. A connector source
only adds tools that read: a tool's name must start with a verb such as search, get or list, and contain no word such
as send, apply or save. Anything else is refused.
"""
from __future__ import annotations

import json
import re
import subprocess
from typing import Any
from urllib.parse import urlsplit

from . import config, importer, paths, runner

TYPES = {"website": "Website", "connector": "Connector", "email": "Email alerts"}
FILE = paths.DATA / "sources.json"
FIND_TIMEOUT = 120

# A search may only use tools whose name starts with a verb that reads, and that contain no word that changes anything.
READ_VERBS = {"search", "find", "get", "list", "read", "fetch", "lookup", "query", "browse", "view", "show", "describe",
              "retrieve", "lookup"}
WRITE_WORDS = {"send", "reply", "forward", "apply", "submit", "message", "messages", "proposal", "proposals", "offer",
               "delete", "remove", "trash", "update", "edit", "create", "write", "save", "upload", "post", "share",
               "manage", "respond", "confirm", "boost", "feedback", "book", "schedule", "pay", "invite", "label",
               "archive", "move", "set", "accept", "decline", "withdraw", "hire", "follow", "subscribe", "and"}
# Words that suggest the tool reads the user's own data rather than jobs. Allowed, but not ticked by default.
PERSONAL_WORDS = {"resume", "profile", "account", "accounts", "financials", "earnings", "contracts", "wallet", "inbox",
                  "drafts", "me", "my"}


def words(tool: str) -> list[str]:
    """search_jobs → [search, jobs]; getJobDetails → [get, job, details]."""
    v = re.sub(r"([a-z])([A-Z])", r"\1_\2", tool.rsplit("__", 1)[-1])
    return [w for w in re.split(r"[_\-]+", v.lower()) if w]


# The sources JobScout comes with. They can be switched off but not removed; what they search for lives in a line of
# the Sources section of requirements.md, as it always has.
BUILTIN = [
    {"id": "gmail", "name": "Gmail job alerts", "type": "email", "line": "Gmail alert senders",
     "about": "Alert emails from LinkedIn, Indeed, Glassdoor, Dice and Wellfound",
     "field": "Extra alert senders (optional)", "placeholder": "e.g. jobs@theladders.com, alerts@builtin.com"},
    {"id": "upwork", "name": "Upwork", "type": "connector", "line": "Upwork search keywords",
     "about": "Searches Upwork with your connector", "field": "Search terms (optional)",
     "placeholder": 'e.g. "Python API", "data pipeline"'},
    {"id": "indeed", "name": "Indeed search", "type": "connector", "line": "Indeed searches",
     "about": "Searches Indeed with your connector; finds jobs your Indeed alerts miss",
     "field": "Search terms (optional; your target titles if empty)",
     "placeholder": '"Staff Software Engineer", "Senior .NET Engineer"'},
]


def builtin(source_id: str) -> dict[str, Any] | None:
    return next((b for b in BUILTIN if b["id"] == source_id), None)


def requirement(line: str) -> str:
    """The value of a line in the Sources section of requirements.md, or '' if it only holds the template's hint."""
    body = importer.section(paths.REQUIREMENTS.read_text(encoding="utf-8"), "Sources")
    value = importer.get_line(body, line) or ""
    return "" if re.match(r"\((optional|e\.g)", value) else value


def set_requirement(line: str, value: str) -> None:
    """Set (or clear) a line in the Sources section, keeping the line's own wording and everything else."""
    text = paths.REQUIREMENTS.read_bytes().decode("utf-8")        # as is, to keep its line endings
    newline = "\r\n" if "\r\n" in text else "\n"
    text = text.replace("\r\n", "\n")
    value = " ".join(value.split())
    lines = importer.section(text, "Sources").splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"\s*-\s*([^:]+):", ln)
        if m and importer._norm(m[1]).startswith(importer._norm(line)):
            lines[i] = f"{m[0]} {value}".rstrip()
            break
    else:
        lines.append(f"- {line}: {value}".rstrip())
    text = importer.replace_section(text, "Sources", "\n".join(lines).strip("\n"))
    paths.REQUIREMENTS.write_text(text.replace("\n", newline), encoding="utf-8", newline="")


class SourceError(ValueError):
    """A problem to show the user as is."""


def custom(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in cfg.get("custom_sources") or [] if isinstance(s, dict) and s.get("id")]


def get(cfg: dict[str, Any], source_id: str) -> dict[str, Any] | None:
    return next((s for s in custom(cfg) if s["id"] == source_id), None)


def enabled_ids(cfg: dict[str, Any]) -> list[str]:
    return [f"custom:{s['id']}" for s in custom(cfg) if s.get("enabled", True)]


# ───────────────────────────── checking what the user entered ─────────────────────────────

def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]


def clean(entry: dict[str, Any], cfg: dict[str, Any], editing: str = "") -> dict[str, Any]:
    """The source as it will be saved. Raises SourceError with a message for the user."""
    kind = entry.get("type")
    if kind not in TYPES:
        raise SourceError("Choose a type of source.")
    name = " ".join(str(entry.get("name") or "").split())[:40]
    if not re.fullmatch(r"[\w][\w .&'()+-]*", name):
        raise SourceError("Give the source a name, such as Working Nomads.")
    sid = editing or slug(name)
    if not sid or sid in {"gmail", "upwork", "indeed"} or (not editing and get(cfg, sid)):
        raise SourceError("You already have a source with that name.")
    out: dict[str, Any] = {"id": sid, "type": kind, "name": name, "enabled": bool(entry.get("enabled", True)),
                           "notes": " ".join(str(entry.get("notes") or "").split())[:500]}
    if kind == "website":
        out["url"] = check_url(str(entry.get("url") or ""))
    elif kind == "email":
        senders = [s.strip().lower() for s in re.split(r"[\s,;]+", str(entry.get("senders") or "")) if s.strip()]
        if not senders or not all(re.fullmatch(r"([\w.+-]+@)?[\w-]+(\.[\w-]+)+", s) for s in senders):
            raise SourceError("Enter the sender's address, such as jobs@theladders.com, or just its domain.")
        out["senders"] = senders[:10]
    else:
        tools = [t for t in entry.get("tools") or [] if isinstance(t, str)]
        bad = [t for t in tools if not addable(t)]
        if bad:
            raise SourceError(f"These tools can't be used by a search: {', '.join(bad)}.")
        if not tools:
            raise SourceError("Find the connector's tools and tick at least one that searches for jobs.")
        if len({server(t) for t in tools}) != 1:
            raise SourceError("All the tools must come from the same connector.")
        out["connector"] = str(entry.get("connector") or name)[:60]
        out["tools"] = sorted(set(tools))
    return out


def check_url(url: str) -> str:
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        parts = None
    if not parts or parts.scheme != "https" or not parts.netloc or " " in url:
        raise SourceError("Enter the full address of the page, starting with https://")
    host = parts.hostname or ""
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        raise SourceError("JobScout never opens linkedin.com. LinkedIn jobs come from LinkedIn's alert emails.")
    return url


def server(tool: str) -> str:
    """The connector part of a tool name: mcp__claude_ai_Dice__search_jobs → mcp__claude_ai_Dice."""
    return tool.rsplit("__", 1)[0]


def addable(tool: str) -> bool:
    """A connector tool a search may use: from a connector, not built in, and only reads."""
    w = words(tool)
    return (bool(re.fullmatch(r"mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+", tool)) and bool(w) and w[0] in READ_VERBS
            and not WRITE_WORDS & set(w) and tool not in runner.SENDING_TOOLS
            and not tool.startswith(("mcp__claude_ai_Gmail", "mcp__claude_ai_Google")))


def suggested(tool: str) -> bool:
    """Ticked by default: reads, and isn't about the user's own data."""
    return addable(tool) and not PERSONAL_WORDS & set(words(tool))


# ───────────────────────────── what a search gets ─────────────────────────────

def run_tools(cfg: dict[str, Any], prompt: str) -> list[str]:
    """Tools for the connector sources this search was told to use, checked again in case settings were edited."""
    ids = set(re.findall(r"custom:([a-z0-9-]+)", prompt))
    return sorted({t for s in custom(cfg) if s["id"] in ids and s["type"] == "connector"
                   for t in s.get("tools") or [] if addable(t)})


def write_file(cfg: dict[str, Any]) -> None:
    """sources.json for the skill. Searches can read it but not change it."""
    keep = ("id", "type", "name", "notes", "url", "senders", "connector", "tools")
    data = [{k: s[k] for k in keep if k in s} for s in custom(cfg)]
    FILE.write_text(json.dumps({"sources": data}, indent=2), encoding="utf-8")


def try_prompt(source_id: str) -> str:
    """A dry run that uses only this source, to see what it finds."""
    name = source_id if builtin(source_id) else f"custom:{source_id}"
    return f"/job-scout --dry-run --max 2 --since 7d --sources {name}"


# ───────────────────────────── finding a connector's tools ─────────────────────────────

def find_tools(name: str) -> list[dict[str, Any]]:
    """Ask a short Claude session which tools a connector the user turned on has. Nothing is called but ToolSearch."""
    name = " ".join(name.split())
    if not re.fullmatch(r"[\w][\w .&'-]{0,40}", name):
        raise SourceError("Enter the connector's name as claude.ai shows it, such as Dice.")
    claude = runner.find_claude()
    if not claude:
        raise SourceError("Claude Code was not found. See Settings › Setup check.")
    cfg = config.load()
    cfg = cfg | {"allowed_tools": ["ToolSearch"], "app": cfg["app"] | {"model": "haiku"}}
    prompt = (f'Use ToolSearch to find the tools of the "{name}" connector: query "{name}" with max_results 30, and if '
              'that finds none, try once more with a shorter or longer form of the name. Don\'t call any other tool. '
              'Reply with only a JSON array: one object per tool from that connector, with "name" (the full tool name) '
              'and "description" (under 15 words).')
    try:
        r = subprocess.run([*runner.build_command(claude, prompt, cfg), "--effort", "low"], cwd=paths.DATA,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=FIND_TIMEOUT, creationflags=runner.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise SourceError("Claude took too long to answer. Try again.") from None
    except OSError as e:
        raise SourceError(f"Could not start Claude Code: {e}") from e
    tools = tools_from_output(r.stdout, name)
    if not tools:
        raise SourceError(f"No tools were found for “{name}”. Check that the connector is turned on at claude.ai › "
                          "Settings › Connectors, and that the name matches.")
    return tools


def tools_from_output(output: str, name: str) -> list[dict[str, Any]]:
    """Tool names from ToolSearch's own results (not from Claude's reply), with Claude's descriptions where it gave one."""
    found: set[str] = set()
    described: dict[str, str] = {}
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            m = re.search(r"\[.*\]", str(event.get("result") or ""), re.S)
            try:
                for t in json.loads(m[0]) if m else []:
                    if isinstance(t, dict) and isinstance(t.get("name"), str):
                        described[t["name"]] = str(t.get("description") or "")[:120]
            except ValueError:
                pass
        message = event.get("message")
        for b in message.get("content") if isinstance(message, dict) and isinstance(message.get("content"), list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                found |= {c["tool_name"] for c in b["content"] if isinstance(c, dict) and isinstance(c.get("tool_name"), str)}
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    tools = [t for t in found if t.startswith("mcp__") and key in re.sub(r"[^a-z0-9]", "", server(t).lower())]
    return [{"name": t, "description": described.get(t, ""), "addable": addable(t), "suggested": suggested(t)}
            for t in sorted(tools)]
