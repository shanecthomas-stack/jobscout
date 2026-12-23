"""Pinned résumés: named copies of résumés the user wants to reuse for other jobs.

A pinned résumé is independent of the job it came from. It has a row in the pinned table, a folder of its own in
resumes/_pinned, and a copy in the "Pinned résumés" folder on Google Drive. Reading them never contacts Google;
only start(), refresh() and use_as_is() do, each for one résumé and only when the user asks.

A Google Doc is copied as a Doc, and its PDF is kept here as the preview. A file the user adds is uploaded as it is,
and the file here stays the one that's used.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import apply, db, importer, ingest, paths

FOLDER = paths.RESUMES / "_pinned"
STATE = paths.DATA / "pinned.json"              # the Drive folder's id. Runs can't write here
DRIVE_FOLDER = "Pinned résumés"
COPY = "mcp__claude_ai_Google_Drive__copy_file"
CREATE = "mcp__claude_ai_Google_Drive__create_file"
READ_PINNED = "Read(./resumes/_pinned/**)"      # sending a file by reference needs permission to read it
FOLDER_TYPE = "application/vnd.google-apps.folder"
DOCS = "https://docs.google.com/document/"
MIME = {".pdf": "application/pdf", ".doc": "application/msword", ".odt": "application/vnd.oasis.opendocument.text",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".rtf": "application/rtf",
        ".txt": "text/plain", ".md": "text/markdown", ".html": "text/html", ".htm": "text/html"}
_drive = threading.Lock()                       # one copy at a time, so two first pins don't make two folders


class PinError(ValueError):
    """A problem to show the user as is."""


# ───────────────────────────── reading ─────────────────────────────

def all_pinned() -> list[dict[str, Any]]:
    with db.connect() as con:
        out = [dict(r) for r in con.execute("SELECT * FROM pinned ORDER BY name COLLATE NOCASE")]
        for p in out:
            p["uses"] = [dict(r) for r in con.execute(
                """SELECT u.how, u.at, j.id AS job_id, j.company, j.title FROM pinned_uses u JOIN jobs j ON j.id=u.job_id
                   WHERE u.pinned_id=? ORDER BY u.id DESC""", (p["id"],))]
    return out


def get(pin_id: int) -> dict[str, Any] | None:
    return next((p for p in all_pinned() if p["id"] == pin_id), None)


def is_doc(link: str | None) -> bool:
    return (link or "").startswith(DOCS)


def local_file(p: dict[str, Any]) -> Path | None:
    f = (paths.DATA / p["file"]).resolve() if p.get("file") else None
    return f if f and f.is_relative_to(FOLDER.resolve()) and f.is_file() else None


def usable(p: dict[str, Any]) -> bool:
    """Whether it can be put on a job now: its Doc has been copied, or it's a file kept here."""
    return is_doc(p["drive_url"]) or (not p["source_url"] and local_file(p) is not None)


def outdated(p: dict[str, Any]) -> bool:
    """Whether the work history was edited after this résumé was taken."""
    return (paths.HISTORY.is_file()
            and datetime.fromtimestamp(paths.HISTORY.stat().st_mtime) > datetime.fromisoformat(p["taken_at"]))


def mentions(file: Path | None, company: str) -> bool:
    """Whether a résumé Claude wrote names the company it was written for."""
    company = re.sub(r"[\s,]+(inc|llc|ltd|corp)\.?$", "", (company or "").strip(), flags=re.I)
    if not company or not file or file.suffix.lower() not in (".html", ".htm"):
        return False
    text = file.read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script|title)\b.*?</\1>", " ", text)))
    return re.search(rf"(?<!\w){re.escape(company)}(?!\w)", re.sub(r"\s+", " ", text), re.I) is not None


# ───────────────────────────── pinning ─────────────────────────────

def _checked_name(name: str, but: int = 0) -> str:
    name = " ".join((name or "").split())[:80]
    if not apply._safe(name):
        raise PinError("Give it a name.")
    if any(p["name"].lower() == name.lower() and p["id"] != but for p in all_pinned()):
        raise PinError("Another pinned résumé already has that name.")
    return name


def _add(name: str, description: str, source_url: str, filename: str, content: bytes, job: dict[str, Any] | None = None,
         version: int | None = None) -> int:
    name = _checked_name(name)
    label = " – ".join(x for x in ((job or {}).get("company"), (job or {}).get("title")) if x)
    with db.connect() as con:
        pin_id = int(con.execute(
            """INSERT INTO pinned(name, description, created_at, taken_at, job_id, version, source_label, source_url, state)
               VALUES (?,?,?,?,?,?,?,?,'copying')""",
            (name, description.strip(), db.now(), db.now(), job["id"] if job else None, version, label,
             source_url)).lastrowid)
    if content:
        _keep(pin_id, name, Path(filename).suffix.lower(), content)
    return pin_id


def _keep(pin_id: int, name: str, ext: str, content: bytes) -> None:
    """Make this the pinned résumé's one local file."""
    p = get(pin_id)
    old = local_file(p) if p else None
    folder = old.parent if old else FOLDER / apply._safe(name, 60)
    if not old and folder.exists():
        folder = FOLDER / f"{apply._safe(name, 60)} ({pin_id})"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{apply._safe(name, 60)}{ext}"
    dest.write_bytes(content)
    if old and old != dest.resolve():
        old.unlink(missing_ok=True)
    _set(pin_id, file=dest.resolve().relative_to(paths.DATA.resolve()).as_posix())


def _set(pin_id: int, **values: Any) -> None:
    with db.connect() as con:
        con.execute(f"UPDATE pinned SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), pin_id))


def pin_version(job: dict[str, Any], version: dict[str, Any], name: str, description: str) -> int:
    """Pin one version of a job's résumé. Shows at once with the local copy; call start() for the Drive copy."""
    link = version.get("drive_url") or ""
    file = local_version(job["id"], version)
    if not is_doc(link):
        if not file:
            raise PinError("This version isn't in Google Docs and has no file on this PC, so there's nothing to copy.")
        link = ""
    return _add(name, description, link, file.name if file else "", file.read_bytes() if file else b"", job,
                version["version"])


def pin_own(name: str, description: str, link: str = "", filename: str = "", content: bytes = b"") -> int:
    """Pin a résumé that never belonged to a job, from a file or a Google Docs link."""
    link = link.strip()
    if not link and not content:
        raise PinError("Paste a Google Docs link or choose a file.")
    if link and content:
        raise PinError("Use either a link or a file, not both.")
    if link:
        try:
            importer.doc_id(link)
        except importer.ImportFailed as e:
            raise PinError(str(e)) from None
    elif Path(filename).suffix.lower() not in ingest.RESUME_TYPES:
        raise PinError("That file type isn't supported. Use PDF, Word, ODT, RTF, text or HTML.")
    return _add(name, description, link, filename, content)


def edit(pin_id: int, name: str, description: str) -> None:
    _set(pin_id, name=_checked_name(name, but=pin_id), description=description.strip())


def unpin(pin_id: int) -> None:
    """Remove it from the app and this PC. The copy on Google Drive stays."""
    p = get(pin_id)
    file = local_file(p) if p else None
    with db.connect() as con:
        con.execute("DELETE FROM pinned WHERE id=?", (pin_id,))
    if file:
        shutil.rmtree(file.parent, ignore_errors=True)


def local_version(job_id: int, version: dict[str, Any]) -> Path | None:
    """The local copy of a job's résumé: what was last downloaded from Google Docs, or else the original file."""
    p = apply.docs_preview(job_id, version["version"])
    if p.is_file():
        return p
    p = (paths.DATA / version["html_path"]).resolve() if version.get("html_path") else None
    ok = p and p.is_relative_to(paths.RESUMES.resolve()) and p.suffix.lower() in ingest.RESUME_TYPES and p.is_file()
    return p if ok else None


# ───────────────────────────── Google Drive ─────────────────────────────

def start(pin_id: int) -> None:
    """Make the Drive copy in the background. The card shows the progress."""
    _set(pin_id, state="copying", error="")
    threading.Thread(target=_copy, args=(pin_id,), daemon=True).start()


def interrupted() -> None:
    """Copies that were going when the app closed. Called when it opens."""
    with db.connect() as con:
        con.execute("UPDATE pinned SET state='failed', error='JobScout closed before the copy finished.' "
                    "WHERE state='copying'")


def _copy(pin_id: int) -> None:
    try:
        with _drive:
            p = get(pin_id)
            if not p:
                return
            folder = _drive_folder()
            if p["source_url"]:
                url, pdf = copy_doc(p["source_url"], p["name"], folder)
                if not get(pin_id):
                    return                      # unpinned meanwhile
                _set(pin_id, drive_url=url, taken_at=db.now())
                _keep(pin_id, p["name"], ".pdf", pdf)
            else:
                _set(pin_id, drive_url=_upload(local_file(p), p["name"], folder))
        _set(pin_id, state="ready", error="")
    except Exception as e:  # noqa: BLE001 - whatever went wrong belongs on the card, not in a lost thread
        _set(pin_id, state="failed", error=str(e) if isinstance(e, (apply.ApplyError, PinError)) else f"Unexpected: {e}")


def refresh(pin_id: int) -> None:
    """Get the user's latest edits to a pinned Google Doc."""
    p = get(pin_id)
    if not p or not is_doc(p["drive_url"]):
        raise PinError("This one isn't a Google Doc, so there's nothing to update.")
    pdf = apply.fetch_pdf(importer.doc_id(p["drive_url"]))
    if get(pin_id):
        _keep(pin_id, p["name"], ".pdf", pdf)
        _set(pin_id, taken_at=db.now())


def results(output: str, tool: str) -> list[tuple[dict[str, Any], str, bool]]:
    """(input, result text, failed) of each call to a tool. Taken from the tool itself, not from what Claude says."""
    calls: dict[str, dict[str, Any]] = {}
    out = []
    for line in output.splitlines():
        try:
            message = json.loads(line).get("message")
        except (ValueError, AttributeError):
            continue
        blocks = message.get("content") if isinstance(message, dict) else None
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") == tool:
                calls[b.get("id", "")] = b.get("input") or {}
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                c = b.get("content")
                text = "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c or "")
                out.append((calls[b["tool_use_id"]], text, bool(b.get("is_error"))))
    return out


def _new_id(output: str, tool: str, **expected: str) -> str:
    """The id of the file a tool made, if it was called with the expected input."""
    problem = ""
    for given, text, failed in results(output, tool):
        if any(given.get(k) != v for k, v in expected.items()):
            continue
        m = None if failed else re.search(r'"id"\s*:\s*"([\w-]{15,})"', text)
        if m:
            return m[1]
        problem = " ".join(text.split())[:200]
    raise PinError("Google Drive didn't make the copy." + (f" It said: {problem}" if problem else
                   " Check that the Google Drive connector is on, then try again."))


def _drive_folder() -> str:
    try:
        saved = json.loads(STATE.read_text(encoding="utf-8")).get("driveFolderId")
    except (OSError, ValueError, AttributeError):
        saved = None
    if saved:
        return saved
    want = {"title": DRIVE_FOLDER, "contentMimeType": FOLDER_TYPE}
    if main_folder():
        want["parentId"] = main_folder()
    out = apply.drive_session(f"Call {CREATE} exactly once with this input: {json.dumps(want, ensure_ascii=False)}. "
                              "Then reply only: done", [CREATE])
    made = _new_id(out, CREATE, **want)
    STATE.write_text(json.dumps({"driveFolderId": made}), encoding="utf-8")
    return made


def main_folder() -> str:
    """The "Job Scout" folder on Drive, made by the first search. '' if there isn't one yet."""
    try:
        found = str(json.loads(paths.STATE.read_text(encoding="utf-8")).get("driveFolderId") or "")
    except (OSError, ValueError, AttributeError):
        return ""
    return found if re.fullmatch(r"[\w-]{15,}", found) else ""


def copy_doc(link: str, title: str, parent: str) -> tuple[str, bytes]:
    """Copy a Google Doc as it is now. Returns the copy's link and its PDF."""
    source = importer.doc_id(link)
    want = {"fileId": source, "title": apply._safe(title, 150)} | ({"parentId": parent} if parent else {})
    out = apply.drive_session(
        f"1. Call {COPY} exactly once with this input: {json.dumps(want, ensure_ascii=False)}\n"
        f'2. Call {apply.DOWNLOAD} exactly once with exportMimeType "application/pdf" and, as fileId, the id of the new '
        "file that step 1 returned.\nIf step 1 fails, stop. Then reply only: done", [COPY, apply.DOWNLOAD])
    made = _new_id(out, COPY, **want)
    if made == source:
        raise PinError("Google Drive returned the original instead of a copy. Try again.")
    pdf = apply.pdf_from_output(out, made) or apply.fetch_pdf(made)
    return f"{DOCS}d/{made}/edit", pdf


def _upload(file: Path | None, title: str, parent: str) -> str:
    """Put the user's own file on Drive unchanged, so its layout isn't converted."""
    if not file:
        raise PinError("The file is no longer on this PC.")
    ref = f"sha256:{hashlib.sha256(file.read_bytes()).hexdigest()}:{file.as_posix()}"
    want = {"title": f"{apply._safe(title)}{file.suffix}", "contentMimeType": MIME[file.suffix.lower()],
            "disableConversionToGoogleType": True, "parentId": parent, "base64Content": ref}
    out = apply.drive_session(f"Call {CREATE} exactly once with this input: {json.dumps(want, ensure_ascii=False)}. "
                              "base64Content is a file reference: pass it as it is. Then reply only: done", [CREATE, READ_PINNED])
    made = _new_id(out, CREATE, title=want["title"], parentId=parent)
    return f"https://drive.google.com/file/d/{made}/view"


# ───────────────────────────── using one for a job ─────────────────────────────

def record_use(pin_id: int, job_id: int, how: str) -> None:
    with db.connect() as con:
        if con.execute("SELECT 1 FROM pinned WHERE id=?", (pin_id,)).fetchone():
            con.execute("INSERT INTO pinned_uses(pinned_id, job_id, at, how) VALUES (?,?,?,?)", (pin_id, job_id, db.now(), how))


def use_as_is(pin_id: int, job_id: int) -> int:
    """Add the pinned résumé to a job as its next version. A Doc is copied first, so editing it for this job leaves the
    pinned one alone."""
    p, job = get(pin_id), db.job(job_id)
    if not p or not job:
        raise PinError("That résumé or job no longer exists.")
    if not usable(p):
        raise PinError("This one hasn't been copied to Google Drive yet. Use Try again on its card in Résumés first.")
    note = f"From pinned résumé: {p['name']}"
    if is_doc(p["drive_url"]):
        title = f"Résumé – {job.get('company') or ''} – {job.get('title') or ''} – {date.today().isoformat()}"
        url, pdf = copy_doc(p["drive_url"], title, main_folder())
        with db.connect() as con:
            v = ingest._next_version(con, job_id)
            apply.docs_preview(job_id, v, create=True).write_bytes(pdf)
            ingest._insert_resume(con, job_id, v, url, "", note, f"Résumé v{v} added from pinned résumé “{p['name']}”")
    else:
        file = local_file(p)
        v = ingest.attach_resume(job_id, filename=file.name, content=file.read_bytes())
        with db.connect() as con:
            con.execute("UPDATE resumes SET instructions=? WHERE job_id=? AND version=?", (note, job_id, v))
    record_use(pin_id, job_id, "as is")
    return v


def base_for_build(pin_id: int) -> dict[str, Any]:
    """What a build request says about the pinned résumé to start from."""
    p = get(pin_id)
    if not p or not usable(p):
        raise PinError("That pinned résumé isn't ready to use yet.")
    return {"pinned_id": p["id"], "name": p["name"], "description": p["description"], "drive_url": p["drive_url"] or "",
            "file": p["file"] or "", "written_for": p["source_label"]}


def built(prompt: str, job_ids: list[int]) -> None:
    """After a successful build: note which pinned résumé it started from, if any."""
    m = re.search(r'--build "([^"]+)"', prompt)
    try:
        base = json.loads(Path(m[1]).read_text(encoding="utf-8")).get("base_resume") if m else None
    except (OSError, ValueError):
        return
    for job_id in job_ids if base else []:
        record_use(int(base["pinned_id"]), job_id, "tailored")
