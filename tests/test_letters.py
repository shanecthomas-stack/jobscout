import io
import json

import pytest
from pypdf import PdfReader, PdfWriter

from jobscout import apply, config, db, ingest, letters, paths, runner

DOC = "https://docs.google.com/document/d/" + "a" * 30


def pdf_text(data):
    return [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]


@pytest.fixture
def job(monkeypatch):
    req = paths.REQUIREMENTS.read_text(encoding="utf-8")
    for a, b in (("- Name: TODO", "- Name: Zoë Lee"), ("- Email: TODO", "- Email: zoe@example.com")):
        req = req.replace(a, b)
    paths.REQUIREMENTS.write_text(req, encoding="utf-8")
    monkeypatch.setattr(apply, "fetch_pdf", lambda file_id: letters.to_pdf("RESUME BODY"))
    job_id = ingest.add_manual("Acme", "Engineer")
    ingest.attach_resume(job_id, DOC)
    return job_id


def app_of(job_id):
    return db.job(job_id)["application"]


def test_own_letter_only_changes_the_job_details(job):
    paths.LETTER.write_text("Hi {company}, about {Job Title}/{job_title}. {other} \\1 stays.", encoding="utf-8")
    assert letters.text_for(db.job(job), "mine") == "Hi Acme, about Engineer/Engineer. {other} \\1 stays."


def test_pdf_has_header_once_and_real_characters(job):
    text = "\n".join(pdf_text(letters.to_pdf("Dear Acme,\n\nI’ve led naïve — “big” projects.\n\nZoë")))
    assert "zoe@example.com" in text and "I’ve led naïve — “big” projects." in text
    assert "\n".join(pdf_text(letters.to_pdf("Zoë Lee\nzoe@example.com\n\nDear Acme"))).count("zoe@example.com") == 1


def test_separate_files_by_default_then_combined_and_back(job):
    resume = apply.prepare(job, 1)
    apply.save_letter(job, "ai", "LETTER ONE")
    letter = apply.make_letter(job)
    assert (resume.name, letter.name) == ("Zoë Lee - Resume.pdf", "Zoë Lee - Cover Letter.pdf")
    assert len(pdf_text(resume.read_bytes())) == 1
    apply.set_combined(job, True)
    pages = pdf_text(resume.read_bytes())
    assert "RESUME BODY" in pages[0] and "LETTER ONE" in pages[1]
    apply.save_letter(job, "ai", "LETTER TWO")          # an edit reaches files that were already made
    assert "LETTER TWO" in pdf_text(resume.read_bytes())[1] and "LETTER TWO" in pdf_text(letter.read_bytes())[0]
    apply.save_letter(job, "none", "")
    assert len(pdf_text(resume.read_bytes())) == 1 and not letter.exists()
    assert app_of(job)["letter_ai"] == "LETTER TWO"     # switching back finds it again


def test_combining_before_the_resume_is_downloaded(job):
    apply.save_letter(job, "ai", "LETTER")
    apply.set_combined(job, True)
    assert len(pdf_text(apply.prepare(job, 1).read_bytes())) == 2


def test_files_from_before_letters_existed_can_still_be_combined(job):
    p = apply.prepare(job, 1)
    for f in paths.PDFS.iterdir():
        f.unlink()
    apply.save_letter(job, "ai", "LETTER")
    apply.set_combined(job, True)
    assert len(pdf_text(p.read_bytes())) == 2
    apply.set_combined(job, False)
    assert len(pdf_text(p.read_bytes())) == 1


def test_word_resumes_and_locked_pdfs_are_not_combined(job):
    v = ingest.attach_resume(job, filename="mine.docx", content=b"word")
    apply.save_letter(job, "ai", "LETTER")
    db.update_application(job, combined=True)
    assert apply.prepare(job, v).read_bytes() == b"word" and app_of(job)["combined"] is False
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.encrypt("secret", algorithm="RC4-128")
    buf = io.BytesIO()
    w.write(buf)
    p = apply.prepare(job, ingest.attach_resume(job, filename="locked.pdf", content=buf.getvalue()))
    with pytest.raises(apply.ApplyError, match="separate"):
        apply.set_combined(job, True)
    assert app_of(job)["combined"] is False and p.read_bytes() == buf.getvalue()


def test_what_was_sent_is_recorded_and_kept(job):
    apply.prepare(job, 1)
    apply.save_letter(job, "ai", "SENT LETTER")
    apply.mark_applied(job)                              # pasted into a form: still filed in the job's folder
    a = app_of(job)
    folder = paths.APPLICATIONS / a["folder"]
    assert a["sent_letter"] == "SENT LETTER" and "SENT LETTER" in pdf_text((folder / a["sent_letter_file"]).read_bytes())[0]
    apply.save_letter(job, "ai", "LATER EDIT")
    a = app_of(job)
    assert a["sent_letter"] == "SENT LETTER" and "(sent " in a["sent_letter_file"]
    assert "SENT LETTER" in pdf_text((folder / a["sent_letter_file"]).read_bytes())[0]


def test_unused_drafts_are_not_recorded_as_sent(job):
    db.update_application(job, letter_ai="A DRAFT")
    db.set_status(job, "applied")
    assert not app_of(job).get("sent_letter")


def test_letter_alone_is_recorded(job):
    apply.save_letter(job, "ai", "PROPOSAL")
    apply.mark_applied(job)
    assert app_of(job)["sent_letter"] == "PROPOSAL" and not app_of(job).get("sent_version")


def test_request_and_collect_round_trip(job):
    prompt = letters.request(db.job(job), "Keep it short", 1)
    req = json.loads((paths.DATA / prompt.split()[-1]).read_text(encoding="utf-8"))
    assert (req["kind"], req["instructions"], req["own_letter"]) == ("letter", "Keep it short", "")
    paths.WORK.mkdir(parents=True, exist_ok=True)
    with pytest.raises(letters.LetterError, match="didn't write"):
        letters.collect(prompt)
    letters.RUN_LETTER.write_text("Dear Acme\r\n", encoding="utf-8")
    letters.collect(prompt, "**Check** the `date`.")
    assert (app_of(job)["letter_ai"], app_of(job)["letter_note"]) == ("Dear Acme", "Check the date.")


@pytest.mark.parametrize("source,url,expected", [
    ("upwork", "", True), ("manual", "https://www.upwork.com/jobs/~01", True), ("manual", "https://notupwork.com/x", False)])
def test_upwork_jobs_get_a_proposal(source, url, expected):
    assert letters.is_upwork({"source": source, "url": url}) is expected


def test_letter_runs_can_only_write_scratch_files():
    assert [t for t in letters.allowed_tools() if t.startswith(("Edit", "Write", "Bash"))] == ["Edit(./work/**)"]


def test_letters_with_every_resume_are_opt_in_and_never_replace_one(job):
    cfg = config.load()
    assert "--letters" not in runner.scan_prompt(cfg)
    assert json.loads(runner.build_request(db.job(job), "").read_text(encoding="utf-8"))["cover_letter"] is False
    cfg["letters"]["auto"] = True
    config.save(cfg)
    assert "--letters" in runner.scan_prompt(cfg)
    assert json.loads(runner.build_request(db.job(job), "").read_text(encoding="utf-8"))["cover_letter"] is True
    item = {"key": db.job(job)["key"], "cover_letter": "FIRST"}
    ingest.import_payload({"jobs": [item]})
    ingest.import_payload({"jobs": [item | {"cover_letter": "SECOND"}]})
    assert app_of(job)["letter_ai"] == "FIRST" and "letter_mode" not in app_of(job)
