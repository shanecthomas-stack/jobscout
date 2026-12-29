"""Run the job-scout skill through Claude Code in the background and stream its progress."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import config, db, importer, ingest, letters, paths

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def find_claude() -> str | None:
    cfg = config.load()
    if cfg["app"].get("claude_path") and Path(cfg["app"]["claude_path"]).exists():
        return cfg["app"]["claude_path"]
    found = shutil.which("claude")
    if found:
        return found
    for p in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude",
              Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"):
        if p.exists():
            return str(p)
    return None


LOOKBACK_MARGIN = timedelta(hours=2)      # scheduled runs look back to the last search, plus this


def scan_prompt(cfg: dict[str, Any], dry_run: bool = False, scheduled: bool = False) -> str:
    from . import sources
    r = cfg["run"]
    most = r["max"] if dry_run else max(0, min(r["max"], r.get("max_per_day", 10) - db.resumes_today()))
    args = [f"--max {most}", f"--min-score {r['min_score']}", f"--since {r['since']}",
            f"--sources {','.join(r['sources'] + sources.enabled_ids(cfg))}"]
    last = db.last_search_start() if scheduled and not dry_run else ""
    if last:
        after = max(datetime.fromisoformat(last) - LOOKBACK_MARGIN, datetime.now() - timedelta(days=14))
        args.append(f"--after {int(after.timestamp())}")
    if cfg["letters"]["auto"]:
        args.append("--letters")
    if dry_run:
        args.append("--dry-run")
    return "/job-scout " + " ".join(args)


def build_request(job: dict[str, Any], instructions: str, base: dict[str, Any] | None = None) -> Path:
    """Write a résumé build request for one job; the skill picks it up with --build <file>.
    base: a pinned résumé to start from, instead of this job's last version."""
    # Only HTML versions can be a starting point; a PDF or Word file the user added can't.
    versions = db.resumes(job["id"])
    prev = [r["html_path"] for r in versions if (r.get("html_path") or "").lower().endswith((".html", ".htm"))]
    docs = [r["drive_url"] for r in versions if (r.get("drive_url") or "").startswith("https://docs.google.com/document/")]
    req = {
        "job": {k: job.get(k) for k in ("key", "source", "company", "title", "location", "remote", "comp", "url",
                                         "score", "description", "notes")},
        "fit": job.get("fit", {}),
        "instructions": instructions.strip(),
        "previous_resume_html": prev[0] if prev and not base else "",
        "previous_resume_doc": docs[0] if docs and not base else "",
        "base_resume": base,
        "cover_letter": config.load()["letters"]["auto"] and not job["application"].get("letter_ai"),
        "requested_at": db.now(),
    }
    p = paths.REQUESTS / f"build-{datetime.now():%Y%m%d-%H%M%S}-{job['id']}.json"
    p.write_text(json.dumps(req, indent=2), encoding="utf-8")
    return p


@dataclass
class Run:
    kind: str
    prompt: str
    run_id: int = 0
    lines: list[tuple[str, str]] = field(default_factory=list)   # (kind, text)
    status: str = "starting"
    started: float = field(default_factory=time.time)
    result: str = ""
    cost: float | None = None
    proc: subprocess.Popen | None = None
    thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self.status in ("starting", "running")

    def wait(self) -> None:
        """Until everything is done, results imported and the run lock freed (status changes a little earlier)."""
        if self.thread:
            self.thread.join()


_current: Run | None = None
_lock = threading.Lock()


def current() -> Run | None:
    return _current


def _describe_tool(name: str, inp: dict[str, Any]) -> str:
    short = name.replace("mcp__claude_ai_", "").replace("__", " › ")
    hint = inp.get("query") or inp.get("description") or inp.get("file_path") or inp.get("action") or inp.get("title") or ""
    return f"{short}  {str(hint)[:90]}".strip()


def _consume(run: Run, line: str, log) -> None:
    log.write(line)
    try:
        ev = json.loads(line)
    except json.JSONDecodeError:
        if line.strip():
            run.lines.append(("text", line.strip()))
        return
    t = ev.get("type")
    if t == "assistant":
        for block in ev.get("message", {}).get("content", []):
            if block.get("type") == "text" and block.get("text", "").strip():
                run.lines.append(("text", block["text"].strip()))
            elif block.get("type") == "tool_use":
                run.lines.append(("tool", _describe_tool(block.get("name", ""), block.get("input") or {})))
    elif t == "result":
        run.result = ev.get("result", "") or ""
        run.cost = ev.get("total_cost_usd")
        if ev.get("is_error"):
            run.lines.append(("error", run.result or "Claude reported an error."))
    elif t == "system" and ev.get("subtype") == "init":
        run.lines.append(("info", f"Claude Code started (model {ev.get('model', '?')})"))


# Denied even if the user's own Claude Code settings allow them, unless listed in Settings › Advanced.
SENDING_TOOLS = [
    *(f"mcp__claude_ai_Gmail__{t}" for t in ("send_message", "reply", "forward")),
    *(f"mcp__claude_ai_Upwork__upwork__{t}" for t in ("send_message", "manage_proposals", "confirm_preview",
                                                      "respond_to_offer")),
]


def build_command(claude: str, prompt: str, cfg: dict[str, Any], gated: str = "") -> list[str]:
    """The Claude Code command line for a background run. gated: a sending tool that a hook decides on instead."""
    from . import sources
    allowed = cfg["allowed_tools"] + [t for t in sources.run_tools(cfg, prompt) if t not in cfg["allowed_tools"]]
    # Built-in tools that aren't listed (Bash, PowerShell, ...) are removed from the run altogether.
    builtin = {t.split("(")[0] for t in allowed if not t.startswith("mcp__")}
    if "Edit" in builtin:
        builtin.add("Write")            # Edit(...) rules also govern Write
    denied = [t for t in SENDING_TOOLS if t not in allowed and t != gated]
    # An explicit permission mode: the user's own default (e.g. plan mode) must not leak into background runs.
    cmd = [claude, "-p", prompt, "--output-format", "stream-json", "--verbose", "--permission-mode", "default",
           "--tools", ",".join(sorted(builtin)), "--allowedTools", ",".join(allowed), "--add-dir", str(paths.DATA)]
    if denied:
        cmd += ["--disallowedTools", ",".join(denied)]
    if cfg["app"].get("model"):
        cmd += ["--model", cfg["app"]["model"]]
    return cmd


LOCK_STALE = timedelta(hours=3)


def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259           # STILL_ACTIVE


def _stale(lock: Path) -> bool:
    try:
        held = json.loads(lock.read_text(encoding="utf-8"))
        return not _alive(int(held["pid"])) or datetime.now() - datetime.fromisoformat(held["at"]) > LOCK_STALE
    except (OSError, ValueError, KeyError, TypeError):
        return True


def lock_held() -> bool:
    """Whether a run is going, in this process or another one (a scheduled search)."""
    lock = paths.DATA / "run.lock"
    return lock.exists() and not _stale(lock)


def _take_run_lock() -> bool:
    """One run at a time, also between the app and a scheduled run (a separate process)."""
    lock = paths.DATA / "run.lock"
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if not _stale(lock):
                return False
            lock.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "at": datetime.now().isoformat()}, f)
        return True
    return False


def _free_run_lock() -> None:
    (paths.DATA / "run.lock").unlink(missing_ok=True)


def _execute(run: Run) -> None:
    if not _take_run_lock():
        run.status = "skipped"
        run.lines.append(("error", "Another JobScout run was still going, so this one didn't start."))
        run.run_id = db.start_run(run.kind, run.prompt, "")
        db.finish_run(run.run_id, "skipped", None, "Skipped: another JobScout run was still going.")
        return
    try:
        _execute_locked(run)
    finally:
        _free_run_lock()


def _execute_locked(run: Run) -> None:
    global _current
    cfg = config.load()
    claude = find_claude()
    log_path = paths.RUNS / f"{datetime.now():%Y%m%d-%H%M%S}-{run.kind}.log"
    run.run_id = db.start_run(run.kind, run.prompt, str(log_path))
    if not claude:
        run.status = "failed"
        run.lines.append(("error", "Claude Code was not found. Open Settings › Setup check, or rerun the installer."))
        db.finish_run(run.run_id, "failed", None, "Claude Code not found")
        return
    ingest.import_inbox()                       # make sure seen.txt is current before the skill reads it
    from . import sources
    sources.write_file(cfg)                     # the sources the user added, for the skill to read
    drafts = {"import": importer, "letter": letters}.get(run.kind)      # runs that only write one draft
    if drafts:
        cfg = cfg | {"allowed_tools": drafts.allowed_tools()}
        shutil.rmtree(paths.WORK, ignore_errors=True)       # never pick up a draft left by an earlier run
    cmd = build_command(claude, run.prompt, cfg)
    run.status = "running"
    run.lines.append(("info", f"Running: {run.prompt}"))
    code: int | None = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            run.proc = subprocess.Popen(cmd, cwd=paths.DATA, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                        creationflags=CREATE_NO_WINDOW)
            assert run.proc.stdout
            for line in run.proc.stdout:
                _consume(run, line, log)
            code = run.proc.wait()
    except OSError as e:
        run.lines.append(("error", f"Could not start Claude Code: {e}"))
    if drafts and code == 0 and run.status != "cancelled":
        try:
            importer.collect(log_path) if run.kind == "import" else letters.collect(run.prompt, run.result)
        except (importer.ImportFailed, letters.LetterError) as e:
            code = 1
            run.lines.append(("error", str(e)))
    shutil.rmtree(paths.WORK, ignore_errors=True)   # scratch files (may hold a copy of the master history)
    stats = ingest.import_inbox()
    if stats["files"]:
        run.lines.append(("info", f"Imported {stats['new']} new jobs, {stats['updated']} updated, "
                                  f"{stats['resumes']} résumés."))
    if run.status == "cancelled":
        pass
    elif code == 0:
        run.status = "done"
        if run.kind == "build" and stats["resumes"]:
            from . import pinned
            pinned.built(run.prompt, stats["job_ids"])
    else:
        run.status = "failed"
    summary = (run.result or "")[:4000]
    db.finish_run(run.run_id, run.status, code, summary, resumes=int(stats.get("resumes") or 0))
    if run.status != "cancelled":
        _email(run, summary, stats)


def _email(run: Run, summary: str, stats: dict[str, Any]) -> None:
    """Email the results of a search, if the user turned that on. Never lets an email problem fail the run."""
    from . import mailer
    errors = [text for k, text in run.lines if k == "error"]
    result = {"status": run.status, "started_at": datetime.fromtimestamp(run.started).isoformat(timespec="seconds"),
              "finished_at": db.now(), "summary": summary or "\n\n".join(errors)}
    try:
        note = mailer.after_run(run.kind, run.prompt, result, stats)
    except Exception as e:  # noqa: BLE001 - the search is already saved; report whatever went wrong
        note = f"The results email wasn't sent. {type(e).__name__}: {e}"
    if note:
        run.lines.append(("info", note))
        db.note_run(run.run_id, f"_{note}_")


def start(kind: str, prompt: str) -> Run | None:
    """Start a background run. Returns None if one is already running."""
    global _current
    with _lock:
        if _current and _current.active:
            return None
        _current = run = Run(kind=kind, prompt=prompt)
        run.thread = threading.Thread(target=_execute, args=(run,), daemon=True)
        run.thread.start()
    return run


def cancel() -> None:
    run = _current
    if run and run.active and run.proc:
        run.status = "cancelled"
        run.lines.append(("error", "Cancelled."))
        run.proc.terminate()


def run_blocking(kind: str, prompt: str) -> int:
    """Used by scheduled runs (no window): run to completion and print progress."""
    run = Run(kind=kind, prompt=prompt)
    t = threading.Thread(target=_execute, args=(run,))
    t.start()
    shown = 0
    while t.is_alive() or shown < len(run.lines):
        while shown < len(run.lines):
            k, text = run.lines[shown]
            print(f"[{k}] {text}", flush=True)
            shown += 1
        time.sleep(0.5)
    return 0 if run.status == "done" else 1
