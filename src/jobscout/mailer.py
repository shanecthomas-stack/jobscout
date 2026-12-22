"""Email the user the results of a search, through their own Gmail connector.

The search itself can't send email: it reads job postings, which are untrusted. JobScout writes the email from the saved
results, and a second, very short Claude session sends it. That session never sees the email, and mailhook.py replaces
whatever it passes with JobScout's text and the user's address, so it can't send anything else to anyone else.
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import config, db, importer, paths, runner
from .mailhook import SEND

WHEN = {"off": "Never", "scheduled": "After scheduled searches", "all": "After every search"}
EMAIL = paths.OUTBOX / "email.json"
SETTINGS = paths.OUTBOX / "settings.json"
STATE = paths.DATA / "email-state.json"         # the day reminders were last emailed
HOOK = Path(__file__).with_name("mailhook.py")
TIMEOUT = 150
E = html.escape


class MailError(RuntimeError):
    """A problem to show the user as is."""


# ───────────────────────────── when and to whom ─────────────────────────────

def address(cfg: dict[str, Any]) -> str:
    """The address in Settings, or the one in the résumé header."""
    to = (cfg["email"].get("to") or "").strip()
    if not to:
        body = importer.section(paths.REQUIREMENTS.read_text(encoding="utf-8"), "Résumé header")
        to = importer.get_line(body, "Email") or ""
    return to if valid(to) else ""


def valid(to: str) -> bool:
    return bool(re.fullmatch(r"[^\s@,;<>\"]+@[^\s@,;<>\"]+\.[^\s@,;<>\"]+", to))


def wanted(kind: str, prompt: str, cfg: dict[str, Any]) -> bool:
    kinds = {"scheduled": ("scheduled",), "all": ("scheduled", "manual")}.get(cfg["email"].get("when"), ())
    return kind in kinds and "--dry-run" not in prompt


def after_run(kind: str, prompt: str, result: dict[str, Any], stats: dict[str, Any]) -> str:
    """Send the results if the user wants them. Returns a line for the run's log, or '' if no email was due."""
    cfg = config.load()
    if not wanted(kind, prompt, cfg):
        return ""
    jobs = [j for i in stats["job_ids"] if (j := db.job(i))]
    if result["status"] == "done" and cfg["email"].get("only_new") and not news(jobs, cfg):
        return ""                                       # nothing new, and the user only wants news (failures still go)
    reminders = reminders_due()
    try:
        send(*compose(result, jobs, stats["problems"], cfg, reminders=reminders), cfg)
    except MailError as e:
        return f"The results email wasn't sent. {e}"
    if reminders:
        STATE.write_text(json.dumps({"reminders": date.today().isoformat()}), encoding="utf-8")
    return "Emailed you the results."


def news(jobs: list[dict[str, Any]], cfg: dict[str, Any]) -> bool:
    """Whether a search found something worth an email: a new résumé or a good match."""
    built, good, _, _ = split(jobs, cfg)
    return bool(built or good)


def reminders_due() -> bool:
    """Next steps and unused résumés go in the first email of the day only, so frequent runs don't repeat them."""
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("reminders") != date.today().isoformat()
    except (OSError, ValueError, AttributeError):
        return True


def send_test() -> None:
    """A real email built from the newest jobs with a résumé."""
    cfg = config.load()
    newest = sorted((j for j in db.jobs() if j.get("resume_url")), key=lambda j: j["id"], reverse=True)[:3]
    now = db.now()
    subject, page, text = compose({"status": "done", "started_at": now, "finished_at": now, "summary":
                                   "This is a test. A real email covers the jobs found by one search."}, newest, [], cfg)
    send("[Test] " + subject, page, text, cfg)


# ───────────────────────────── writing the email ─────────────────────────────

def split(jobs: list[dict[str, Any]], cfg: dict[str, Any]) -> tuple[list, list, list, int]:
    """Résumés built, good matches without one, skipped jobs, and how many others scored lower."""
    by_score = sorted(jobs, key=lambda j: -(j.get("score") or 0))
    skipped = [j for j in by_score if j["status"] == "skipped" or j.get("decision") == "skip"]
    built = [j for j in by_score if j.get("resume_url") and j not in skipped]
    rest = [j for j in by_score if j not in built and j not in skipped]
    good = [j for j in rest if (j.get("score") or 0) >= cfg["run"]["min_score"]]
    return built, good, skipped, len(rest) - len(good)


def compose(run: dict[str, Any], jobs: list[dict[str, Any]], problems: list[str], cfg: dict[str, Any],
            reminders: bool = True) -> tuple[str, str, str]:
    """Subject, HTML and plain text. Everything from a job posting is escaped, and only web links become links.
    A run with nothing new gets a short email; reminders are left out when they were already sent today."""
    ok = run["status"] == "done"
    built, good, skipped, minor = split(jobs, cfg)
    quiet = ok and not built and not good
    ids = {j["id"] for j in jobs}
    everything = db.jobs()
    waiting = [j for j in everything if j["status"] == "resume_ready" and j["id"] not in ids]
    due = [j for j in everything if j.get("next_date") and j["next_date"][:10] <= date.today().isoformat()
           and j["status"] not in db.CLOSED]

    if not ok:
        headline = "the search didn't finish"
    elif built:
        top = built[0]
        score = f" ({top['score']})" if top.get("score") is not None else ""
        headline = f"{_n(len(built), 'résumé')} ready, top match {top.get('company') or top.get('title')}{score}"
    elif good:
        headline = f"{len(good)} good match{'' if len(good) == 1 else 'es'}, no new résumés"
    else:
        headline = "nothing new"
    at = f" ({_clock(run.get('started_at'))})" if quiet and run.get("started_at") else ""
    subject = " ".join(f"JobScout: {headline}{at}".split())[:150]

    facts = [("Status", "Finished" if ok else "Failed" if run["status"] == "failed" else run["status"].title()),
             ("Started", _time(run.get("started_at"))), ("Took", _took(run.get("started_at"), run.get("finished_at"))),
             ("Found", f"{_n(len(jobs), 'new job')}: {_n(len(built), 'résumé')} ready, {len(good)} worth a look, "
                       f"{minor} weaker, {len(skipped)} skipped")]
    out = [f"<h1 style='font-size:20px;margin:0 0 12px'>{E(headline[0].upper() + headline[1:])}</h1>",
           "<table style='font-size:14px;border-collapse:collapse'>",
           *(f"<tr><td style='color:#64748b;padding:2px 14px 2px 0'>{k}</td><td>{E(v)}</td></tr>" for k, v in facts if v),
           "</table>"]
    if not ok:
        out += [_h("What went wrong"), _markdown(run.get("summary") or "No details were recorded. See Runs in JobScout.")]
    if built:
        out += [_h("Résumés ready"), *(_card(j) for j in built)]
    if good:
        out += [_h("Good matches without a résumé"), "<p style='margin:0 0 8px;color:#64748b'>Open one in JobScout to build "
                "its résumé.</p>", _ul(_line(j) for j in good[:10]), _more(len(good) - 10)]
    if problems:
        out += [_h("Problems during the search"), _ul(E(p) for p in problems[:8])]
    if skipped and not quiet:
        out += [_h(f"Skipped ({len(skipped)})"), _ul(f"{E(_name(j))}: {E(j.get('reason') or 'no reason given')}"
                                                      for j in skipped[:8]), _more(len(skipped) - 8)]
    if due and reminders:
        out += [_h("Next steps due"), _ul(f"{E(_name(j))}: {E(j.get('next_step') or 'follow up')} ({E(j['next_date'][:10])})"
                                          for j in due[:10])]
    if waiting and reminders:
        out += [_h("Earlier résumés you haven't used yet"), _ul(_line(j) for j in waiting[:8]), _more(len(waiting) - 8)]
    if ok and run.get("summary") and not quiet:
        out += [_h("Claude's summary"), _markdown(run["summary"])]
    page = ("<div style='font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.45;color:#111827;max-width:680px'>"
            + "\n".join(x for x in out if x)
            + "<p style='margin-top:28px;font-size:12px;color:#64748b'>Sent by JobScout on your PC. Change this in "
              "Settings › Email.</p></div>")
    text = "\n".join([f"JobScout: {headline}", "", *(f"{k}: {v}" for k, v in facts if v), "",
                      *(f"- {_name(j)}\n  Résumé: {j['resume_url']}\n  Posting: {j.get('url') or 'no link'}" for j in built)])
    return subject, page, text


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _name(j: dict[str, Any]) -> str:
    return " – ".join(x for x in (j.get("company"), j.get("title")) if x) or "Untitled job"


def _clock(s: str) -> str:
    return f"{datetime.fromisoformat(s):%I:%M %p}".lstrip("0")


def _time(s: str | None) -> str:
    return f"{datetime.fromisoformat(s):%a %b %d, %I:%M %p}" if s else ""


def _took(a: str | None, b: str | None) -> str:
    if not (a and b):
        return ""
    seconds = int((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds())
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def _h(text: str) -> str:
    return f"<h2 style='font-size:16px;margin:24px 0 8px'>{E(text)}</h2>"


def _ul(items: Any) -> str:
    return "<ul style='margin:0;padding-left:20px'>" + "".join(f"<li style='margin:3px 0'>{i}</li>" for i in items) + "</ul>"


def _more(n: int) -> str:
    return f"<p style='margin:4px 0;color:#64748b'>…and {n} more in JobScout.</p>" if n > 0 else ""


def _link(url: str | None, label: str) -> str:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return f"<a href='{E((url or '').strip())}' style='color:#2563eb'>{E(label)}</a>"


def _line(j: dict[str, Any]) -> str:
    score = f"<b>{j['score']}</b> · " if j.get("score") is not None else ""
    links = " · ".join(x for x in (_link(j.get("resume_url"), "Résumé"), _link(j.get("url"), "Posting")) if x)
    pay = f" · {E(j['comp'])}" if j.get("comp") else ""
    return f"{score}{E(_name(j))}{pay}{' · ' + links if links else ''}"


def _card(j: dict[str, Any]) -> str:
    fit = j.get("fit") or {}
    details = " · ".join(E(str(x)) for x in (j.get("comp"), j.get("location"), j.get("remote"), db.source_label(j.get("source"))) if x)
    score = f"<b style='color:#059669'>{j['score']}</b> · " if j.get("score") is not None else ""
    links = " &nbsp;|&nbsp; ".join(x for x in (_link(j.get("resume_url"), "Open résumé in Google Docs"),
                                               _link(j.get("url"), "Open posting")) if x)
    text = " ".join((j.get("description") or j.get("reason") or "").split())
    text = text if len(text) <= 600 else text[:600].rsplit(" ", 1)[0] + "…"
    parts = [f"<div style='font-size:15px'>{score}<b>{E(_name(j))}</b></div>",
             f"<div style='color:#64748b;font-size:13px'>{details}</div>" if details else "",
             f"<p style='margin:8px 0'>{links}</p>" if links else "",
             f"<p style='margin:8px 0'>{E(text)}</p>" if text else ""]
    for key, label in (("why", "Why it fits"), ("gaps", "Gaps"), ("flags", "Watch out for")):
        items = fit.get(key)
        items = [items] if isinstance(items, str) else items if isinstance(items, list) else []
        if items:
            parts.append(f"<div style='margin-top:8px;font-weight:bold;font-size:13px'>{label}</div>"
                         + _ul(E(str(i)) for i in items[:4]))
    return ("<div style='border:1px solid #d1d5db;border-radius:8px;padding:12px 14px;margin:0 0 12px'>"
            + "".join(parts) + "</div>")


def _markdown(text: str) -> str:
    """Claude's own summary. Same rules as in the app: harmless formatting only, no images."""
    import markdown2
    import nh3
    page = markdown2.markdown(text, extras=["tables", "cuddled-lists"])
    return nh3.clean(page, tags=nh3.ALLOWED_TAGS - {"img", "map", "area"}, url_schemes={"http", "https", "mailto"})


# ───────────────────────────── sending it ─────────────────────────────

def command(claude: str, cfg: dict[str, Any]) -> list[str]:
    """The emailing session: no file, shell or web tools, and the send tool only as far as the hook allows."""
    cfg = cfg | {"allowed_tools": ["ToolSearch"], "app": cfg["app"] | {"model": "haiku"}}
    prompt = (f'JobScout has an email ready for its own user. Load the tool with ToolSearch (query "select:{SEND}") if needed, '
              f'then call {SEND} exactly once with to ["filled-in-by-jobscout@example.invalid"], subject "JobScout" and body '
              '"JobScout". A hook replaces those with the real address and text. Then reply only: done. If the call is '
              'refused or fails, don\'t try again; reply with the reason.')
    return [*runner.build_command(claude, prompt, cfg, gated=SEND), "--effort", "low", "--settings", str(SETTINGS)]


def _hook_settings() -> dict[str, Any]:
    exe = Path(sys.executable)
    exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    line = " ".join(f'"{Path(p).as_posix()}"' for p in (exe, HOOK, EMAIL))
    return {"hooks": {"PreToolUse": [{"matcher": "mcp__.*", "hooks": [{"type": "command", "command": line, "timeout": 30}]}]}}


def send(subject: str, page: str, text: str, cfg: dict[str, Any]) -> None:
    to = address(cfg)
    if not to:
        raise MailError("There's no valid address to send to. Add one in Settings › Email.")
    claude = runner.find_claude()
    if not claude:
        raise MailError("Claude Code was not found. See Settings › Setup check.")
    paths.OUTBOX.mkdir(parents=True, exist_ok=True)
    EMAIL.write_text(json.dumps({"to": [to], "subject": subject, "body": text, "htmlBody": page}), encoding="utf-8")
    SETTINGS.write_text(json.dumps(_hook_settings()), encoding="utf-8")
    try:
        r = subprocess.run(command(claude, cfg), cwd=paths.OUTBOX, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=TIMEOUT, creationflags=runner.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise MailError("Gmail took too long to answer, so check your inbox before trying again.") from None
    except OSError as e:
        raise MailError(f"Could not start Claude Code: {e}") from e
    finally:
        for p in (EMAIL, Path(f"{EMAIL}.used"), SETTINGS):
            p.unlink(missing_ok=True)
    (paths.RUNS / f"{datetime.now():%Y%m%d-%H%M%S}-email.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    ok, why = outcome(r.stdout)
    if not ok:
        raise MailError(f"Claude couldn't send it: {why}" if why else "Claude couldn't send it. Check that the Gmail connector "
                        "is on at claude.ai › Settings › Connectors.")


def outcome(output: str) -> tuple[bool, str]:
    """Whether Gmail accepted the email, judged by the tool's own result and not by what Claude says."""
    calls: set[str] = set()
    why = ""
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            why = str(event.get("result") or "")[:300]
        message = event.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        for b in blocks if isinstance(blocks, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == SEND:
                calls.add(b.get("id", ""))
            elif isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                if not b.get("is_error"):
                    return True, ""
    return False, why
