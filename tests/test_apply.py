import json
import sqlite3

import pytest

from jobscout import apply, db, ingest, paths, runner

DOC = "https://docs.google.com/document/d/" + "a" * 30


@pytest.fixture
def job(monkeypatch):
    req = paths.REQUIREMENTS.read_text(encoding="utf-8").replace("- Name: TODO", "- Name: Jo Lee")
    paths.REQUIREMENTS.write_text(req, encoding="utf-8")
    monkeypatch.setattr(apply, "fetch_pdf", lambda file_id: b"%PDF-one")
    job_id = ingest.add_manual("Acme: R&D", "Engineer / Lead")
    ingest.attach_resume(job_id, DOC)
    return job_id


def test_google_doc_becomes_a_named_pdf_in_the_jobs_folder(job):
    p = apply.prepare(job, 1)
    assert p == paths.APPLICATIONS / "Acme R&D - Engineer Lead" / "Jo Lee - Resume.pdf"
    assert p.read_bytes() == b"%PDF-one"
    assert apply.ready_file(db.job(job), 1) == p and apply.ready_file(db.job(job), 2) is None
    assert db.job(job)["status"] == "resume_ready"


@pytest.mark.parametrize("via", ["button", "board"])
def test_applying_records_what_was_sent_and_never_replaces_it(job, monkeypatch, via):
    p = apply.prepare(job, 1)
    apply.mark_applied(job) if via == "button" else db.set_status(job, "applied")
    a = db.job(job)["application"]
    assert (db.job(job)["status"], a["sent_version"], a["sent_file"]) == ("applied", 1, "Jo Lee - Resume.pdf")
    monkeypatch.setattr(apply, "fetch_pdf", lambda file_id: b"%PDF-two")
    apply.prepare(job, 1)
    a = db.job(job)["application"]
    assert p.read_bytes() == b"%PDF-two"
    assert (p.parent / a["sent_file"]).read_bytes() == b"%PDF-one" and "(sent " in a["sent_file"]


def test_marking_does_not_move_a_job_backwards(job):
    apply.prepare(job, 1)
    db.set_status(job, "interviewing")
    apply.mark_applied(job)
    assert db.job(job)["status"] == "interviewing" and db.job(job)["application"]["sent_version"] == 1


def test_applying_without_a_prepared_file_records_nothing(job):
    apply.mark_applied(job)
    assert db.job(job)["status"] == "applied" and "sent_version" not in db.job(job)["application"]


def test_added_files_are_used_as_they_are(job):
    v = ingest.attach_resume(job, filename="mine.docx", content=b"word")
    assert apply.prepare(job, v).name == "Jo Lee - Resume.docx"


def test_versions_without_a_file_to_send_explain_why(job):
    v = ingest.attach_resume(job, "https://example.com/cv")
    with pytest.raises(apply.ApplyError, match="Only Google Docs"):
        apply.prepare(job, v)
    v = ingest.attach_resume(job, filename="x.html", content=b"<p>x")
    with pytest.raises(apply.ApplyError, match="isn't in Google Docs"):
        apply.prepare(job, v)


def test_same_company_and_title_get_separate_folders(job):
    other = ingest.add_manual("Acme: R&D", "Engineer / Lead", location="Elsewhere")
    ingest.attach_resume(other, DOC)
    assert apply.prepare(job, 1).parent != apply.prepare(other, 1).parent


def test_pdf_is_only_taken_from_the_right_document_and_place(tmp_path):
    good = paths.CLAUDE_HOME / "projects" / "p" / "t.pdf"
    good.parent.mkdir(parents=True, exist_ok=True)
    good.write_bytes(b"%PDF-x")
    outside = tmp_path / "o.pdf"
    outside.write_bytes(b"%PDF-x")

    def out(path, file_id="doc"):
        return "\n".join(json.dumps({"message": {"content": [b]}}) for b in (
            {"type": "tool_use", "id": "1", "name": apply.DOWNLOAD, "input": {"fileId": file_id}},
            {"type": "tool_result", "tool_use_id": "1", "content": [
                {"type": "text", "text": f"[Resource] Binary content (application/pdf, 85.3KB) saved to {path}"}]}))
    assert apply.pdf_from_output(out(good), "doc") == b"%PDF-x"
    assert apply.pdf_from_output(out(good, "other"), "doc") is None
    assert apply.pdf_from_output(out(outside), "doc") is None


def test_download_run_can_do_nothing_else(monkeypatch):
    seen = {}
    monkeypatch.setattr(runner, "find_claude", lambda: "claude")
    monkeypatch.setattr(apply.subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd) or type("R", (), {"stdout": ""}))
    with pytest.raises(apply.ApplyError, match="couldn't be downloaded"):
        apply.fetch_pdf("doc")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "ToolSearch"
    assert cmd[cmd.index("--allowedTools") + 1] == f"ToolSearch,{apply.DOWNLOAD}"


def test_older_database_gets_the_new_column():
    con = sqlite3.connect(paths.DB)
    con.execute("ALTER TABLE jobs DROP COLUMN application")
    con.commit()
    con.close()
    db.init()
    assert db.job(ingest.add_manual("Acme", "Engineer"))["application"] == {}


def test_status_message_says_what_was_recorded(job):
    assert db.sent_summary(db.job(job)["application"]) == ""
    apply.prepare(job, 1)
    db.set_status(job, "applied")
    assert db.sent_summary(db.job(job)["application"]) == "résumé v1"


def test_resume_added_with_an_earlier_application_is_recorded_as_sent():
    job_id = ingest.add_manual("Acme", "Engineer", applied_on="2026-12-01")
    v = ingest.attach_resume(job_id, filename="sent.pdf", content=b"%PDF-")
    db.record_sent_version(job_id, v, "2026-12-01")
    a = db.job(job_id)["application"]
    assert (a["sent_version"], a["sent_on"], db.sent_summary(a)) == (1, "2026-12-01", "résumé v1")
    assert any(e["text"] == "Applied with résumé v1" for e in db.events(job_id))


def test_a_download_from_google_docs_becomes_the_preview(job):
    assert not apply.docs_preview(job, 1).exists()
    apply.prepare(job, 1)
    preview = apply.docs_preview(job, 1)
    assert preview.read_bytes() == b"%PDF-one" and preview.is_relative_to(paths.RESUMES)
