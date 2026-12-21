"""Getting an application ready: the résumé as a properly named file in the job's own folder, and what was sent."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import config, db, importer, ingest, paths, runner

DOWNLOAD = "mcp__claude_ai_Google_Drive__download_file_content"
COPY_TYPES = (".pdf", ".docx", ".doc", ".odt", ".rtf", ".txt")      # added files that can be sent as they are
FETCH_TIMEOUT = 120


class ApplyError(RuntimeError):
    """A problem to show the user as is."""


def _safe(name: str, limit: int = 90) -> str:
    """A name Windows accepts for a file or folder."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)
    return re.sub(r"\s+", " ", name).strip(" .")[:limit].strip(" .")


def file_stem() -> str:
    """'Jo Lee - Resume', from the name in Requirements."""
    header = importer.section(paths.REQUIREMENTS.read_text(encoding="utf-8"), "Résumé header")
    name = importer.get_line(header, "Name") or ""
    name = "" if importer._is_empty_value(name) else _safe(name)
    return f"{name} - Resume" if name else "Resume"


def folder(job: dict[str, Any]) -> Path:
    """The job's folder. The name is chosen once and remembered, so later edits to the job don't move it."""
    name = job["application"].get("folder")
    if not name:
        taken = {(j["application"].get("folder") or "").lower() for j in db.jobs() if j["id"] != job["id"]}
        name = _safe(f"{job.get('company') or ''} - {job.get('title') or ''}") or f"Job {job['id']}"
        if name.lower() in taken:
            name = f"{name} ({job['id']})"
        db.update_application(job["id"], folder=name)
        job["application"]["folder"] = name
    return paths.APPLICATIONS / name


def ready_file(job: dict[str, Any], version: int | None = None) -> Path | None:
    """The prepared file, if it is still there (and was made from the given version)."""
    a = job["application"]
    if not (a.get("folder") and a.get("file")) or (version is not None and a.get("version") != version):
        return None
    p = paths.APPLICATIONS / a["folder"] / a["file"]
    return p if p.is_file() else None


def prepare(job_id: int, version: int) -> Path:
    """Put one résumé version in the job's folder as '<name> - Resume.pdf'. Can take a while for a Google Doc."""
    r = next((x for x in db.resumes(job_id) if x["version"] == version), None)
    if not r:
        raise ApplyError("That résumé version no longer exists.")
    local = (paths.DATA / r["html_path"]).resolve() if r.get("html_path") else None
    link = r.get("drive_url") or ""
    if local and local.suffix.lower() in COPY_TYPES and local.is_relative_to(paths.RESUMES.resolve()) and local.is_file():
        content, ext = local.read_bytes(), local.suffix.lower()
    elif link:
        try:
            doc = importer.doc_id(link)
        except importer.ImportFailed:
            raise ApplyError("Only Google Docs links can be downloaded. Save the file yourself, then use Add my own "
                             "résumé.") from None
        content, ext = fetch_pdf(doc), ".pdf"
    else:
        raise ApplyError("This version isn't in Google Docs, so there's no PDF to get. Rebuild it, or add your own file.")
    return _store(job_id, version, content, ext)


def _store(job_id: int, version: int, content: bytes, ext: str) -> Path:
    job = db.job(job_id)
    if not job:
        raise ApplyError("That job no longer exists.")
    dest = folder(job) / f"{file_stem()}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    a = job["application"]
    try:
        if a.get("sent_file") == dest.name and dest.is_file() and dest.read_bytes() != content:
            kept = _free_name(dest, a.get("sent_on") or date.today().isoformat())      # never replace what was sent
            dest.rename(kept)
            db.update_application(job_id, sent_file=kept.name)
        dest.write_bytes(content)
    except PermissionError:
        raise ApplyError(f"“{dest.name}” is open in another program. Close it and try again.") from None
    db.update_application(job_id, file=dest.name, version=version, prepared_at=db.now())
    return dest


def _free_name(dest: Path, day: str) -> Path:
    n, p = 2, dest.with_name(f"{dest.stem} (sent {day}){dest.suffix}")
    while p.exists():
        n, p = n + 1, dest.with_name(f"{dest.stem} (sent {day}, {n}){dest.suffix}")
    return p


# ───────────────────────────── Google Docs → PDF ─────────────────────────────

def fetch_pdf(file_id: str) -> bytes:
    """Export a Google Doc through the user's Drive connector, so it includes their edits and uses the right account."""
    claude = runner.find_claude()
    if not claude:
        raise ApplyError("Claude Code was not found. See Settings › Setup check.")
    cfg = config.load()
    cfg = cfg | {"allowed_tools": ["ToolSearch", DOWNLOAD], "app": cfg["app"] | {"model": "haiku"}}
    prompt = (f'Load the tool with ToolSearch (query "select:{DOWNLOAD}") if needed. Then call {DOWNLOAD} exactly once '
              f'with fileId "{file_id}" and exportMimeType "application/pdf". Then reply only: done')
    try:
        r = subprocess.run([*runner.build_command(claude, prompt, cfg), "--effort", "low"], cwd=paths.DATA,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=FETCH_TIMEOUT, creationflags=runner.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ApplyError("Google Drive took too long to answer. Try again.") from None
    except OSError as e:
        raise ApplyError(f"Could not start Claude Code: {e}") from e
    pdf = pdf_from_output(r.stdout, file_id)
    if not pdf:
        raise ApplyError("The PDF couldn't be downloaded. Check that the Google Drive connector is on and that the document "
                         "still exists.")
    return pdf


def pdf_from_output(output: str, file_id: str) -> bytes | None:
    """The exported file. Claude Code saves it to a file of its own and reports where."""
    calls: set[str] = set()
    root = (paths.CLAUDE_HOME / "projects").resolve()
    for line in output.splitlines():
        try:
            message = json.loads(line).get("message")
        except (ValueError, AttributeError):
            continue
        blocks = message.get("content") if isinstance(message, dict) else None
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") == DOWNLOAD and (b.get("input") or {}).get("fileId") == file_id:
                calls.add(b.get("id", ""))
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls and not b.get("is_error"):
                content = b.get("content")
                parts = content if isinstance(content, list) else [{"text": str(content or "")}]
                for text in (str(p.get("text", "")) for p in parts if isinstance(p, dict)):
                    m = re.search(r"\(application/pdf[^)]*\) saved to (.+?\.pdf)\s*$", text, re.M)
                    p = Path(m[1]).resolve() if m else None
                    if p and p.is_relative_to(root) and p.is_file():
                        data = p.read_bytes()
                        if data.startswith(b"%PDF-"):
                            return data
    return None


# ───────────────────────────── handing it over ─────────────────────────────

def reveal(p: Path) -> bool:
    """Open the job's folder with the file selected and copy the file's path. Returns whether the copy worked."""
    p = p.resolve()
    if not p.is_relative_to(paths.APPLICATIONS.resolve()) or p.suffix.lower() not in ingest.RESUME_TYPES:
        raise ApplyError("That file isn't in the applications folder.")
    if os.name != "nt":
        subprocess.Popen(["xdg-open", str(p.parent)])
        return False
    copied = copy_text(str(p))
    subprocess.Popen(f'explorer /select,"{p}"')     # Explorer needs exactly this quoting
    return copied


def copy_text(text: str) -> bool:
    """Windows clipboard. The browser's own clipboard API needs a click in the last few seconds, which a download outlasts."""
    shell = shutil.which("powershell")
    if not shell:
        return False
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value $env:JOBSCOUT_COPY"],
                       env=os.environ | {"JOBSCOUT_COPY": text}, capture_output=True, creationflags=runner.CREATE_NO_WINDOW)
    return r.returncode == 0


def mark_applied(job_id: int) -> None:
    """Record the prepared file as the one sent, and move the job to Applied unless it's already further along."""
    job = db.job(job_id)
    if not job:
        return
    if job["status"] in ("applied", *db.OPEN[4:], *db.CLOSED):
        if job["status"] != "skipped":
            with db.connect() as con:
                db.record_sent(con, job_id)
            return
    db.set_status(job_id, "applied")


def prepared_at(job: dict[str, Any]) -> datetime | None:
    v = job["application"].get("prepared_at")
    return datetime.fromisoformat(v) if v else None
