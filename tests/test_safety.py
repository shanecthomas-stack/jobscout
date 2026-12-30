import os
import sys
"""Job postings are untrusted: these tests pin down what they, and a background run, can't do."""
import json

import pytest

from jobscout import config, paths, runner, safe, ui


def arg(cmd, flag):
    return cmd[cmd.index(flag) + 1].split(",")


def test_background_run_has_no_shell_and_cannot_send():
    cmd = runner.build_command("claude", "/job-scout", config.load())
    assert not {"Bash", "PowerShell", "Monitor"} & set(arg(cmd, "--tools"))
    assert not [t for t in arg(cmd, "--allowedTools") if t.startswith(("Bash", "PowerShell"))]
    assert "mcp__claude_ai_Gmail__send_message" in arg(cmd, "--disallowedTools")


def test_background_run_can_only_write_to_listed_data_paths():
    allowed = config.load()["allowed_tools"]
    assert "Write" not in allowed and "Edit" not in allowed
    writable = [t for t in allowed if t.startswith(("Edit", "Write"))]
    assert writable and all(t.startswith("Edit(./") for t in writable)
    assert not [t for t in writable if "settings" in t or "profile" in t or "requirements" in t]


def test_old_settings_lose_retired_tools_but_keep_additions():
    paths.SETTINGS.write_text(json.dumps({"run": {"max": 9}, "allowed_tools": ["Write", "Bash(python:*)", "mcp__mine__x"]}))
    cfg = config.load()
    assert cfg["run"]["max"] == 9
    assert cfg["allowed_tools"] == config.DEFAULT_TOOLS + ["mcp__mine__x"]


def test_tools_the_user_adds_after_the_upgrade_are_kept():
    cfg = config.load()
    cfg["allowed_tools"] = cfg["allowed_tools"] + ["Bash(python:*)"]
    config.save(cfg)
    assert "Bash" in arg(runner.build_command("claude", "x", config.load()), "--tools")


@pytest.mark.parametrize("text", [
    "<script>alert(1)</script>hi",
    '<img src="https://evil.example/p.png" onerror="alert(1)"> hi',
    "[hi](javascript:alert(1))",
    '<a href="javascript:alert(1)" onclick="alert(1)">hi</a>',
    '<iframe src="https://evil.example"></iframe>hi',
])
def test_posting_html_is_sanitized(text):
    out = safe.clean_markdown(text).lower()
    assert "hi" in out
    assert not [bad for bad in ("<script", "<img", "<iframe", "onerror", "onclick", "javascript:") if bad in out]


def test_normal_markdown_still_renders():
    out = safe.clean_markdown("**Pay**\n\n- one\n- [site](https://example.com)")
    assert "<strong>Pay</strong>" in out and "<li>one</li>" in out and 'href="https://example.com"' in out


def test_a_list_right_under_a_line_of_text_is_still_a_list():
    out = safe.clean_markdown("**Gaps**\n- one\n- two\n\nNext:\n1. first\n2. second")
    assert out.count("<li>") == 4 and "<ul>" in out and "<ol>" in out
    assert "- keep" in safe.clean_markdown("```\nx\n- keep\n```")


@pytest.mark.parametrize("url, ok", [("https://example.com/job", True), (" http://example.com ", True),
                                     ("javascript:alert(1)", False), ("file:///C:/x", False), ("", False)])
def test_only_web_links_open(url, ok):
    assert safe.is_web_link(url) is ok


@pytest.mark.parametrize("browser", [True, False])
def test_app_listens_on_this_pc_only(monkeypatch, browser):
    seen = {}
    monkeypatch.setattr(ui.ui, "run", lambda **kw: seen.update(kw))
    ui.launch(browser=browser)
    assert seen["host"] == "127.0.0.1"


@pytest.mark.skipif(os.name != "nt", reason="Windows registry")
@pytest.mark.parametrize("command,expected", [
    ('"{exe}" --single-argument %1', ["--single-argument", "https://x.com/a%20b?c=1&d=%22"]),
    ('"{exe}" -osint -url "%1"', ["-osint", "-url", "https://x.com/a%20b?c=1&d=%22"]),
    ('"C:\\gone\\browser.exe" %1', None),
    ('"{exe}"', None),
])
def test_links_start_the_default_browser_directly(monkeypatch, command, expected):
    import winreg
    monkeypatch.setattr(winreg, "QueryValueEx", lambda k, n: ("SomeBrowser", 1))
    monkeypatch.setattr(winreg, "QueryValue", lambda root, key: command.replace("{exe}", sys.executable))
    got = safe.browser_command('https://x.com/a b?c=1&d="')
    assert got == ([sys.executable, *expected] if expected else None)


def test_links_in_postings_open_outside_the_app():
    assert 'target="_blank"' in safe.clean_markdown("[x](https://example.com)")
