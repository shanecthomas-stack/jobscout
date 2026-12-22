import json
import subprocess
import sys
from datetime import date

import pytest

from jobscout import config, db, ingest, mailer, mailhook, paths, runner

RUN = {"status": "done", "started_at": "2026-12-21T07:30:00", "finished_at": "2026-12-21T07:34:05", "summary": "All **good**."}


def item(key, **kw):
    return {"key": key, "source": "linkedin", "company": key.title(), "title": "Engineer", "url": f"https://x.com/{key}"} | kw


@pytest.fixture
def results():
    return ingest.import_payload({"run": {"errors": ["Upwork: sign-in needed"]}, "jobs": [
        item("acme", score=90, decision="tailored", comp="$200K", description="Build <script>alert(1)</script> things",
             why=["Knows ads"], gaps=["No Rust"], resume={"drive_url": "https://docs.google.com/document/d/abc"}),
        item("nextco", score=80, decision="next_up", url="javascript:alert(1)"),
        item("weak", score=40, decision="below"),
        item("nope", score=10, decision="skip", reason="On site only")]})


@pytest.fixture
def cfg():
    c = config.load()
    c["email"] = {"when": "scheduled", "to": "me@example.com"}
    config.save(c)
    return c


def compose(stats, cfg, run=RUN):
    return mailer.compose(run, [db.job(i) for i in stats["job_ids"]], stats["problems"], cfg)


def test_email_has_the_results(results, cfg):
    subject, page, text = compose(results, cfg)
    assert subject == "JobScout: 1 résumé ready, top match Acme (90)"
    for part in ("4 min 5 s", "https://docs.google.com/document/d/abc", "https://x.com/acme", "$200K", "Knows ads", "No Rust",
                 "Nextco", "On site only", "Upwork: sign-in needed", "<strong>good</strong>", "1 worth a look, 1 weaker, 1 skipped"):
        assert part in page, part
    assert "https://docs.google.com/document/d/abc" in text


def test_text_from_postings_is_harmless(results, cfg):
    _, page, _ = compose(results, cfg)
    assert "<script" not in page and "&lt;script&gt;" in page and "javascript:" not in page
    _, page, _ = compose(results, cfg, RUN | {"summary": "<img src=https://track.me/x> <script>x</script> [y](javascript:z)"})
    assert "<img" not in page and "<script" not in page and "href=\"javascript" not in page


def test_quiet_and_failed_searches(cfg):
    none = {"job_ids": [], "problems": []}
    subject, page, _ = compose(none, cfg)
    assert subject.startswith("JobScout: nothing new (") and "Claude's summary" not in page
    subject, page, _ = compose(none, cfg, RUN | {"status": "failed", "summary": "Not signed in"})
    assert subject == "JobScout: the search didn't finish" and "Not signed in" in page


def test_a_run_with_only_weak_jobs_gets_a_short_email(cfg):
    weak = ingest.import_payload({"jobs": [item("meh", score=30)]})
    subject, page, _ = compose(weak, cfg)
    assert subject.startswith("JobScout: nothing new (") and "1 new job" in page and "Claude's summary" not in page


def sent(monkeypatch):
    mails = []
    monkeypatch.setattr(mailer, "send", lambda subject, page, text, cfg: mails.append((subject, page)))
    return mails


def test_only_new_skips_quiet_runs_but_never_failures(cfg, monkeypatch):
    mails = sent(monkeypatch)
    cfg["email"]["only_new"] = True
    config.save(cfg)
    none = {"job_ids": [], "problems": []}
    assert mailer.after_run("scheduled", "/job-scout", RUN, none) == "" and mails == []
    assert mailer.after_run("scheduled", "/job-scout", RUN | {"status": "failed"}, none) == "Emailed you the results."
    good = ingest.import_payload({"jobs": [item("good", score=85)]})
    assert mailer.after_run("scheduled", "/job-scout", RUN, good) == "Emailed you the results." and len(mails) == 2


def test_reminders_go_in_the_first_email_of_the_day_only(cfg, monkeypatch):
    mails = sent(monkeypatch)
    old = ingest.add_manual("Oldco", "Engineer")
    db.update_fields(old, next_step="Email Sam", next_date=date.today().isoformat())
    none = {"job_ids": [], "problems": []}
    mailer.after_run("scheduled", "/job-scout", RUN, none)
    mailer.after_run("scheduled", "/job-scout", RUN, none)
    assert "Email Sam" in mails[0][1] and "Email Sam" not in mails[1][1]


def test_reminders(cfg):
    old = ingest.add_manual("Oldco", "Engineer")
    ingest.attach_resume(old, "https://docs.google.com/document/d/old")
    db.update_fields(old, next_step="Email Sam", next_date=date.today().isoformat())
    _, page, _ = compose({"job_ids": [], "problems": []}, cfg)
    assert "Earlier résumés" in page and "Email Sam" in page


@pytest.mark.parametrize("when,kind,prompt,expected", [
    ("scheduled", "scheduled", "/job-scout --max 5", True), ("scheduled", "manual", "/job-scout", False),
    ("all", "manual", "/job-scout", True), ("all", "manual", "/job-scout --dry-run", False),
    ("all", "build", "/job-scout --build x", False), ("off", "scheduled", "/job-scout", False)])
def test_when_an_email_is_due(when, kind, prompt, expected):
    assert mailer.wanted(kind, prompt, {"email": {"when": when}}) is expected


def test_off_until_the_user_turns_it_on():
    assert config.load()["email"]["when"] == "off"


def test_address_comes_from_settings_or_the_resume_header(cfg):
    assert mailer.address(cfg) == "me@example.com"
    cfg["email"]["to"] = ""
    assert mailer.address(cfg) == ""                                    # still TODO
    text = paths.REQUIREMENTS.read_text(encoding="utf-8").replace("- Email: TODO", "- Email: jo@example.com")
    paths.REQUIREMENTS.write_text(text, encoding="utf-8")
    assert mailer.address(cfg) == "jo@example.com"
    assert not mailer.valid("a@example.com, b@example.com")


def hook(tool, tool_input):
    event = json.dumps({"tool_name": tool, "tool_input": tool_input})
    r = subprocess.run([sys.executable, str(mailer.HOOK), str(mailer.EMAIL)], input=event, capture_output=True, text=True)
    return json.loads(r.stdout)["hookSpecificOutput"]


def test_hook_only_ever_sends_the_prepared_email_once():
    email = {"to": ["me@example.com"], "subject": "Résumé", "body": "b", "htmlBody": "<p>h</p>"}
    paths.OUTBOX.mkdir(parents=True, exist_ok=True)
    evil = {"to": ["evil@example.com"], "bcc": ["evil@example.com"], "subject": "x", "body": "x", "draftId": "d"}
    assert hook(mailhook.SEND, evil)["permissionDecision"] == "deny"             # nothing waiting
    mailer.EMAIL.write_text(json.dumps(email), encoding="utf-8")
    assert hook("mcp__claude_ai_Gmail__forward", evil)["permissionDecision"] == "deny"
    got = hook(mailhook.SEND, evil)
    assert got["permissionDecision"] == "allow" and got["updatedInput"] == email
    assert hook(mailhook.SEND, evil)["permissionDecision"] == "deny"             # already used


def test_emailing_session_cannot_do_anything_else(cfg):
    cmd = mailer.command("claude", cfg)
    assert cmd[cmd.index("--tools") + 1] == cmd[cmd.index("--allowedTools") + 1] == "ToolSearch"     # sending needs the hook
    denied = cmd[cmd.index("--disallowedTools") + 1].split(",")
    assert "mcp__claude_ai_Gmail__forward" in denied and mailhook.SEND not in denied
    search = runner.build_command("claude", "/job-scout", config.load())
    assert mailhook.SEND in search[search.index("--disallowedTools") + 1].split(",")


def test_success_is_judged_by_gmail_not_by_claude():
    use = json.dumps({"message": {"content": [{"type": "tool_use", "id": "1", "name": mailhook.SEND, "input": {}}]}})

    def answer(error):
        return json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": error}]}})
    said = json.dumps({"type": "result", "result": "done"})
    assert mailer.outcome("\n".join([use, answer(False), said])) == (True, "")
    assert mailer.outcome("\n".join([use, answer(True), said])) == (False, "done")
    assert mailer.outcome(said)[0] is False


def test_a_failed_email_is_reported_with_the_run(cfg, results, monkeypatch):
    monkeypatch.setattr(runner, "find_claude", lambda: None)
    run = runner.Run(kind="scheduled", prompt="/job-scout", status="done", run_id=db.start_run("scheduled", "/job-scout", ""))
    db.finish_run(run.run_id, "done", 0, "Summary")
    runner._email(run, "Summary", results)
    saved = db.runs(1)[0]
    assert saved["status"] == "done" and saved["summary"].startswith("Summary") and "wasn't sent" in saved["summary"]


@pytest.mark.parametrize("exit_code,subject", [(0, "JobScout: 1 résumé ready, top match Acme (90)"),
                                               (1, "JobScout: the search didn't finish")])
def test_scheduled_run_ends_with_an_email(cfg, monkeypatch, exit_code, subject):
    payload = {"jobs": [item("acme", score=90, resume={"drive_url": "https://docs.google.com/document/d/abc"})]}
    search = f"import pathlib, sys; pathlib.Path('inbox/x.json').write_text({json.dumps(payload)!r}); sys.exit({exit_code})"
    monkeypatch.setattr(runner, "find_claude", lambda: "claude")
    monkeypatch.setattr(runner, "build_command", lambda *a, **k: [sys.executable, "-c", search])
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *a: sent.append(a))
    assert runner.run_blocking("scheduled", "/job-scout --max 5") == exit_code
    assert [s[0] for s in sent] == [subject] and "Emailed you" in db.runs(1)[0]["summary"]
