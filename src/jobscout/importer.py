"""Import a work history: keep JobScout's own copy and fill in the profile and requirements from it.

1. prepare_file / prepare_doc save the request. A background run (`/job-scout --import`) reads the document and
   writes a draft to work/. It can write nowhere else.
2. collect() checks the draft when the run ends and moves it to imports/, which runs can't write to.
3. changes() compares the draft with the current files, and apply() saves only what the user ticked, after a backup.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths

FILE_TYPES = (".pdf", ".txt", ".md")
PROMPT = "/job-scout --import imports/request.json"
DRIVE_READ = "mcp__claude_ai_Google_Drive__read_file_content"
SOURCE_VALUE = "work-history.md (JobScout's own copy: edit it in Settings › Work history, or import again)"
THIN_WORDS = 400
KEEP_BACKUPS = 10

DRAFT = paths.IMPORTS / "draft.json"
SOURCE = paths.IMPORTS / "source.md"
REQUEST = paths.IMPORTS / "request.json"
RUN_DRAFT = paths.WORK / "import-draft.json"
BACKUPS = paths.IMPORTS / "backups"
FILES = {"history": paths.HISTORY, "profile": paths.PROFILE, "requirements": paths.REQUIREMENTS}


class ImportFailed(ValueError):
    """A problem to show the user as is."""


# ───────────────────────────── starting an import ─────────────────────────────

def extract_text(name: str, content: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext not in FILE_TYPES:
        raise ImportFailed("Use a PDF, text or Markdown file. For a Word file, open it in Google Docs and use its link.")
    if ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        try:
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
        except (PyPdfError, ValueError, KeyError) as e:
            raise ImportFailed("That PDF couldn't be read. It may be damaged or password-protected.") from e
        if not text.strip():
            raise ImportFailed("That PDF has no text in it, so it may be a scan. Use a Google Doc or a text file instead.")
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ImportFailed("That file is empty.")
    return text + "\n"


def doc_id(url: str) -> str:
    m = re.match(r"https://docs\.google\.com/document/(?:u/\d+/)?d/([\w-]{20,})", url.strip())
    if not m:
        raise ImportFailed("Paste a Google Docs link. It starts with https://docs.google.com/document/d/")
    return m[1]


def discard() -> None:
    for p in (DRAFT, SOURCE, REQUEST):
        p.unlink(missing_ok=True)


def prepare_file(name: str, content: bytes) -> str:
    text = extract_text(name, content)
    discard()
    SOURCE.write_text(text, encoding="utf-8")
    return _request({"source": "file", "path": "imports/source.md"})


def prepare_doc(url: str) -> str:
    file_id = doc_id(url)
    discard()
    return _request({"source": "google_doc", "file_id": file_id})


def _request(req: dict[str, Any]) -> str:
    REQUEST.write_text(json.dumps(req, indent=2), encoding="utf-8")
    return PROMPT


def allowed_tools() -> list[str]:
    """An import run needs far less than a job search: read the document, write the draft."""
    return ["Read", "Glob", "Grep", "ToolSearch", "Edit(./work/**)", DRIVE_READ]


# ───────────────────────────── finishing the run ─────────────────────────────

def collect(log_path: Path) -> None:
    """Take the run's draft (and, for a Google Doc, the document's exact text) before work/ is deleted."""
    try:
        req = json.loads(REQUEST.read_text(encoding="utf-8"))
        draft = json.loads(RUN_DRAFT.read_text(encoding="utf-8-sig"))
        if not isinstance(draft, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as e:
        raise ImportFailed("Claude didn't produce a usable draft. See the run's log, then try again.") from e
    if req["source"] == "google_doc":
        text = doc_text_from_log(log_path, req["file_id"])
        if not text:
            raise ImportFailed("The Google Doc couldn't be read. Check that the Google Drive connector is on and that the "
                               "document belongs to, or is shared with, the same Google account.")
        SOURCE.write_text(text.replace("\r\n", "\n").strip() + "\n", encoding="utf-8")
    DRAFT.write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")


def doc_text_from_log(log_path: Path, file_id: str) -> str:
    return doc_text(log_path.read_text(encoding="utf-8", errors="replace"), file_id)


def doc_text(output: str, file_id: str) -> str:
    """The document as Google Drive returned it, so the master copy never depends on the AI retyping it."""
    calls: set[str] = set()
    for line in output.splitlines():
        try:
            message = json.loads(line).get("message")
        except (ValueError, AttributeError):
            continue
        blocks = message.get("content") if isinstance(message, dict) else None
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") == DRIVE_READ and (b.get("input") or {}).get("fileId") == file_id:
                calls.add(b.get("id", ""))
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls and not b.get("is_error"):
                text = _drive_text(b.get("content"))
                if text.strip():
                    return text
    return ""


def _drive_text(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    content = str(content or "")
    if content.lstrip().startswith("<persisted-output>"):       # Claude Code saves long results to a file of its own
        m = re.search(r"saved to: (.+?\.(?:txt|json))\s", content)
        p = Path(m[1]).resolve() if m else None
        if not p or not p.is_relative_to((paths.CLAUDE_HOME / "projects").resolve()) or not p.is_file():
            return ""
        content = p.read_text(encoding="utf-8", errors="replace")
    try:
        data = json.loads(content)
    except ValueError:
        return ""
    return str(data.get("fileContent") or "") if isinstance(data, dict) else ""


def pending() -> bool:
    return DRAFT.exists() and SOURCE.exists()


def load_draft() -> dict[str, Any]:
    return json.loads(DRAFT.read_text(encoding="utf-8"))


def warnings(draft: dict[str, Any]) -> list[str]:
    out = [_line(w) for w in _list(draft.get("warnings"))][:6]
    words = len(SOURCE.read_text(encoding="utf-8").split())
    if words < THIN_WORDS:
        out.insert(0, f"This document is short ({words} words). Résumés only use facts from it, so adding projects, "
                      "results and numbers will make them much better.")
    return out


# ───────────────────────────── markdown sections ─────────────────────────────

def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


def _line(v: Any) -> str:
    """One safe line of text: no line breaks and no leading Markdown heading or list marks."""
    return re.sub(r"^[#\-*\s]+", "", re.sub(r"\s+", " ", str(v if v is not None else ""))).strip()


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else [v] if v else []


def _span(text: str, key: str) -> tuple[int, int] | None:
    """Start and end of the body under the '## ' heading that starts with key."""
    heads = list(re.finditer(r"^## +(.+)$", text, re.M))
    for i, h in enumerate(heads):
        if _norm(h[1]).startswith(_norm(key)):
            return h.end(), heads[i + 1].start() if i + 1 < len(heads) else len(text)
    return None


def section(text: str, key: str) -> str:
    span = _span(text, key)
    return text[span[0]:span[1]].strip("\n") if span else ""


def replace_section(text: str, key: str, body: str) -> str:
    span = _span(text, key)
    if not span:
        return f"{text.rstrip()}\n\n## {key}\n{body}\n"
    rest = text[span[1]:]
    return f"{text[:span[0]]}\n{body}\n" + (f"\n{rest}" if rest else "")


def _is_empty_value(v: str) -> bool:
    return not v or v.startswith("TODO") or bool(re.match(r"\((optional|e\.g|more|import)", v))


def is_blank(body: str, template_body: str) -> bool:
    """True if the user hasn't filled anything in: only template text, TODOs and '(optional…)' hints."""
    known = {ln.strip() for ln in template_body.splitlines()}
    for ln in (x.strip() for x in body.splitlines()):
        if not ln or ln in known:
            continue
        value = ln[1:].strip() if ln.startswith("-") else ln
        if ln.startswith("-") and ":" in value and _is_empty_value(value.split(":", 1)[1].strip()):
            continue
        if not (ln.startswith("-") and _is_empty_value(value)):
            return False
    return True


def set_line(body: str, label: str, value: str) -> str:
    """Set '- Label…: value', keeping the label's own wording and every other line."""
    value = _line(value)
    if not value:
        return body
    lines = body.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"\s*-\s*([^:]+):", ln)
        if m and _norm(m[1]).startswith(_norm(label)):
            lines[i] = f"{m[0]} {value}"
            return "\n".join(lines)
    return "\n".join([*lines, f"- {label}: {value}"])


def get_line(body: str, label: str) -> str | None:
    for ln in body.splitlines():
        m = re.match(r"\s*-\s*([^:]+):(.*)$", ln)
        if m and _norm(m[1]).startswith(_norm(label)):
            return m[2].strip()
    return None


def _with_items(body: str, items: list[str]) -> str:
    """The section's introduction, then the items in place of its old list."""
    intro = []
    for ln in body.splitlines():
        if ln.lstrip().startswith("-"):
            break
        intro.append(ln)
    head = "\n".join(intro).rstrip()
    return (head + "\n\n" if head.strip() else "") + "\n".join(f"- {i}" for i in items)


# ───────────────────────────── review and apply ─────────────────────────────

@dataclass
class Change:
    file: str               # key of FILES
    section: str            # heading, or "" for the whole file
    title: str
    before: str
    after: str
    selected: bool
    note: str = ""


def _read(key: str) -> str:
    p = FILES[key]
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _template(name: str, key: str) -> str:
    return section((paths.TEMPLATES / name).read_text(encoding="utf-8"), key)


def _experience(e: Any) -> str:
    if not isinstance(e, dict):
        return _line(e)
    bullets = _line(e.get("bullets"))
    parts = [_line(e.get("employer")), _line(e.get("title")), _line(e.get("dates")), bullets and f"{bullets} bullets"]
    return " | ".join(p for p in parts if p)


def changes(draft: dict[str, Any]) -> list[Change]:
    """What the import would change. Sections with nothing new are left out."""
    prof = draft.get("profile") if isinstance(draft.get("profile"), dict) else {}
    req = draft.get("requirements") if isinstance(draft.get("requirements"), dict) else {}
    out: list[Change] = []

    current, new = _read("history"), SOURCE.read_text(encoding="utf-8")
    source = get_line(section(_read("profile"), "Master work history"), "Source") or ""
    if new.strip() != current.strip() or not source.startswith(paths.HISTORY.name):
        note = "JobScout keeps this copy and writes every résumé from it. Later changes to the original need a new import."
        if not _is_empty_value(source) and not source.startswith(paths.HISTORY.name):
            note += f" Your profile currently reads: {source}"
        out.append(Change("history", "", "Work history", current, new, not current.strip(), note))

    def add(file: str, key: str, title: str, make) -> None:
        template = _template(f"{file}.md", key)
        before = section(_read(file), key)
        after = make(before or template)
        if after.strip() != before.strip():
            out.append(Change(file, key, title, before, after, is_blank(before, template)))

    for key, title, items in (
            ("Experience on the résumé", "Profile: experience", [_experience(e) for e in _list(prof.get("experience"))]),
            ("Education", "Profile: education", [_line(e) for e in _list(prof.get("education"))]),
            ("Strengths to emphasize", "Profile: strengths", [_line(e) for e in _list(prof.get("strengths"))])):
        items = [i for i in items if i]
        if items:
            add("profile", key, title, lambda body, items=items: _with_items(body, items))

    def lines(pairs: list[tuple[str, Any]]):
        def make(body: str) -> str:
            for label, v in pairs:
                body = set_line(body, label, ", ".join(_line(x) for x in _list(v) if _line(x)))
            return body
        return make
    add("requirements", "Target roles", "Requirements: target roles", lines([
        ("Titles", req.get("titles")), ("Seniority", req.get("seniority")), ("Keywords", req.get("keywords"))]))
    add("requirements", "Résumé header", "Requirements: résumé header", lines([
        ("Name", req.get("name")), ("Location line", req.get("location")), ("Email", req.get("email")),
        ("Phone", req.get("phone")), ("LinkedIn", req.get("linkedin")), ("GitHub", req.get("portfolio"))]))
    return out


def todo_lines(text: str) -> list[str]:
    """Labels of the '- Label: TODO' lines still to fill in."""
    return [m[1].strip() for m in re.finditer(r"^\s*-\s*([^:\n]+):\s*TODO", text, re.M)]


def _merge(text: str, picked: list[Change], file: str) -> str:
    for c in picked:
        if c.file == file:
            text = replace_section(text, c.section, c.after)
    return text


def questions(picked: list[Change]) -> list[str]:
    """Required answers that would still be missing from the requirements after these changes."""
    return todo_lines(_merge(_read("requirements"), picked, "requirements"))


def apply(picked: list[Change], answers: dict[str, str] | None = None) -> None:
    """Save the chosen changes and answers (label -> value). Backs up all three files first."""
    for c in picked:
        now = section(_read(c.file), c.section) if c.section else _read(c.file)
        if now.strip() != c.before.strip():
            raise ImportFailed(f"“{c.title}” was edited after this preview was made. Reopen the import to see it again.")
    profile = _merge(_read("profile"), picked, "profile")
    requirements = _merge(_read("requirements"), picked, "requirements")
    for label, value in (answers or {}).items():
        if _line(value):
            # Only fills lines that still say TODO, wherever they are.
            requirements = re.sub(rf"^(\s*-\s*{re.escape(label)}:)\s*TODO.*$",
                                  lambda m, v=_line(value): f"{m[1]} {v}", requirements, flags=re.M)
    history = next((c.after for c in picked if c.file == "history"), None)
    if history is not None:
        body = section(profile, "Master work history") or _template("profile.md", "Master work history")
        body = set_line(body, "Source", SOURCE_VALUE)
        organized = get_line(body, "How it's organized")
        if organized is not None and _is_empty_value(organized):
            body = set_line(body, "How it's organized", (load_draft().get("profile") or {}).get("organization", ""))
        profile = replace_section(profile, "Master work history", body)
    backup()
    if history is not None:
        paths.HISTORY.write_text(history, encoding="utf-8")
    paths.PROFILE.write_text(profile, encoding="utf-8")
    paths.REQUIREMENTS.write_text(requirements, encoding="utf-8")
    discard()


# ───────────────────────────── backups ─────────────────────────────

def _backups() -> list[Path]:
    return sorted(p for p in BACKUPS.iterdir() if p.is_dir()) if BACKUPS.exists() else []


def backup() -> Path:
    dest = BACKUPS / f"{datetime.now():%Y%m%d-%H%M%S-%f}"
    while dest.exists():            # Windows' clock can return the same time twice
        dest = BACKUPS / f"{datetime.now():%Y%m%d-%H%M%S-%f}"
    dest.mkdir(parents=True)
    for p in FILES.values():
        if p.exists():
            shutil.copy2(p, dest / p.name)
    for old in _backups()[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def last_backup() -> datetime | None:
    b = _backups()
    return datetime.strptime(b[-1].name, "%Y%m%d-%H%M%S-%f") if b else None


def restore_previous() -> None:
    """Swap the current files with the latest backup, so restoring twice gets back to where you were."""
    b = _backups()
    if not b:
        raise ImportFailed("There is nothing to restore yet.")
    previous = b[-1]
    backup()
    for p in FILES.values():
        if (previous / p.name).exists():
            shutil.copy2(previous / p.name, p)
        else:
            p.unlink(missing_ok=True)
    shutil.rmtree(previous, ignore_errors=True)
