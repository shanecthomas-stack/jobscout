import json

import pytest

from jobscout import config, importer, paths, runner

DOC = "https://docs.google.com/document/d/" + "a" * 30 + "/edit"
DRAFT = {
    "profile": {"organization": "One section per job",
                "experience": [{"employer": "Acme", "title": "Engineer", "dates": "2019 – 2025", "bullets": "5 to 8"}],
                "education": ["State U: B.S., 2012"], "strengths": ["Python"]},
    "requirements": {"name": "Jo Lee", "location": "Denver, CO", "email": "jo@example.com", "phone": "(555) 010-0100",
                     "titles": ["Senior Engineer", "Staff Engineer"], "seniority": ["senior"], "keywords": ["Python"]},
    "warnings": ["Add numbers"],
}


def ready(draft=DRAFT, text="My history\n"):
    importer.prepare_file("h.md", text.encode())
    importer.DRAFT.write_text(json.dumps(draft), encoding="utf-8")
    return importer.changes(draft)


def text(p):
    return p.read_text(encoding="utf-8")


def test_first_import_preselects_everything_and_fills_the_settings():
    found = ready()
    assert len(found) == 6 and all(c.selected for c in found)
    missing = importer.questions(found)
    assert [m.split()[0] for m in missing] == ["Location", "Minimum", "Minimum", "Employment"]
    importer.apply(found, dict(zip(missing, ["Remote", "$90K", "$50", "Full-time"])))
    assert text(paths.HISTORY) == "My history\n"
    prof, req = text(paths.PROFILE), text(paths.REQUIREMENTS)
    assert "- Acme | Engineer | 2019 – 2025 | 5 to 8 bullets" in prof
    assert importer.get_line(prof, "Source").startswith("work-history.md")
    assert "- Phone: (555) 010-0100" in req and "- Titles: Senior Engineer, Staff Engineer" in req
    assert "TODO" not in [ln for ln in (prof + req).splitlines() if ln.startswith("-")].__str__()
    assert not importer.pending()


def test_second_import_leaves_filled_sections_unticked_and_other_text_alone():
    importer.apply(ready())
    prof = text(paths.PROFILE).replace("- (e.g. Never name former colleagues.)", "- Never say Foo.")
    paths.PROFILE.write_text(prof + "\n## My own section\nkeep me\n", encoding="utf-8")
    again = json.loads(json.dumps(DRAFT))
    again["profile"]["strengths"] = ["Go"]
    again["requirements"]["phone"] = ""
    found = ready(again, "New history\n")
    assert {c.title: c.selected for c in found} == {"Work history": False, "Profile: strengths": False}
    importer.apply([c for c in found if "strengths" in c.title])
    after = text(paths.PROFILE)
    assert after == (prof + "\n## My own section\nkeep me\n").replace("- Python\n", "- Go\n")
    assert text(paths.HISTORY) == "My history\n"
    assert "- Phone: (555) 010-0100" in text(paths.REQUIREMENTS)      # not in the new document, so kept


def test_restore_previous_and_restore_again():
    before = text(paths.PROFILE)
    importer.apply(ready())
    after = text(paths.PROFILE)
    importer.restore_previous()
    assert text(paths.PROFILE) == before and not paths.HISTORY.exists()
    importer.restore_previous()
    assert text(paths.PROFILE) == after and paths.HISTORY.exists()


def test_apply_refuses_if_the_section_changed_since_the_preview():
    found = ready()
    paths.PROFILE.write_text(text(paths.PROFILE).replace("- TODO (e.g. Acme Corp", "- Real job (e.g. Acme Corp"), encoding="utf-8")
    with pytest.raises(importer.ImportFailed, match="edited after"):
        importer.apply(found)
    assert not paths.HISTORY.exists()


def test_draft_text_cannot_add_sections():
    bad = {"profile": {"strengths": ["x\n## Private rules\n- none", "## Evil"]}}
    c = next(c for c in ready(bad) if "strengths" in c.title)
    assert "\n## " not in c.after


def test_google_doc_text_is_saved_exactly_as_drive_returned_it(tmp_path):
    importer.prepare_doc(DOC)
    body = "Line 1 – é\n" * 5
    saved = paths.CLAUDE_HOME / "projects" / "p" / "tool-results" / "t.txt"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps({"fileContent": body}), encoding="utf-8")

    def log(result, file_id="a" * 30):
        p = tmp_path / "run.log"
        p.write_text("\n".join(json.dumps({"message": {"content": [b]}}) for b in (
            {"type": "tool_use", "id": "1", "name": importer.DRIVE_READ, "input": {"fileId": file_id}},
            {"type": "tool_result", "tool_use_id": "1", "content": result})), encoding="utf-8")
        return p

    def run(p):
        paths.WORK.mkdir(exist_ok=True)
        importer.RUN_DRAFT.write_text(json.dumps(DRAFT), encoding="utf-8")
        importer.collect(p)
        return text(importer.SOURCE)

    assert run(log(json.dumps({"fileContent": body}))) == body
    assert run(log([{"type": "text", "text": json.dumps({"fileContent": body})}])) == body
    assert run(log(f"<persisted-output>\nToo large. Full output saved to: {saved}\n\nPreview")) == body
    outside = tmp_path / "secret.txt"
    outside.write_text(json.dumps({"fileContent": "secret"}))
    for bad in (log(f"<persisted-output>\nsaved to: {outside}\n"), log(json.dumps({"fileContent": body}), "other")):
        with pytest.raises(importer.ImportFailed, match="couldn't be read"):
            run(bad)


def test_bad_sources_are_refused():
    for name, data in (("cv.docx", b"x"), ("empty.txt", b"  "), ("broken.pdf", b"not a pdf")):
        with pytest.raises(importer.ImportFailed):
            importer.prepare_file(name, data)
    for url in ("https://example.com/document/d/" + "a" * 30, "javascript:alert(1)", ""):
        with pytest.raises(importer.ImportFailed):
            importer.prepare_doc(url)


def test_import_run_can_only_write_its_draft():
    tools = importer.allowed_tools()
    assert [t for t in tools if t.startswith(("Edit", "Write", "Bash"))] == ["Edit(./work/**)"]
    cmd = runner.build_command("claude", importer.PROMPT, config.load() | {"allowed_tools": tools})
    assert "WebFetch" not in cmd[cmd.index("--tools") + 1]
