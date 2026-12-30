import json
import re
from datetime import date, timedelta

import pytest

from jobscout import db, ingest, paths, runner, ui

JOB = {"key": "acme|engineer|remote", "source": "linkedin", "company": "Acme", "title": "Engineer", "score": 82,
       "decision": "tailored", "why": ["Python"],
       "resume": {"drive_url": "https://docs.google.com/document/d/x", "html_file": "resumes/acme/v1.html"}}


def drop(name, payload):
    (paths.INBOX / name).write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")


def test_inbox_import_creates_job_resume_and_seen_list():
    drop("a.json", {"jobs": [JOB]})
    stats = ingest.import_inbox()
    assert (stats["files"], stats["new"], stats["resumes"], stats["errors"]) == (1, 1, 1, 0)
    job = db.jobs()[0]
    assert job["status"] == "resume_ready" and job["fit"]["why"] == ["Python"] and job["resume_count"] == 1
    assert paths.SEEN.read_text(encoding="utf-8").splitlines() == [JOB["key"]]
    assert (paths.INBOX / "processed" / "a.json").exists()


def test_reimport_keeps_user_status_and_notes():
    drop("a.json", {"jobs": [JOB]})
    ingest.import_inbox()
    job_id = db.jobs()[0]["id"]
    db.set_status(job_id, "interviewing")
    db.update_fields(job_id, notes="Call Tuesday")
    drop("b.json", {"jobs": [JOB | {"score": 90}]})
    stats = ingest.import_inbox()
    job = db.job(job_id)
    assert (stats["new"], stats["updated"]) == (0, 1)
    assert (job["status"], job["notes"], job["score"], job["resume_count"]) == ("interviewing", "Call Tuesday", 90, 1)


def test_a_job_given_as_a_link_joins_the_one_already_tracked():
    link = "https://jobs.acme.com/apply?id=7"
    mine = ingest.add_manual("Acme", "Engineer", url=link)
    given = JOB | {"source": "manual", "title": "Engineer II", "url": "https://Jobs.acme.com/apply/?utm_source=x&id=7#top"}
    drop("a.json", {"run": {"mode": "url"}, "jobs": [given]})
    drop("b.json", {"run": {"mode": "url"}, "jobs": [given | {"key": "acme|other|", "url": link.replace("7", "8")}]})
    drop("c.json", {"run": {"mode": "scan"}, "jobs": [given | {"key": "acme|scan|"}]})      # searches match by key only
    ingest.import_inbox()
    assert len(db.jobs()) == 3
    job = db.job(mine)
    assert (job["status"], job["resume_count"], job["source"]) == ("resume_ready", 1, "manual")


def test_a_resume_from_a_link_takes_a_job_out_of_skipped():
    skipped = {k: v for k, v in JOB.items() if k != "resume"} | {"decision": "skip"}
    drop("a.json", {"run": {"mode": "scan"}, "jobs": [skipped]})
    ingest.import_inbox()
    assert db.jobs()[0]["status"] == "skipped"
    drop("b.json", {"run": {"mode": "url"}, "jobs": [JOB]})
    ingest.import_inbox()
    assert [(j["status"], j["resume_count"]) for j in db.jobs()] == [("resume_ready", 1)]


def test_links_to_the_same_posting():
    same = ingest.same_link
    assert same("https://a.com/jobs/1/?gh_src=x") == same("http://A.com/jobs/1")
    assert same("https://a.com/jobs?gh_jid=1") != same("https://a.com/jobs?gh_jid=2")
    assert same("https://a.com/careers#/job/1") != same("https://a.com/careers#/job/2")
    assert same("https://a.com/careers#job-1") != same("https://a.com/careers#job-2")
    assert same("https://a.com/jobs/1#apply") == same("https://a.com/jobs/1")
    assert same("javascript:alert(1)") == same("") == ""


def test_bad_inbox_file_is_set_aside_and_others_still_import():
    drop("a.json", "{not json")
    drop("b.json", {"jobs": [JOB]})
    stats = ingest.import_inbox()
    assert (stats["errors"], stats["new"]) == (1, 1)
    assert (paths.INBOX / "a.bad").exists()


def test_status_change_is_recorded_on_the_timeline():
    job_id = ingest.add_manual("Acme", "Engineer")
    db.set_status(job_id, "applied")
    latest = db.events(job_id)[0]
    assert (latest["from_status"], latest["to_status"]) == ("shortlisted", "applied")


def test_job_already_applied_for_goes_to_applied_with_its_date():
    job_id = ingest.add_manual("Acme", "Engineer", applied_on="2026-01-15")
    job = db.job(job_id)
    assert (job["status"], job["applied_at"]) == ("applied", "2026-01-15")
    # Adding a job that is already tracked updates it instead of duplicating it.
    assert ingest.add_manual("Acme", "Engineer", applied_on="2026-01-12") == job_id
    assert db.job(job_id)["applied_at"] == "2026-01-12"


def test_future_applied_date_is_rejected():
    with pytest.raises(ValueError, match="future"):
        ingest.add_manual("Acme", "Engineer", applied_on=(date.today() + timedelta(days=1)).isoformat())
    assert db.jobs() == []


def test_attached_file_is_copied_and_keeps_applied_status():
    job_id = ingest.add_manual("Acme", "Engineer", applied_on="2026-01-15")
    assert ingest.attach_resume(job_id, filename="C:\\cv\\Jo Lee #1.pdf", content=b"%PDF-1.4") == 1
    r = db.resumes(job_id)[0]
    assert (paths.DATA / r["html_path"]).read_bytes() == b"%PDF-1.4"
    assert ui.resume_file(r["html_path"]).name == "Jo Lee _1.pdf"
    assert db.job(job_id)["status"] == "applied"


def test_attached_link_marks_resume_ready_and_is_not_duplicated():
    job_id = ingest.add_manual("Acme", "Engineer")
    link = "https://docs.google.com/document/d/x"
    assert ingest.attach_resume(job_id, link) == 1
    assert ingest.attach_resume(job_id, link) is None
    job = db.job(job_id)
    assert (job["status"], job["resume_url"], job["resume_count"]) == ("resume_ready", link, 1)


def test_attach_works_on_a_job_found_by_a_run():
    drop("a.json", {"jobs": [JOB]})
    ingest.import_inbox()
    job = db.jobs()[0]
    assert ingest.attach_resume(job["id"], filename="mine.docx", content=b"x") == 2
    # A rebuild still starts from the last HTML version, not the Word file.
    req = json.loads(runner.build_request(job, "").read_text(encoding="utf-8"))
    assert req["previous_resume_html"] == "resumes/acme/v1.html"
    assert req["previous_resume_doc"] == JOB["resume"]["drive_url"]


@pytest.mark.parametrize("name", ["run.exe", "x.pdf.cmd", "noextension"])
def test_other_file_types_are_rejected(name):
    job_id = ingest.add_manual("Acme", "Engineer")
    with pytest.raises(ValueError, match="file type"):
        ingest.attach_resume(job_id, filename=name, content=b"x")


def test_only_documents_in_the_resume_folder_open():
    paths.SETTINGS.write_text("{}")
    assert ui.resume_file("resumes/../settings.json") is None
    assert ui.resume_file("C:/Windows/notepad.exe") is None


def test_settings_from_before_indeed_get_its_tools_and_keep_the_users_own():
    import json
    from jobscout import config
    old = [t for t in config.DEFAULT_TOOLS if "Indeed" not in t] + ["mcp__my_tool"]
    paths.SETTINGS.write_text(json.dumps({"allowed_tools": old, "tools_version": 2}), encoding="utf-8")
    tools = config.load()["allowed_tools"]
    assert "mcp__claude_ai_Indeed__search_jobs" in tools and "mcp__my_tool" in tools
    assert "indeed" not in config.load()["run"]["sources"]           # the user turns it on
    removed = [t for t in config.DEFAULT_TOOLS if "get_job_details" not in t]
    paths.SETTINGS.write_text(json.dumps({"allowed_tools": removed, "tools_version": 3}), encoding="utf-8")
    assert "mcp__claude_ai_Indeed__get_job_details" not in config.load()["allowed_tools"]   # a removal sticks


def test_new_jobs_and_new_resumes_stay_highlighted_until_opened():
    drop("a.json", {"jobs": [JOB]})
    ingest.import_inbox()
    job_id = db.jobs()[0]["id"]
    assert db.job(job_id)["opened_at"] == ""
    assert db.mark_opened(job_id) is True and db.mark_opened(job_id) is False
    drop("b.json", {"jobs": [JOB | {"resume": {"drive_url": "https://docs.google.com/document/d/y"}}]})
    ingest.import_inbox()
    assert db.job(job_id)["opened_at"] == ""                              # a new résumé is news again
    db.mark_all_opened()
    assert db.job(job_id)["opened_at"]


def test_upgrading_highlights_only_the_last_days_resumes():
    import sqlite3
    old, recent, plain = (ingest.add_manual(c, "Engineer") for c in ("Old", "Recent", "Plain"))
    for j in (old, recent):
        ingest.attach_resume(j, f"https://docs.google.com/document/d/{j}")
    con = sqlite3.connect(paths.DB)
    try:
        con.execute("UPDATE jobs SET first_seen='2026-01-01' WHERE id=?", (old,))
        # The jobs table from before this version, keys and all. Rebuilt rather than DROP COLUMN, which older SQLite
        # can't do here.
        sql = con.execute("SELECT sql FROM sqlite_master WHERE name='jobs'").fetchone()[0]
        sql = re.sub(r",([ \t]*--[^\n]*)?\n\s*opened_at TEXT DEFAULT ''[^\n]*", "", sql).replace("TABLE jobs", "TABLE old", 1)
        assert "opened_at" not in sql
        cols = ", ".join(r[1] for r in con.execute("PRAGMA table_info(jobs)") if r[1] != "opened_at")
        con.executescript(f"PRAGMA foreign_keys=OFF; {sql}; INSERT INTO old SELECT {cols} FROM jobs; DROP TABLE jobs; "
                          "ALTER TABLE old RENAME TO jobs;")
        con.commit()
    finally:
        con.close()
    db.init()
    assert db.job(recent)["opened_at"] == "" and db.job(old)["opened_at"] and db.job(plain)["opened_at"]


def test_source_names():
    assert [db.source_label(s) for s in ("linkedin", "upwork", "indeed", "manual", "ladders", "")] == \
        ["LinkedIn", "Upwork", "Indeed", "Added by you", "Ladders", ""]


def test_sidebar_count_matches_what_the_pipeline_highlights():
    strong = ingest.add_manual("Strong", "Engineer")
    weak = ingest.add_manual("Weak", "Engineer")
    gone = ingest.add_manual("Gone", "Engineer")
    for j, score in ((strong, 80), (weak, 40), (gone, 90)):
        db.update_fields(j, score=score)
    db.set_status(gone, "rejected")
    db.set_status(weak, "new")                            # added jobs start out shortlisted
    assert db.unseen_count() == 1                         # weak new jobs are hidden on the board, closed ones too
    db.mark_opened(strong)
    assert db.unseen_count() == 0


def test_follow_up_chip_turns_amber_when_due():
    job = {"status": "applied", "next_date": (date.today() + timedelta(days=3)).isoformat(), "next_step": "Call <Sam>"}
    assert 'class="chip"' in ui.chips(job) and "due" not in ui.chips(job) and "Call &lt;Sam&gt;" in ui.chips(job)
    job["next_date"] = date.today().isoformat()
    assert 'class="chip due"' in ui.chips(job)
    assert "⏰" not in ui.chips(job | {"status": "rejected"})
