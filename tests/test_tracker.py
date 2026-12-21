import json

from jobscout import db, ingest, paths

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
