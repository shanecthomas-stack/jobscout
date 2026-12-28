"""Getting an application ready: the résumé and cover letter as properly named files in the job's own folder, and what
was sent.

Kept as JSON in jobs.application:
    folder, file, version, prepared_at      the job's folder, and the résumé file prepared in it
    letter_mode, letter                     the user's choice (none, mine, ai) and the text to send
    letter_mine, letter_ai                  this job's own version of each kind of letter
    letter_note                             what Claude said to check in its letter
    letter_file, letter_hash                the letter as a PDF, and which text it was made from
    combined, resume_hash                   whether the letter is added to the résumé PDF, and which text is in it
    sent_*                                  what was used when the job was marked as applied
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import config, db, importer, ingest, letters, paths, runner

DOWNLOAD = "mcp__claude_ai_Google_Drive__download_file_content"
COPY_TYPES = (".pdf", ".docx", ".doc", ".odt", ".rtf", ".txt")      # added files that can be sent as they are
FETCH_TIMEOUT = 120


class ApplyError(RuntimeError):
    """A problem to show the user as is."""


def _safe(name: str, limit: int = 90) -> str:
    """A name Windows accepts for a file or folder."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)
    return re.sub(r"\s+", " ", name).strip(" .")[:limit].strip(" .")


def file_stem(what: str = "Resume") -> str:
    """'Jo Lee - Resume', from the name in Requirements."""
    header = importer.section(paths.REQUIREMENTS.read_text(encoding="utf-8"), "Résumé header")
    name = importer.get_line(header, "Name") or ""
    name = "" if importer._is_empty_value(name) else _safe(name)
    return f"{name} - {what}" if name else what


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
        docs_preview(job_id, version, create=True).write_bytes(content)
    else:
        raise ApplyError("This version isn't in Google Docs, so there's no PDF to get. Rebuild it, or add your own file.")
    return _store(job_id, version, content, ext)


def update_preview(job_id: int, version: int) -> None:
    """Download a version's Google Doc for its preview, and for the Apply file if one was made from it."""
    job = _job(job_id)
    r = next((x for x in db.resumes(job_id) if x["version"] == version), None)
    if not r:
        raise ApplyError("That résumé version no longer exists.")
    try:
        doc = importer.doc_id(r.get("drive_url") or "")
    except importer.ImportFailed:
        raise ApplyError("Only Google Docs links can be downloaded.") from None
    if ready_file(job, version):
        prepare(job_id, version)
    else:
        docs_preview(job_id, version, create=True).write_bytes(fetch_pdf(doc))


def docs_preview(job_id: int, version: int, create: bool = False) -> Path:
    """The last PDF downloaded from a version's Google Doc. Shown as its preview, since it has the user's own edits."""
    folder = paths.RESUMES / "_from-google-docs"
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder / f"job-{job_id}-v{version}.pdf"


def _store(job_id: int, version: int, content: bytes, ext: str) -> Path:
    job = _job(job_id)
    for old in paths.PDFS.glob(f"job-{job_id}-v{version}.*"):
        old.unlink()
    (paths.PDFS / f"job-{job_id}-v{version}{ext}").write_bytes(content)
    if ext != ".pdf":
        job["application"]["combined"] = False
    data, used = _compose(job["application"], content)
    dest = _write(job, f"{file_stem()}{ext}", data, "sent_file")
    db.update_application(job_id, file=dest.name, version=version, prepared_at=db.now(), resume_hash=used,
                          combined=bool(job["application"].get("combined")))
    return dest


def _job(job_id: int) -> dict[str, Any]:
    job = db.job(job_id)
    if not job:
        raise ApplyError("That job no longer exists.")
    return job


def _write(job: dict[str, Any], name: str, content: bytes, sent_key: str) -> Path:
    """Write a file in the job's folder. If one by that name was already sent, that copy is kept under a dated name."""
    dest = folder(job) / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    a = job["application"]
    try:
        if a.get(sent_key) == dest.name and dest.is_file() and dest.read_bytes() != content:
            kept = _free_name(dest, a.get("sent_on") or date.today().isoformat())
            dest.rename(kept)
            db.update_application(job["id"], **{sent_key: kept.name})
        dest.write_bytes(content)
    except PermissionError:
        raise ApplyError(f"“{dest.name}” is open in another program. Close it and try again.") from None
    return dest


# ───────────────────────────── cover letter ─────────────────────────────

def letter_text(a: dict[str, Any]) -> str:
    return (a.get("letter") or "") if a.get("letter_mode") in ("mine", "ai") else ""


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest() if text else ""


def _compose(a: dict[str, Any], resume: bytes) -> tuple[bytes, str]:
    """The résumé, with the letter added if the user asked for that, and a hash of the letter used."""
    text = letter_text(a) if a.get("combined") else ""
    if not text:
        return resume, ""
    try:
        return letters.append(resume, letters.to_pdf(text)), _hash(text)
    except letters.LetterError as e:
        raise ApplyError(str(e)) from e


def _base(job: dict[str, Any]) -> bytes:
    """The prepared résumé without any letter in it."""
    a = job["application"]
    cached = paths.PDFS / f"job-{job['id']}-v{a.get('version')}{Path(a.get('file') or '').suffix}"
    if cached.is_file():
        return cached.read_bytes()
    now = ready_file(job)
    if now and not a.get("resume_hash"):
        cached.write_bytes(now.read_bytes())
        return cached.read_bytes()
    raise ApplyError("Click Get it again first, so JobScout has a fresh copy of the résumé.")


def save_letter(job_id: int, mode: str, text: str) -> None:
    """Keep the user's choice and wording, and bring any files already made up to date."""
    text = letters.clean(text) if mode in ("mine", "ai") else ""
    values: dict[str, Any] = {"letter_mode": mode, "letter": text}
    if mode == "ai":
        values["letter_ai"] = text
    elif mode == "mine":
        values["letter_mine"] = "" if text == letters.fill(letters.own(), _job(job_id)) else text
    db.update_application(job_id, **values)
    sync(job_id)


def sync(job_id: int) -> None:
    """Rewrite prepared files whose letter has changed since. Quick: nothing is downloaded."""
    job = _job(job_id)
    a, text = job["application"], letter_text(job["application"])
    if ready_file(job) and (a.get("resume_hash") or "") != (_hash(text) if a.get("combined") else ""):
        data, used = _compose(a, _base(job))
        _write(job, a["file"], data, "sent_file")
        db.update_application(job_id, resume_hash=used)
    if a.get("letter_file") and a.get("letter_hash") != _hash(text):
        if text:
            make_letter(job_id)
        else:
            if a["letter_file"] != a.get("sent_letter_file"):
                (folder(job) / a["letter_file"]).unlink(missing_ok=True)
            db.update_application(job_id, letter_file="", letter_hash="")


def make_letter(job_id: int) -> Path:
    """The cover letter as its own PDF in the job's folder."""
    job = _job(job_id)
    a, text = job["application"], letter_text(job["application"])
    if not text:
        raise ApplyError("There's no cover letter to save yet.")
    dest = folder(job) / f"{file_stem('Cover Letter')}.pdf"
    if not (a.get("letter_file") == dest.name and a.get("letter_hash") == _hash(text) and dest.is_file()):
        dest = _write(job, dest.name, letters.to_pdf(text), "sent_letter_file")
        db.update_application(job_id, letter_file=dest.name, letter_hash=_hash(text))
    return dest


def set_combined(job_id: int, on: bool) -> None:
    before = bool(_job(job_id)["application"].get("combined"))
    db.update_application(job_id, combined=on)
    try:
        sync(job_id)
    except ApplyError:
        db.update_application(job_id, combined=before)
        raise


def _free_name(dest: Path, day: str) -> Path:
    n, p = 2, dest.with_name(f"{dest.stem} (sent {day}){dest.suffix}")
    while p.exists():
        n, p = n + 1, dest.with_name(f"{dest.stem} (sent {day}, {n}){dest.suffix}")
    return p


# ───────────────────────────── Google Docs → PDF ─────────────────────────────

def drive_session(prompt: str, tools: list[str], timeout: int = FETCH_TIMEOUT) -> str:
    """A short Claude session that can only use the given tools. Returns its raw output."""
    claude = runner.find_claude()
    if not claude:
        raise ApplyError("Claude Code was not found. See Settings › Setup check.")
    cfg = config.load()
    cfg = cfg | {"allowed_tools": ["ToolSearch", *tools], "app": cfg["app"] | {"model": "haiku"}}
    prompt = f'Load the tools with ToolSearch (query "select:{",".join(t for t in tools if t.startswith("mcp__"))}") if needed. {prompt}'
    try:
        return subprocess.run([*runner.build_command(claude, prompt, cfg), "--effort", "low"], cwd=paths.DATA,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, creationflags=runner.CREATE_NO_WINDOW).stdout
    except subprocess.TimeoutExpired:
        raise ApplyError("Google Drive took too long to answer. Try again.") from None
    except OSError as e:
        raise ApplyError(f"Could not start Claude Code: {e}") from e


def fetch_pdf(file_id: str) -> bytes:
    """Export a Google Doc through the user's Drive connector, so it includes their edits and uses the right account."""
    out = drive_session(f'Call {DOWNLOAD} exactly once with fileId "{file_id}" and exportMimeType "application/pdf". '
                        "Then reply only: done", [DOWNLOAD])
    pdf = pdf_from_output(out, file_id)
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
    """Open the folder of a job's files or of a pinned résumé with the file selected and copy the file's path. Returns whether the copy worked."""
    p = p.resolve()
    allowed = (paths.APPLICATIONS, paths.RESUMES / "_pinned")
    if not any(p.is_relative_to(d.resolve()) for d in allowed) or p.suffix.lower() not in ingest.RESUME_TYPES:
        raise ApplyError("That file isn't in the applications or pinned résumés folder.")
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
    sync(job_id)
    a = _job(job_id)["application"]
    if letter_text(a) and not a.get("resume_hash"):
        make_letter(job_id)         # keep the letter in the job's folder even if it was pasted into a form
    if job["status"] in ("applied", *db.OPEN[4:], *db.CLOSED):
        if job["status"] != "skipped":
            with db.connect() as con:
                db.record_sent(con, job_id)
            return
    db.set_status(job_id, "applied")


def prepared_at(job: dict[str, Any]) -> datetime | None:
    v = job["application"].get("prepared_at")
    return datetime.fromisoformat(v) if v else None
