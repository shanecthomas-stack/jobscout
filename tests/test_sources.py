import json

import pytest

from jobscout import config, runner, sources


def add(cfg, **entry):
    cfg["custom_sources"] = sources.custom(cfg) + [sources.clean(entry, cfg)]
    config.save(cfg)
    return cfg["custom_sources"][-1]


@pytest.mark.parametrize("tool,ok", [
    ("mcp__claude_ai_Dice__search_jobs", True), ("mcp__claude_ai_Dice__get_job_details", True),
    ("mcp__x__getJobPostings", True), ("mcp__x__apply_to_job", False), ("mcp__x__get_and_apply", False),
    ("mcp__x__send_message", False), ("mcp__x__save_job", False), ("mcp__x__jobs", False),
    ("mcp__claude_ai_Gmail__get_thread", False), ("mcp__claude_ai_Upwork__upwork__send_message", False),
    ("Bash", False), ("mcp__x__search jobs", False)])
def test_only_tools_that_read_can_be_added(tool, ok):
    assert sources.addable(tool) is ok


def test_personal_tools_are_allowed_but_not_ticked():
    assert sources.addable("mcp__claude_ai_Indeed__get_resume") and not sources.suggested("mcp__claude_ai_Indeed__get_resume")


def test_sources_are_checked_before_saving():
    cfg = config.load()
    with pytest.raises(sources.SourceError, match="linkedin"):
        sources.clean({"type": "website", "name": "LI", "url": "https://www.linkedin.com/jobs"}, cfg)
    with pytest.raises(sources.SourceError, match="https"):
        sources.clean({"type": "website", "name": "Site", "url": "http://example.com"}, cfg)
    with pytest.raises(sources.SourceError, match="can't be used"):
        sources.clean({"type": "connector", "name": "Dice", "tools": ["mcp__claude_ai_Dice__apply_to_job"]}, cfg)
    with pytest.raises(sources.SourceError, match="same connector"):
        sources.clean({"type": "connector", "name": "Mix", "tools": ["mcp__a__search_jobs", "mcp__b__search_jobs"]}, cfg)
    with pytest.raises(sources.SourceError, match="already"):
        sources.clean({"type": "email", "name": "Upwork", "senders": "a@b.com"}, cfg)
    add(cfg, type="email", name="Ladders", senders="jobs@theladders.com, theladders.com")
    with pytest.raises(sources.SourceError, match="already"):
        sources.clean({"type": "email", "name": "ladders", "senders": "x.com"}, cfg)


def test_a_search_gets_the_sources_and_only_their_reading_tools():
    cfg = config.load()
    add(cfg, type="website", name="Working Nomads", url="https://www.workingnomads.com/jobs", notes="Development only")
    dice = add(cfg, type="connector", name="Dice", tools=["mcp__claude_ai_Dice__search_jobs"])
    off = add(cfg, type="connector", name="Other", tools=["mcp__claude_ai_Other__search_jobs"], enabled=False)
    prompt = runner.scan_prompt(config.load())
    assert "custom:working-nomads" in prompt and "custom:dice" in prompt and "custom:other" not in prompt
    cmd = runner.build_command("claude", prompt, config.load())
    allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
    assert "mcp__claude_ai_Dice__search_jobs" in allowed and "mcp__claude_ai_Other__search_jobs" not in allowed
    other = runner.build_command("claude", "/job-scout --build x.json", config.load())
    assert "mcp__claude_ai_Dice__search_jobs" not in other[other.index("--allowedTools") + 1]     # only for searches
    # A tool slipped into settings.json by hand is still refused.
    cfg = config.load()
    cfg["custom_sources"][1]["tools"].append("mcp__claude_ai_Dice__apply_to_job")
    assert sources.run_tools(cfg, prompt) == ["mcp__claude_ai_Dice__search_jobs"]
    sources.write_file(cfg)
    saved = json.loads(sources.FILE.read_text(encoding="utf-8"))["sources"]
    assert [s["name"] for s in saved] == ["Working Nomads", "Dice", "Other"] and saved[0]["notes"] == "Development only"
    assert dice["id"] == "dice" and off["enabled"] is False


def test_tool_names_come_from_toolsearch_not_from_claudes_reply():
    found = json.dumps({"message": {"content": [{"type": "tool_result", "content": [
        {"type": "tool_reference", "tool_name": "mcp__claude_ai_Dice__search_jobs"},
        {"type": "tool_reference", "tool_name": "mcp__claude_ai_Dice__apply_to_job"},
        {"type": "tool_reference", "tool_name": "mcp__claude_ai_Gmail__send_message"}]}]}})
    said = json.dumps({"type": "result", "result": '[{"name": "mcp__claude_ai_Dice__search_jobs", "description": "Finds '
                       'jobs"}, {"name": "mcp__claude_ai_Dice__made_up", "description": "x"}]'})
    tools = sources.tools_from_output(found + "\n" + said, "Dice")
    assert [(t["name"], t["addable"], t["description"]) for t in tools] == [
        ("mcp__claude_ai_Dice__apply_to_job", False, ""), ("mcp__claude_ai_Dice__search_jobs", True, "Finds jobs")]


def test_built_in_search_terms_live_in_requirements():
    from jobscout import paths
    assert sources.requirement("Upwork search keywords") == ""            # only the template's hint so far
    sources.set_requirement("Upwork search keywords", '"Python API",   "data pipeline"')
    sources.set_requirement("Indeed searches", '"Staff Engineer"')        # changes the template's line
    text = paths.REQUIREMENTS.read_text(encoding="utf-8")
    assert '- Upwork search keywords: "Python API", "data pipeline"' in text
    assert sources.requirement("Indeed searches") == '"Staff Engineer"' and "## Résumé header" in text
    sources.set_requirement("Indeed searches", "")
    assert sources.requirement("Indeed searches") == "" and "- Indeed searches:" in paths.REQUIREMENTS.read_text(encoding="utf-8")
    paths.REQUIREMENTS.write_bytes(paths.REQUIREMENTS.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    sources.set_requirement("Indeed searches", "x")
    data = paths.REQUIREMENTS.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n")                        # Windows line endings kept


def test_trying_a_built_in_source():
    assert sources.try_prompt("indeed").endswith("--sources indeed")
    assert sources.try_prompt("working-nomads").endswith("--sources custom:working-nomads")
