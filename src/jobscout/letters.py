"""Cover letters: the user's own letter, drafts Claude writes for one job, and turning either into a PDF.

A drafting run (`/job-scout --letter <request>`) can only read, and write work/cover-letter.txt. collect() stores that
text with the job when the run ends. Nothing is sent anywhere: the user edits the text and uses it themselves.
"""
from __future__ import annotations

import io
import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import db, importer, paths

RUN_LETTER = paths.WORK / "cover-letter.txt"
MAX_CHARS = 8000
UPWORK_LIMIT = 5000
MODES = {"none": "None", "mine": "Use mine", "ai": "Write one for this job"}
FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


class LetterError(ValueError):
    """A problem to show the user as is."""


def clean(text: Any) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


# ───────────────────────────── the user's own letter ─────────────────────────────

def own() -> str:
    return clean(paths.LETTER.read_text(encoding="utf-8-sig")) if paths.LETTER.exists() else ""


def fill(text: str, job: dict[str, Any]) -> str:
    """Put the job in place of {company} and {job title}. Everything else stays word for word."""
    values = {"company": job.get("company") or "", "job title": job.get("title") or "", "title": job.get("title") or ""}
    return re.sub(r"\{\s*(company|job[ _]title|title)\s*\}", lambda m: values[m[1].lower().replace("_", " ")], text,
                  flags=re.I)


def text_for(job: dict[str, Any], mode: str) -> str:
    """The letter to show for a choice: this job's edited or drafted text, or the user's own letter filled in."""
    a = job["application"]
    if mode == "ai":
        return a.get("letter_ai") or ""
    if mode == "mine":
        return a.get("letter_mine") or fill(own(), job)
    return ""


def is_upwork(job: dict[str, Any]) -> bool:
    host = (urlparse(job.get("url") or "").hostname or "").lower()
    return (job.get("source") or "") == "upwork" or host == "upwork.com" or host.endswith(".upwork.com")


# ───────────────────────────── drafting with Claude ─────────────────────────────

def request(job: dict[str, Any], instructions: str = "", version: int | None = None) -> str:
    """Save a drafting request and return the prompt for the run."""
    html = next((r["html_path"] for r in db.resumes(job["id"]) if r["version"] == version
                 and (r.get("html_path") or "").lower().endswith((".html", ".htm"))), "")
    req = {
        "kind": "proposal" if is_upwork(job) else "letter",
        "job_id": job["id"],
        "job": {k: job.get(k) for k in ("source", "company", "title", "location", "remote", "comp", "url", "description",
                                         "notes")},
        "fit": job.get("fit", {}),
        "instructions": instructions.strip(),
        "resume_html": html,
        "own_letter": paths.LETTER.name if own() else "",
    }
    name = f"letter-{datetime.now():%Y%m%d-%H%M%S}-{job['id']}.json"
    (paths.REQUESTS / name).write_text(json.dumps(req, indent=2, ensure_ascii=False), encoding="utf-8")
    return f"/job-scout --letter requests/{name}"


def job_id_of(prompt: str) -> int | None:
    m = re.fullmatch(r"/\S+ --letter requests/letter-\d{8}-\d{6}-(\d+)\.json", prompt)
    return int(m[1]) if m else None


def allowed_tools() -> list[str]:
    return importer.allowed_tools()     # the same narrow set: read, and write only to work/


def collect(prompt: str, note: str = "") -> None:
    """Store the run's letter, and Claude's note on what to check, with the job before work/ is deleted."""
    job_id = job_id_of(prompt)
    try:
        text = clean(RUN_LETTER.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        text = ""
    if not job_id or not text:
        raise LetterError("Claude didn't write a letter. See the run's log for why, then try again.")
    if len(text) > MAX_CHARS:
        raise LetterError("Claude's letter came out far too long, so it wasn't used. Try again.")
    db.update_application(job_id, letter_ai=text, letter_note=re.sub(r"[*`]", "", clean(note))[:1000])


# ───────────────────────────── PDF ─────────────────────────────

def header() -> tuple[str, list[str]]:
    body = importer.section(paths.REQUIREMENTS.read_text(encoding="utf-8"), "Résumé header")
    values = [importer.get_line(body, k) or "" for k in ("Name", "Location line", "Email", "Phone", "LinkedIn URL")]
    name, *contact = ["" if importer._is_empty_value(v) else v for v in values]
    return name, [c for c in contact if c]


def to_pdf(text: str, day: date | None = None) -> bytes:
    """The letter as a plain PDF in the résumé's font. Adds the name, contact details and date, unless the letter
    already has the user's email address in it."""
    from fpdf import FPDF
    pdf = FPDF(format="Letter", unit="pt")
    pdf.set_margins(60, 54)
    pdf.set_auto_page_break(True, 54)
    pdf.add_page()
    embedded = (FONTS / "arial.ttf").is_file() and (FONTS / "arialbd.ttf").is_file()
    family = "Letter" if embedded else "Helvetica"
    if embedded:
        pdf.add_font(family, "", str(FONTS / "arial.ttf"))
        pdf.add_font(family, "B", str(FONTS / "arialbd.ttf"))

    def write(s: str, height: float, align: str = "L") -> None:
        s = s if embedded else s.encode("latin-1", "replace").decode("latin-1")     # built-in fonts have no more than that
        pdf.multi_cell(0, height, s, align=align, new_x="LMARGIN", new_y="NEXT")

    name, contact = header()
    if name and not any(c.lower() in text.lower() for c in contact if "@" in c):
        pdf.set_font(family, "B", 18)
        write(name, 24, "C")
        if contact:
            pdf.set_font(family, "", 10)
            write(" | ".join(contact), 14, "C")
        pdf.ln(16)
        pdf.set_font(family, "", 10.5)
        d = day or date.today()
        write(f"{d:%B} {d.day}, {d.year}", 15)
        pdf.ln(10)
    pdf.set_font(family, "", 10.5)
    for para in re.split(r"\n\s*\n", clean(text)):
        write(para, 15)
        pdf.ln(8)
    pdf.set_title("Cover letter")
    return bytes(pdf.output())


def append(resume: bytes, letter: bytes) -> bytes:
    """One PDF with the résumé first and the letter after it."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError
    out = PdfWriter()
    try:
        for part in (resume, letter):
            out.append(PdfReader(io.BytesIO(part)))
        buf = io.BytesIO()
        out.write(buf)
    except (PyPdfError, ValueError, KeyError) as e:
        raise LetterError("The letter couldn't be added to this résumé PDF. It may be password-protected. Use separate "
                          "files instead.") from e
    return buf.getvalue()
