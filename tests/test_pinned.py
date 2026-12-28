import json
import os
import time

import pytest

from jobscout import apply, db, ingest, paths, pinned, runner, ui

DOC = "https://docs.google.com/document/d/"
SRC, NEW, FOLDER = "s" * 30, "n" * 30, "f" * 30


def call(tool, given, result, error=False):
    """One tool call and its result, as Claude Code prints them."""
    use = {"message": {"content": [{"type": "tool_use", "id": "t1", "name": tool, "input": given}]}}
    done = {"message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": error,
                                     "content": [{"type": "text", "text": result}]}]}}
    return json.dumps(use) + "\n" + json.dumps(done)


@pytest.fixture
def drive(monkeypatch):
    """A pretend Drive that does what the prompt's JSON input asks. Holds the calls it got."""
    seen = []

    def session(prompt, tools, timeout=0):
        given = json.JSONDecoder().raw_decode(prompt[prompt.index("{"):])[0]
        seen.append((tools[0], given))
        made = FOLDER if given.get("contentMimeType") == pinned.FOLDER_TYPE else "u" * 30 if given.get("fileId") == NEW else NEW
        return call(tools[0], given, json.dumps({"id": made}))
    monkeypatch.setattr(apply, "drive_session", session)
    monkeypatch.setattr(apply, "fetch_pdf", lambda file_id: f"%PDF-{file_id}".encode())
    return seen


@pytest.fixture
def job():
    j = ingest.add_manual("Acme", "Engineer")
    f = paths.RESUMES / "acme" / "v1.html"
    f.parent.mkdir(parents=True)
    f.write_text("<style>.acme{}</style><p>Excited to join Acme</p>", encoding="utf-8")
    with db.connect() as con:
        ingest._insert_resume(con, j, 1, f"{DOC}{SRC}/edit", "resumes/acme/v1.html", "", "")
    return db.job(j)


def pin(job, name="Ad tech"):
    return pinned.pin_version(job, db.resumes(job["id"])[0], name, "Bidding roles")


def test_pinning_copies_the_doc_into_its_own_folder(job, drive):
    i = pin(job)
    assert pinned.local_file(pinned.get(i)).suffix == ".html" and drive == []     # there at once, before Drive
    pinned._copy(i)
    p = pinned.get(i)
    assert p["state"] == "ready" and p["drive_url"] == f"{DOC}{NEW}/edit" and p["source_label"] == "Acme – Engineer"
    assert p["file"] == "resumes/_pinned/Ad tech/Ad tech.pdf" and pinned.local_file(p).read_bytes() == f"%PDF-{NEW}".encode()
    assert [f.name for f in pinned.local_file(p).parent.iterdir()] == ["Ad tech.pdf"]
    assert drive[1] == (pinned.COPY, {"fileId": SRC, "title": "Ad tech", "parentId": FOLDER})
    pinned._copy(pin(job, "Second"))
    assert sum(g.get("contentMimeType") == pinned.FOLDER_TYPE for _, g in drive) == 1       # one folder, remembered


def test_local_copies_can_be_previewed(job):
    """Also when the data folder is reached through a link or a short name, as on GitHub's machines."""
    p = pinned.get(pin(job))
    assert ui.resume_src(str(pinned.local_file(p))) == "/resume-files/_pinned/Ad%20tech/Ad%20tech.html"
    assert ui.resume_src(str(pinned.local_version(job["id"], db.resumes(job["id"])[0]))) == "/resume-files/acme/v1.html"


def test_your_own_file_is_uploaded_unchanged(drive):
    i = pinned.pin_own("Mine", "", filename="cv.docx", content=b"word")
    pinned._copy(i)
    p = pinned.get(i)
    assert p["state"] == "ready" and p["drive_url"].startswith("https://drive.google.com/file/d/")
    given = drive[1][1]
    assert given["title"] == "Mine.docx" and given["disableConversionToGoogleType"] is True
    assert pinned.local_file(p).read_bytes() == b"word"


def test_your_own_file_works_even_if_drive_fails(monkeypatch):
    monkeypatch.setattr(apply, "drive_session", lambda *a, **k: "")
    i = pinned.pin_own("Mine", "", filename="cv.pdf", content=b"%PDF-mine")
    pinned._copy(i)
    p = pinned.get(i)
    assert p["state"] == "failed" and "connector" in p["error"] and pinned.usable(p)
    j = ingest.add_manual("Beta", "Dev")
    v = pinned.use_as_is(i, j)
    assert (paths.DATA / db.resumes(j)[0]["html_path"]).read_bytes() == b"%PDF-mine" and v == 1


def test_a_doc_that_wasnt_copied_cant_be_used(job, monkeypatch):
    monkeypatch.setattr(apply, "drive_session", lambda *a, **k: "")
    i = pin(job)
    pinned._copy(i)
    assert not pinned.usable(pinned.get(i))
    with pytest.raises(pinned.PinError, match="hasn't been copied"):
        pinned.use_as_is(i, job["id"])


@pytest.mark.parametrize("args,message", [
    ({"name": " ", "link": DOC + SRC}, "name"), ({"name": "x"}, "Paste"),
    ({"name": "x", "link": "https://example.com/cv"}, "Google Docs link"),
    ({"name": "x", "filename": "a.exe", "content": b"1"}, "supported"),
    ({"name": "x", "link": DOC + SRC, "filename": "a.pdf", "content": b"1"}, "not both")])
def test_bad_input_is_explained(args, message):
    with pytest.raises(pinned.PinError, match=message):
        pinned.pin_own(description="", **args)
    assert pinned.all_pinned() == []


def test_names(job):
    a, b = pin(job, "Ad tech"), pin(job, "Ad: tech")            # different names, same folder name on Windows
    assert pinned.local_file(pinned.get(a)) != pinned.local_file(pinned.get(b))
    with pytest.raises(pinned.PinError, match="already"):
        pin(job, "ad TECH")
    pinned.edit(a, "Ad tech", "new text")                       # keeping its own name is fine
    assert pinned.get(a)["description"] == "new text"
    pinned.unpin(a)
    assert pinned.local_file(pinned.get(b)) and not (pinned.FOLDER / "Ad tech").exists()


def test_using_one_as_is_makes_a_separate_copy(job, drive):
    paths.STATE.write_text(json.dumps({"driveFolderId": "m" * 30}), encoding="utf-8")
    i = pin(job)
    pinned._copy(i)
    j = ingest.add_manual("Beta", "Dev")
    v = pinned.use_as_is(i, j)
    tool, given = drive[-1]
    assert tool == pinned.COPY and given["fileId"] == NEW and given["parentId"] == "m" * 30 and "Beta" in given["title"]
    r = db.resumes(j)[0]
    assert r["version"] == v and r["instructions"] == "From pinned résumé: Ad tech"
    assert apply.docs_preview(j, v).is_file() and db.job(j)["status"] == "resume_ready"
    assert [(u["company"], u["how"]) for u in pinned.get(i)["uses"]] == [("Beta", "as is")]


def test_tailoring_starts_from_the_pinned_one(job, drive):
    i = pin(job)
    pinned._copy(i)
    req = runner.build_request(job, "", pinned.base_for_build(i))
    data = json.loads(req.read_text(encoding="utf-8"))
    assert data["base_resume"]["drive_url"] == f"{DOC}{NEW}/edit" and data["base_resume"]["written_for"] == "Acme – Engineer"
    assert data["previous_resume_doc"] == data["previous_resume_html"] == ""
    pinned.built(f'/job-scout --build "{req}"', [job["id"]])
    assert pinned.get(i)["uses"][0]["how"] == "tailored"
    plain = runner.build_request(job, "")
    pinned.built(f'/job-scout --build "{plain}"', [job["id"]])
    assert len(pinned.get(i)["uses"]) == 1 and json.loads(plain.read_text(encoding="utf-8"))["base_resume"] is None


def test_only_the_expected_call_counts():
    good = call(pinned.COPY, {"fileId": SRC}, json.dumps({"id": NEW}))
    assert pinned._new_id(good, pinned.COPY, fileId=SRC) == NEW
    with pytest.raises(pinned.PinError):
        pinned._new_id(good, pinned.COPY, fileId="other")
    with pytest.raises(pinned.PinError, match="quota"):
        pinned._new_id(call(pinned.COPY, {"fileId": SRC}, "over quota", True), pinned.COPY, fileId=SRC)


def test_warnings(job):
    f = paths.RESUMES / "acme" / "v1.html"
    assert pinned.mentions(f, "Acme, Inc.") and not pinned.mentions(f, "Acm") and not pinned.mentions(f, "")
    f.write_text("<style>.acme{}</style><p>Hello</p>", encoding="utf-8")
    assert not pinned.mentions(f, "Acme")
    i = pin(job)
    assert not pinned.outdated(pinned.get(i))
    paths.HISTORY.write_text("x", encoding="utf-8")
    os.utime(paths.HISTORY, (time.time() + 60,) * 2)
    assert pinned.outdated(pinned.get(i))


def test_deleting_the_job_keeps_the_pinned_one(job):
    i = pin(job)
    with db.connect() as con:
        con.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
    assert pinned.get(i)["job_id"] is None and pinned.get(i)["source_label"] == "Acme – Engineer"


def test_a_copy_cut_off_by_closing_the_app_can_be_retried(job):
    i = pin(job)
    pinned.interrupted()
    assert pinned.get(i)["state"] == "failed"


def test_preview_update_doesnt_prepare_an_application(job, drive):
    apply.update_preview(job["id"], 1)
    assert apply.docs_preview(job["id"], 1).is_file() and not list(paths.APPLICATIONS.iterdir())


def test_drive_sessions_can_only_use_their_tools(monkeypatch):
    seen = {}
    monkeypatch.setattr(runner, "find_claude", lambda: "claude")
    monkeypatch.setattr(apply.subprocess, "run", lambda cmd, **k: seen.update(cmd=cmd) or type("R", (), {"stdout": ""})())
    apply.drive_session("x", [pinned.CREATE, pinned.READ_PINNED])
    cmd = seen["cmd"]
    assert cmd[cmd.index("--allowedTools") + 1] == f"ToolSearch,{pinned.CREATE},{pinned.READ_PINNED}"
    assert cmd[cmd.index("--tools") + 1] == "Read,ToolSearch" and "_pinned" not in cmd[2]


def test_a_pinned_file_can_be_shown_in_its_folder_but_other_files_cannot(monkeypatch):
    opened = []
    monkeypatch.setattr(apply.subprocess, "Popen", lambda cmd, **k: opened.append(cmd))
    monkeypatch.setattr(apply, "copy_text", lambda text: True)
    i = pinned.pin_own("Mine", "", filename="cv.pdf", content=b"%PDF-1.4")
    apply.reveal(pinned.local_file(pinned.get(i)))
    assert len(opened) == 1
    other = paths.RESUMES / "x.pdf"
    other.write_bytes(b"%PDF-1.4")
    with pytest.raises(apply.ApplyError):
        apply.reveal(other)
    assert len(opened) == 1
