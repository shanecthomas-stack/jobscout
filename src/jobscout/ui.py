"""The JobScout app window."""
from __future__ import annotations

import difflib
import html
import json
import os
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, quote

from nicegui import app, run as background, ui

from . import apply, board as lists, build_queue, chat, chat_ui, config, db, importer, ingest, letters, mailer, paths, pinned, runner, safe, schedule, sources, system, theme

E = html.escape
NAV = [("dashboard", "space_dashboard", "Dashboard", "/"), ("board", "view_kanban", "Pipeline", "/board"),
       ("jobs", "table_rows", "All jobs", "/jobs"), ("resumes", "description", "Résumés", "/resumes"),
       ("runs", "bolt", "Runs", "/runs"),
       ("settings", "tune", "Settings", "/settings")]
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]


# ───────────────────────────── helpers ─────────────────────────────

def resume_src(html_path: str) -> str:
    if not html_path:
        return ""
    p = Path(html_path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(paths.RESUMES.resolve())
        except ValueError:
            return ""
    else:
        p = Path(*[x for x in p.parts if x != "resumes"]) if p.parts and p.parts[0] == "resumes" else p
    return "/resume-files/" + quote(p.as_posix())


def resume_file(html_path: str) -> Path | None:
    """The local résumé file, if it exists, is inside the résumé folder and is a document type."""
    if not html_path:
        return None
    p = (paths.DATA / html_path).resolve()
    ok = p.is_relative_to(paths.RESUMES.resolve()) and p.suffix.lower() in ingest.RESUME_TYPES and p.is_file()
    return p if ok else None


def open_path(p: Path | str) -> None:
    if os.name == "nt":
        os.startfile(str(p))  # noqa: S606 - opening a local folder/file the user asked for
    else:
        subprocess.Popen(["xdg-open", str(p)])


def fmt_date(s: str | None) -> str:
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s)
        return d.strftime("%b %d, %Y") if len(s) <= 10 else d.strftime("%b %d, %I:%M %p")
    except ValueError:
        return s


def short_date(s: str) -> str:
    """'Dec 28', with the year only when it isn't this one."""
    return fmt_date(s[:10]).removesuffix(f", {date.today().year}")


SOURCE_COLOR = {"linkedin": "#3b82f6", "upwork": "#22c55e", "indeed": "#f59e0b", "manual": "#a78bfa"}


def chips(job: dict[str, Any], moved: bool = False) -> str:
    """A job's tags. moved adds when it reached its current list, for lists sorted by that."""
    out = []
    if job.get("build_state"):
        style, label = {"building": ("busy", "Building résumé…"), "queued": ("acc", "Résumé queued"),
                        "paused": ("warn", "Résumé on hold")}.get(job["build_state"], ("bad", "Résumé build failed"))
        out.append(f'<span class="chip {style}" title="{E(job.get("build_error") or "")}">{label}</span>')
    if job.get("source"):
        color = SOURCE_COLOR.get(job["source"].lower(), "#94a3b8")
        out.append(f'<span class="chip src"><i style="background:{color}"></i>{E(db.source_label(job["source"]))}</span>')
    if job.get("remote"):
        out.append(f'<span class="chip acc">{E(job["remote"])}</span>')
    if job.get("comp"):
        out.append(f'<span class="chip ok">{E(job["comp"][:28])}</span>')
    flags = job.get("fit", {}).get("flags") or []
    if any("partial" in f.lower() for f in flags):
        out.append('<span class="chip warn">partial info</span>')
    when = (job.get("next_date") or "")[:10]
    if when and job.get("status") not in db.CLOSED:
        due = when <= date.today().isoformat()
        tip = E(job.get("next_step") or "Follow up")
        out.append(f'<span class="chip{" due" if due else ""}" title="{tip}">{"⏰ due" if due else "⏰"} '
                   f'{E(fmt_date(when))}</span>')
    if job.get("first_seen"):
        out.append(f'<span class="chip">found {E(short_date(job["first_seen"]))}</span>')
    if job.get("applied_at"):
        out.append(f'<span class="chip">applied {E(short_date(job["applied_at"]))}</span>')
    if moved and job.get("stage_at"):
        out.append(f'<span class="chip">moved here {E(short_date(job["stage_at"]))}</span>')
    if job.get("resume_count"):
        out.append(f'<span class="chip">📄 v{job["resume_count"]}</span>')
    if job.get("application", {}).get("sent_version"):
        extra = " + letter" if job["application"].get("sent_letter") else ""
        out.append(f'<span class="chip ok">sent v{job["application"]["sent_version"]}{extra}</span>')
    elif job.get("application", {}).get("sent_letter"):
        out.append('<span class="chip ok">sent letter</span>')
    return " ".join(out)


# ───────────────────────────── page frame ─────────────────────────────

def frame(active: str, title: str, subtitle: str = "") -> ui.column:
    safe.catch_links()
    theme.apply()
    with ui.left_drawer(value=True, fixed=True).props("width=232 bordered=false").classes("rail q-pa-none"):
        with ui.row().classes("items-center gap-3 q-px-md q-pt-lg q-pb-md no-wrap"):
            ui.html('<div class="logo-mark"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" '
                    'stroke-width="2.4" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'
                    '</svg></div>')
            with ui.column().classes("gap-0"):
                ui.label("JobScout").classes("h-title text-lg")
                ui.label("AI job search cockpit").classes("muted text-xs")
        ui.element("div").classes("q-mt-sm")
        for key, icon, label, href in NAV:
            count = '<span class="nav-count" style="display:none"></span>' if key == "board" else ""
            ui.html(f'<a class="nav-item {"active" if key == active else ""}" href="{href}">'
                    f'<span class="material-icons" style="font-size:20px">{icon}</span>{label}{count}</a>')
        unseen_badge()
        ui.space()
        run_badge()
    container = ui.column().classes("w-full q-px-xl q-py-lg gap-5").style("box-sizing:border-box")
    with container:
        with ui.row().classes("w-full items-end no-wrap"):
            with ui.column().classes("gap-0"):
                ui.label(title).classes("h-title text-3xl")
                if subtitle:
                    ui.label(subtitle).classes("muted")
            ui.space()
            run_buttons()
    chat_ui.panel(title, open_job)
    return container


def unseen_badge() -> None:
    """The number next to Pipeline: jobs the user hasn't opened. Checked every few seconds, so it follows runs and clicks."""
    last = {"n": -1}

    def update() -> None:
        n = db.unseen_count()
        if n != last["n"]:
            last["n"] = n
            text = "99+" if n > 99 else str(n)
            ui.run_javascript(f"""document.querySelectorAll('.nav-count').forEach(e => {{
                e.textContent = '{text}'; e.style.display = {'""' if n else '"none"'};
                e.title = '{n} new job{"" if n == 1 else "s"} you haven\\'t opened'; }})""")
    ui.timer(3, update)
    ui.timer(0.3, update, once=True)


@ui.refreshable
def run_badge() -> None:
    run = runner.current()
    with ui.element("div").classes("q-ma-md q-pa-md glass").style("border-radius:14px;width:calc(100% - 32px)"):
        if run and run.active:
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.html('<div class="pulse"></div>')
                ui.label("Claude is working…").classes("text-sm text-weight-medium")
            ui.label(run.lines[-1][1][:70] if run.lines else "Starting").classes("muted text-xs q-mt-xs ellipsis-2-lines")
            waiting = sum(q["state"] == "queued" for q in build_queue.items())
            if waiting:
                ui.label(f"{waiting} more résumé{'s' if waiting > 1 else ''} waiting").classes("muted text-xs")
            ui.link("Watch live →", "/runs").classes("text-xs text-primary")
        else:
            last = db.runs(1)
            ui.label("Last run").classes("muted text-xs text-uppercase")
            if last:
                r = last[0]
                color = {"done": "positive", "failed": "negative"}.get(r["status"], "grey")
                with ui.row().classes("items-center gap-2"):
                    ui.icon("circle", size="9px", color=color)
                    ui.label(fmt_date(r["started_at"])).classes("text-sm")
            else:
                ui.label("No runs yet").classes("text-sm")
            nxt = next_scheduled()
            if nxt:
                ui.label(f"Next: {nxt:%a} {schedule.nice(nxt.hour * 60 + nxt.minute)}").classes("muted text-xs q-mt-xs")


def next_scheduled() -> datetime | None:
    """The next scheduled search, from the saved schedule (asking Windows takes a second or two)."""
    s = config.load()["schedule"]
    try:
        return (schedule.upcoming(s, count=1) or [None])[0] if s["enabled"] else None
    except schedule.ScheduleError:
        return None


def run_buttons() -> None:
    def go(dry: bool = False) -> None:
        r = runner.start("manual", runner.scan_prompt(config.load(), dry_run=dry))
        if r is None:
            ui.notify("A run is already in progress.", type="warning")
        else:
            ui.navigate.to("/runs")
    with ui.row().classes("gap-2"):
        chat_ui.open_button()
        ui.button("Add job", icon="add", on_click=lambda: add_job_dialog()).props("flat").classes("ghost-btn")
        ui.button("Find jobs now", icon="travel_explore", on_click=lambda: go()).classes("grad-btn")


def page_timer(refreshers: list[Callable[[], None]]) -> None:
    """Refresh live bits while a run is going, and the page when it finishes or the résumé queue changes."""
    ui.context.client.page_refreshers = refreshers
    state = {"was_active": False, "queue": build_queue.changes}

    def tick() -> None:
        run = runner.current()
        active = bool(run and run.active)
        if active or state["was_active"]:
            run_badge.refresh()
        finished = state["was_active"] and not active
        if finished or state["queue"] != build_queue.changes:
            for f in refreshers:
                f()
        state.update(was_active=active, queue=build_queue.changes)
    ui.timer(1.5, tick)


def refresh_page() -> None:
    """Redraw the current page's job lists (after adding a job, for example)."""
    for f in getattr(ui.context.client, "page_refreshers", []):
        f()


def top_dialog() -> ui.dialog:
    """A dialog attached to the page itself. One created inside another dialog disappears when that one closes."""
    with ui.context.client.content:
        return ui.dialog().props("allow-focus-outside")          # so the user can still type to Claude


# ───────────────────────────── job detail panel ─────────────────────────────

def open_job(job_id: int, on_change: Callable[[], None] | None = None) -> None:
    job = db.job(job_id)
    if not job:
        return
    changed = {"v": db.mark_opened(job_id)}       # so the board drops its highlight
    versions = db.resumes(job_id)
    sel: dict[str, Any] = {"v": versions[0] if versions else None}      # the version the Résumé tab shows

    def mark() -> None:
        changed["v"] = True

    def closed() -> None:
        chat_ui.viewing(before)
        if changed["v"] and on_change:
            on_change()
        dlg.delete()

    before = getattr(ui.context.client, "viewing_job", None)
    chat_ui.viewing(job_id)
    with top_dialog().props("position=right full-height") as dlg, ui.card().classes("detail q-pa-none"):
        dlg.on("hide", lambda: closed())
        with ui.column().classes("w-full q-pa-lg gap-3"):
            with ui.row().classes("w-full items-start no-wrap gap-4"):
                theme.ring(job.get("score"), large=True)
                with ui.column().classes("gap-0 col"):
                    ui.label(job.get("company") or "").classes("muted text-sm text-weight-bold text-uppercase")
                    ui.label(job.get("title") or "").classes("h-title text-2xl")
                    ui.html(f'<div class="q-mt-xs" style="display:flex;gap:6px;flex-wrap:wrap">'
                            f'<span class="chip">{E(job.get("location") or "Location unknown")}</span>'
                            f'{chips(job)}</div>')
                with ui.column().classes("items-end gap-2"):
                    ui.button(icon="close", on_click=dlg.close).props("flat round dense")
                    st = ui.select({s: l for s, l, _ in db.STATUSES}, value=job["status"], label="Status") \
                        .props("outlined dense options-dense").classes("w-44")

                    def status_changed(e) -> None:
                        db.set_status(job_id, e.value)
                        mark()
                        timeline.refresh()
                        moved(job_id, e.value, reopen)
                    st.on_value_change(status_changed)
            def reopen() -> None:
                mark()
                dlg.close()
                open_job(job_id, on_change)

            def show_resume() -> None:
                tabs.set_value(t_res)
                resume_tab.refresh()

            with ui.row().classes("gap-2"):
                ui.button("Apply", icon="send", on_click=lambda: apply_dialog(job_id, reopen)).classes("grad-btn")
                if job.get("url"):
                    ui.button("Open posting", icon="open_in_new",
                              on_click=lambda: safe.open_link(job["url"])).props("flat").classes("ghost-btn")
                resume_menu(job, sel, reopen, show_resume)
                chat_ui.open_button()

            with ui.tabs().classes("w-full").props("align=left inline-label no-caps active-color=white indicator-color=primary") as tabs:
                t_over = ui.tab("Overview", icon="insights")
                t_res = ui.tab("Résumé", icon="description")
                t_notes = ui.tab("Notes", icon="edit_note")
                t_time = ui.tab("Timeline", icon="timeline")
            with ui.tab_panels(tabs, value=t_over).classes("w-full bg-transparent").props("animated"):
                with ui.tab_panel(t_over).classes("q-pa-none"):
                    overview(job)
                with ui.tab_panel(t_res).classes("q-pa-none"):
                    @ui.refreshable
                    def resume_tab() -> None:
                        resume_panel(job, sel)
                    resume_tab()
                with ui.tab_panel(t_notes).classes("q-pa-none"):
                    notes_panel(job, mark)
                with ui.tab_panel(t_time).classes("q-pa-none"):
                    @ui.refreshable
                    def timeline() -> None:
                        timeline_panel(job_id)
                    timeline()
    dlg.open()


def moved(job_id: int, status: str, on_done: Callable[[], None]) -> None:
    """Confirm a status change. For Applied, say what was recorded as sent, and offer Apply if nothing was."""
    if status != "applied":
        ui.notify(f"Moved to {db.LABEL[status]}", type="positive", position="bottom")
        return
    job = db.job(job_id)
    sent = db.sent_summary(job["application"]) if job else ""
    if sent:
        ui.notify(f"Moved to Applied. Recorded {sent} as sent.", type="positive", position="bottom")
        return
    with top_dialog().props("seamless position=bottom") as bar, \
            ui.card().classes("glass q-pa-md").style("min-width:min(560px,92vw)"):
        with ui.row().classes("items-center no-wrap gap-3 w-full"):
            ui.icon("info", color="warning", size="22px")
            ui.label("Moved to Applied. Nothing was recorded as sent. To keep a record, open Apply and save the résumé "
                     "you used.").classes("col text-sm")
            ui.button("Apply", icon="send", on_click=lambda: (bar.close(), apply_dialog(job_id, on_done))) \
                .props("flat dense").classes("ghost-btn")
            ui.button(icon="close", on_click=bar.close).props("flat round dense")
    bar.open()
    ui.timer(12, bar.close, once=True)


def bullet_block(title: str, items: list[str], icon: str, color: str) -> None:
    if not items:
        return
    with ui.card().classes("glass w-full q-pa-md"):
        with ui.row().classes("items-center gap-2"):
            ui.icon(icon, color=color, size="18px")
            ui.label(title).classes("section-h q-ma-none")
        ui.html('<ul class="bul q-my-xs q-pl-md">' + "".join(f"<li>{E(i)}</li>" for i in items) + "</ul>")


def overview(job: dict[str, Any]) -> None:
    fit = job.get("fit") or {}
    with ui.column().classes("w-full gap-3"):
        if job.get("reason"):
            with ui.card().classes("glass w-full q-pa-md"):
                ui.label("Decision").classes("section-h")
                ui.label(f"{(job.get('decision') or '').replace('_', ' ').title()}: {job['reason']}")
        with ui.row().classes("w-full gap-3 no-wrap items-stretch"):
            with ui.column().classes("col gap-3"):
                bullet_block("Why it fits", fit.get("why", []), "verified", "positive")
                bullet_block("Talking points", fit.get("talking_points") or fit.get("talk", []), "record_voice_over", "info")
            with ui.column().classes("col gap-3"):
                bullet_block("Gaps to address", fit.get("gaps", []), "report", "warning")
                bullet_block("Flags", fit.get("flags", []), "flag", "negative")
        if not any(fit.values()) if fit else True:
            ui.label("No analysis yet. Build a résumé to have Claude score this job and fill this in.").classes("muted")
        if job.get("description"):
            with ui.expansion("Posting details", icon="article").classes("glass w-full"):
                safe.SafeMarkdown(job["description"]).classes("q-pa-sm")
        with ui.row().classes("muted text-xs gap-4"):
            ui.label(f"First seen {fmt_date(job.get('first_seen'))}")
            ui.label(f"Key: {job['key']}")


def resume_menu(job: dict[str, Any], sel: dict[str, Any], reopen: Callable[[], None], show: Callable[[], None]) -> None:
    """One button for everything to do with this job's résumé. Acts on the version the Résumé tab shows."""
    busy = {"on": False}

    async def update() -> None:
        v = sel["v"]
        if busy["on"]:
            return
        busy["on"] = True
        note = ui.notification(f"Getting v{v['version']} from Google Docs… about 20 seconds.", spinner=True, timeout=None)
        try:
            await background.io_bound(apply.prepare, job["id"], v["version"])
            with button:    # the menu item that started this may be gone by now
                note.dismiss()
                ui.notify("Updated from Google Docs. The preview and the Apply file now match the Doc.", type="positive")
                show()
        except apply.ApplyError as e:
            with button:
                note.dismiss()
                ui.notify(str(e), type="warning", multi_line=True)
        finally:
            busy["on"] = False

    def item(icon: str, label: str, caption: str, action: Callable[[], Any]) -> None:
        with ui.item(on_click=action).props("clickable").style("min-width:320px"):
            with ui.item_section().props("avatar"):
                ui.icon(icon, size="20px")
            with ui.item_section():
                ui.item_label(label)
                ui.item_label(caption).props("caption").classes("muted")

    def done() -> None:
        """Show the new version, unless the user has closed this job meanwhile."""
        refresh_page() if button.is_deleted else reopen()

    @ui.refreshable
    def entries() -> None:
        with ui.list().classes("q-py-xs"):
            v = sel["v"]
            if v:
                n = f"v{v['version']}"
                link = v.get("drive_url") or ""
                docs = link.startswith("https://docs.google.com/document/")
                file = resume_file(v.get("html_path") or "")
                if link:
                    item("open_in_new", "Open in Google Docs" if docs else "Open link",
                         f"{n}, to read or edit it" if docs else n, lambda: safe.open_link(link))
                elif file:
                    item("description", "Open file", f"{n}, in its own program", lambda: open_path(file))
                if docs:
                    item("sync", "Update from Google Docs", f"{n}: get your edits for the preview and Apply", update)
                ui.separator()
            item("auto_awesome", "Rebuild with Claude" if v else "Build with Claude",
                 "A new version, starting from your Google Doc" if v else "Tailored to this job from your master history",
                 lambda: build_dialog(job))
            item("attach_file", "Add my own résumé", "A file or link you already have", lambda: attach_dialog(job, reopen))
            ui.separator()
            item("bookmark", "Use a pinned résumé", "As it is, or tailored to this job", lambda: use_pinned_dialog(job, done))
            if v:
                item("push_pin", "Pin for reuse", f"Keep a copy of v{v['version']} for other jobs", lambda: pin_dialog(job, v))

    with ui.button("Résumé", icon="description").props("flat icon-right=expand_more").classes("ghost-btn") as button:
        with ui.menu().props("auto-close anchor='bottom left' self='top left'").classes("glass") as menu:
            entries()
        menu.on("before-show", entries.refresh)     # follow the version picked in the Résumé tab


def preview_frame(file: Path | None, src: str) -> bool:
    """Show a local résumé file. Returns False if it's a type the browser can't show."""
    kind = file.suffix.lower() if file else ""
    if kind == ".pdf":      # the browser's own PDF viewer doesn't work inside a sandboxed frame
        ui.html(f'<iframe class="preview-frame q-mt-sm" src="{E(src)}"></iframe>').classes("w-full")
    elif kind in (".html", ".htm", ".txt"):
        ui.html(f'<iframe sandbox class="preview-frame q-mt-sm" src="{E(src)}"></iframe>').classes("w-full")
    else:
        return False
    return True


def resume_panel(job: dict[str, Any], sel: dict[str, Any]) -> None:
    versions = db.resumes(job["id"])
    if not versions:
        with ui.column().classes("w-full items-center q-pa-xl gap-2"):
            ui.icon("description", size="48px").classes("muted")
            ui.label("No résumé for this job yet.").classes("text-lg")
            ui.label("Use the Résumé button to build one with Claude or add one you already have.").classes("muted")
        return

    @ui.refreshable
    def pane() -> None:
        v = sel["v"]
        with ui.row().classes("w-full items-center gap-2"):
            ui.label(f"Version {v['version']}").classes("text-weight-bold")
            ui.label(fmt_date(v["created_at"])).classes("muted text-sm")
            if v.get("instructions"):
                ui.html(f'<span class="chip acc">“{E(v["instructions"][:80])}”</span>')
        file = resume_file(v.get("html_path") or "")
        src = resume_src(v.get("html_path") or "")
        from_docs = apply.docs_preview(job["id"], v["version"])
        if from_docs.is_file():
            file = from_docs
            src = resume_src(str(from_docs)) + f"?t={int(from_docs.stat().st_mtime)}"
            when = datetime.fromtimestamp(from_docs.stat().st_mtime).isoformat(timespec="minutes")
            ui.label(f"From Google Docs, {fmt_date(when)}. Use Résumé › Update from Google Docs after editing the Doc.") \
                .classes("muted text-sm")
        elif (v.get("drive_url") or "").startswith("https://docs.google.com/document/") and file:
            ui.label("This is the version Claude wrote. To see edits you made in Google Docs, use Résumé › Update from "
                     "Google Docs.").classes("muted text-sm")
        kind = file.suffix.lower() if file else ""
        if not preview_frame(file, src):
            with ui.card().classes("glass w-full q-pa-lg q-mt-sm items-center"):
                ui.label(f"No preview for {kind[1:].upper()} files. Use Résumé › Open file to see it." if file
                         else "No local preview for this version.").classes("muted")
                if v.get("drive_url"):
                    ui.button("Open link", on_click=lambda: safe.open_link(v["drive_url"])) \
                        .classes("grad-btn")

    if not sel["v"] or sel["v"]["version"] not in {x["version"] for x in versions}:
        sel["v"] = versions[0]
    if len(versions) > 1:
        ui.select({v["version"]: f"v{v['version']} · {fmt_date(v['created_at'])}" for v in versions},
                  value=sel["v"]["version"], label="Version",
                  on_change=lambda e: (sel.update(v=next(x for x in versions if x["version"] == e.value)), pane.refresh())) \
            .props("outlined dense").classes("w-60 q-mb-sm")
    pane()


def notes_panel(job: dict[str, Any], mark: Callable[[], None]) -> None:
    with ui.row().classes("w-full gap-3 no-wrap"):
        nxt = ui.input("Next step", value=job.get("next_step") or "", placeholder="e.g. Follow up with recruiter") \
            .props("outlined dense").classes("col")
        with ui.input("Due", value=job.get("next_date") or "").props("outlined dense").classes("w-44") as due:
            with ui.menu().props("no-parent-event") as menu:
                with ui.date().bind_value(due).props("dark"):
                    with ui.row().classes("justify-end"):
                        ui.button("Close", on_click=menu.close).props("flat")
            with due.add_slot("append"):
                ui.icon("event").on("click", menu.open).classes("cursor-pointer")
    with ui.row().classes("w-full gap-3 no-wrap q-mt-sm"):
        editor = ui.textarea("Notes (Markdown)", value=job.get("notes") or "",
                             placeholder="Recruiter name, interview prep, salary talk, follow-ups…") \
            .props("outlined autogrow input-style='min-height:340px'").classes("col")
        with ui.card().classes("glass col q-pa-md"):
            ui.label("Preview").classes("section-h")
            preview = safe.SafeMarkdown(job.get("notes") or "_Nothing yet._")
    saved = ui.label("").classes("muted text-xs")

    def save() -> None:
        db.update_fields(job["id"], notes=editor.value or "", next_step=nxt.value or "", next_date=due.value or "")
        preview.set_content(editor.value or "_Nothing yet._")
        saved.text = f"Saved {datetime.now():%I:%M:%S %p}"
        mark()
    for el in (editor, nxt, due):
        el.on("blur", save)
    due.on_value_change(lambda _: save())
    editor.on_value_change(lambda e: preview.set_content(e.value or "_Nothing yet._"))


def timeline_panel(job_id: int) -> None:
    evs = db.events(job_id)
    with ui.column().classes("w-full gap-0 q-pt-sm"):
        for e in evs:
            color = db.COLOR.get(e.get("to_status") or "", "#7c5cff")
            with ui.row().classes("no-wrap gap-3 q-py-sm items-start"):
                ui.html(f'<div class="timeline-dot" style="background:{color};box-shadow:0 0 10px {color}"></div>')
                with ui.column().classes("gap-0"):
                    if e["kind"] == "status" and e.get("from_status"):
                        txt = f"{db.LABEL.get(e['from_status'], e['from_status'])} → {db.LABEL.get(e['to_status'], e['to_status'])}"
                    else:
                        txt = e.get("text") or e["kind"]
                    ui.label(txt).classes("text-weight-medium")
                    sub = fmt_date(e["at"]) + (f" · {e['text']}" if e["kind"] == "status" and e.get("text") else "")
                    ui.label(sub).classes("muted text-xs")
        if not evs:
            ui.label("No history yet.").classes("muted")


def build_dialog(job: dict[str, Any], base: dict[str, Any] | None = None) -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:620px;max-width:90vw"):
        ui.label("Build a tailored résumé").classes("h-title text-xl")
        ui.label(f"{job.get('company')} – {job.get('title')}").classes("muted")
        if base:
            ui.html(f'<span class="chip acc">Starting from “{E(base["name"])}”</span>')
        desc = ui.textarea("Job description (optional)", value=job.get("description") or "",
                           placeholder="Paste the posting text if Claude can't reach it (e.g. LinkedIn jobs).") \
            .props("outlined autogrow input-style='max-height:220px'").classes("w-full q-mt-md")
        notes = ui.textarea("Instructions for Claude", placeholder="e.g. Lead with the Postgres migration, keep it to one "
                            "page, emphasize team leadership…").props("outlined autogrow").classes("w-full")
        ui.label("Claude writes only from your master history and follows your profile rules. It never applies "
                 "for you.").classes("muted text-xs")

        def go() -> None:
            if (desc.value or "") != (job.get("description") or ""):
                db.update_fields(job["id"], description=desc.value or "")
                job["description"] = desc.value or ""
            d.close()
            queued(build_queue.add([job["id"]], (notes.value or "").strip(), base))
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Build résumé", icon="auto_awesome", on_click=go).classes("grad-btn")
    d.open()


def queued(added: int) -> None:
    """Say what happens next with builds that were just added to the queue."""
    if not added:
        ui.notify("That résumé is already being built or waiting its turn.", type="warning")
        return
    why = build_queue.waiting_for()
    what = "The résumé is" if added == 1 else f"{added} résumés are"
    ui.notify(f"{what} in the queue. {why + '.' if why else 'You can keep working while Claude builds.'}", type="positive")


THIN = 300          # characters; less than this is a line or two from an alert email, not the posting


def build_many_dialog(job_ids: list[int], done: Callable[[], None]) -> None:
    """Confirm résumé builds for several jobs, one after another. done is called once they're queued."""
    chosen = [j for j in map(db.job, job_ids) if j]
    busy = [j for j in chosen if j["build_state"] in ("queued", "building")]
    chosen = [j for j in chosen if j not in busy]
    texts: dict[int, str] = {}
    with top_dialog() as d, ui.card().classes("glass q-pa-lg gap-3").style("width:680px;max-width:92vw"):
        @ui.refreshable
        def body() -> None:
            n = len(chosen)
            ui.label(f"Build {n} résumé{'' if n == 1 else 's'}").classes("h-title text-xl")
            if busy:
                ui.label(f"{len(busy)} of the jobs you selected {'is' if len(busy) == 1 else 'are'} already being built or "
                         "waiting.").classes("muted text-sm")
            with ui.column().classes("w-full gap-2 no-wrap").style("max-height:42vh;overflow-y:auto"):
                for j in list(chosen):
                    row(j)
            thin = sum(len(text_of(j)) < THIN for j in chosen)
            if thin:
                ui.label(f"{thin} of these {'has' if thin == 1 else 'have'} little or no posting text, so the résumé would be "
                         "tailored mostly from the job title. Paste the description for a closer match.") \
                    .classes("text-sm").style("color:#fde68a")

        def text_of(j: dict[str, Any]) -> str:
            return texts.get(j["id"], j.get("description") or "").strip()

        def row(j: dict[str, Any]) -> None:
            with ui.element("div").classes("w-full q-pa-sm").style("border:1px solid var(--line);border-radius:12px;flex:none"):
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    with ui.column().classes("col gap-0").style("min-width:0"):
                        ui.label(j.get("title") or "").classes("text-weight-medium ellipsis full-width")
                        ui.label(j.get("company") or "").classes("muted text-xs")
                    if j.get("resume_count"):
                        ui.html(f'<span class="chip">has v{j["resume_count"]}, builds a new one</span>')
                    if len(text_of(j)) < THIN:
                        if safe.is_web_link(j.get("url") or ""):
                            ui.button(icon="open_in_new", on_click=lambda _, u=j["url"]: safe.open_link(u)) \
                                .props("flat round dense size=sm").tooltip("Open the posting")
                        ui.button("Paste description", on_click=lambda: area.set_visibility(not area.visible)) \
                            .props("flat dense no-caps size=sm").classes("text-primary")
                    ui.button(icon="close", on_click=lambda: drop(j)).props('flat round dense size=sm aria-label="Leave out"') \
                        .tooltip("Leave this one out")
                area = ui.textarea(value=texts.get(j["id"], j.get("description") or ""), placeholder="Paste the posting text here",
                                   on_change=lambda e: texts.update({j["id"]: e.value or ""})) \
                    .props("outlined dense autogrow input-style='max-height:160px'").classes("w-full q-mt-sm")
                area.set_visibility(False)

        def drop(j: dict[str, Any]) -> None:
            chosen.remove(j)
            body.refresh()
            footer.refresh()

        def go() -> None:
            for j in chosen:
                if j["id"] in texts and texts[j["id"]] != (j.get("description") or ""):
                    db.update_fields(j["id"], description=texts[j["id"]])
            d.close()
            queued(build_queue.add([j["id"] for j in chosen], (notes.value or "").strip()))
            done()

        @ui.refreshable
        def footer() -> None:
            n = len(chosen)
            lo, hi = (n * m for m in build_queue.MINUTES_EACH)
            ui.label(f"Built one at a time, about {lo} to {hi} minutes in total. Each job moves to Résumé ready when its résumé "
                     "is done. These don't count toward your daily limit." if n else "Nothing left to build.").classes("muted text-xs")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
                ui.button(f"Build {n} résumé{'' if n == 1 else 's'}", icon="auto_awesome", on_click=go).classes("grad-btn") \
                    .set_enabled(n > 0)
        body()
        notes = ui.textarea("Instructions for Claude, for all of them (optional)",
                            placeholder="e.g. Keep it to one page, lead with the agent work…").props("outlined autogrow").classes("w-full")
        footer()
    d.open()


def queue_strip() -> Callable[[], None]:
    """What the résumé queue is doing, with its controls. Shows nothing when it's empty. Returns its refresh."""
    last = {"text": ""}

    @ui.refreshable
    def strip() -> None:
        items = build_queue.items()
        by = {s: [q for q in items if q["state"] == s] for s in ("building", "queued", "paused", "failed")}
        last["text"] = build_queue.waiting_for()
        if not items:
            return
        parts = [f"Building {q['company'] or q['title']}" for q in by["building"]]
        parts += [f"{len(by[s])} {label}" for s, label in (("queued", "waiting"), ("paused", "on hold"), ("failed", "failed")) if by[s]]
        with ui.element("div").classes("glass w-full q-px-md q-py-sm"), ui.row().classes("w-full items-center gap-3"):
            ui.html('<div class="pulse"></div>') if by["building"] else ui.icon("description", size="20px").classes("muted")
            with ui.column().classes("gap-0 col"):
                ui.label("Résumés: " + " · ".join(parts)).classes("text-sm text-weight-medium")
                if by["queued"] and not by["building"] and last["text"]:
                    ui.label(last["text"]).classes("muted text-xs")
                if by["paused"] and not by["queued"] and not by["building"]:
                    ui.label("These were waiting when the queue stopped. Continue when you're ready.").classes("muted text-xs")
            if by["paused"]:
                ui.button("Continue", icon="play_arrow", on_click=build_queue.resume).props("flat dense").classes("ghost-btn q-px-sm")
            if by["queued"]:
                ui.button("Hold", icon="pause", on_click=build_queue.pause).props("flat dense").classes("ghost-btn q-px-sm") \
                    .tooltip("Finish the current one, then wait")
            ui.button("Details", on_click=queue_dialog).props("flat dense").classes("ghost-btn q-px-sm")
    strip()
    ui.timer(3, lambda: strip.refresh() if build_queue.waiting_for() != last["text"] else None)
    return strip.refresh


def queue_dialog() -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg gap-3").style("width:620px;max-width:92vw"):
        ui.label("Résumé queue").classes("h-title text-xl")
        seen = {"n": -1}

        @ui.refreshable
        def rows() -> None:
            seen["n"] = build_queue.changes
            items = build_queue.items()
            if not items:
                ui.label("Nothing is waiting.").classes("muted")
            for q in items:
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    with ui.column().classes("col gap-0").style("min-width:0"):
                        ui.label(f"{q['company'] or ''} – {q['title'] or ''}").classes("ellipsis full-width")
                        if q["error"]:
                            ui.label(q["error"]).classes("text-xs").style("color:#fecaca;overflow-wrap:anywhere")
                    ui.label({"building": "Building…", "queued": "Waiting", "paused": "On hold", "failed": "Failed"}[q["state"]]) \
                        .classes("muted text-sm")
                    if q["state"] == "failed":
                        ui.button("Retry", on_click=lambda _, i=q["id"]: build_queue.retry(i)).props("flat dense no-caps").classes("text-primary")
                    if q["state"] == "building":
                        ui.button("Watch", on_click=lambda: ui.navigate.to("/runs")).props("flat dense no-caps").classes("text-primary")
                    else:
                        ui.button(icon="close", on_click=lambda _, i=q["id"]: build_queue.remove(i)) \
                            .props('flat round dense size=sm aria-label="Remove"').tooltip("Take it out of the queue")
        with ui.column().classes("w-full gap-2 no-wrap").style("max-height:56vh;overflow-y:auto"):
            rows()
        ui.timer(1, lambda: rows.refresh() if seen["n"] != build_queue.changes else None)
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=d.close).props("flat").classes("ghost-btn")
    d.on("hide", d.delete)
    d.open()


def apply_dialog(job_id: int, on_done: Callable[[], None]) -> None:
    """Everything for one application: the résumé file, a cover letter, the posting, and marking it as applied."""
    job = db.job(job_id)
    if not job:
        return
    versions = db.resumes(job_id)
    state: dict[str, Any] = {"version": versions[0]["version"] if versions else None, "busy": False, "error": ""}

    with top_dialog().props("persistent") as d, ui.card().classes("glass q-pa-lg gap-3").style("width:680px;max-width:92vw"):
        ui.label("Apply").classes("h-title text-xl")
        ui.label(f"{job.get('company')} – {job.get('title')}").classes("muted")

        async def get() -> None:
            state.update(busy=True, error="")
            resume_step.refresh()
            combine_row.refresh()
            try:
                p = await background.io_bound(apply.prepare, job_id, state["version"])
                await show(p)
            except apply.ApplyError as e:
                state["error"] = str(e)
            finally:
                state["busy"] = False
                with d:     # the button that started this was redrawn away while it ran
                    resume_step.refresh()
                    combine_row.refresh()

        async def show(p: Path) -> None:
            copied = await background.io_bound(apply.reveal, p)
            with d:
                ui.notify("Folder opened and file path copied. In the site's file picker, press Ctrl+V, then Enter." if copied
                          else "Folder opened.", type="positive", multi_line=True)

        @ui.refreshable
        def resume_step() -> None:
            with ui.card().classes("glass w-full q-pa-md gap-2"):
                ui.label("1. Your résumé").classes("section-h q-ma-none")
                if not versions:
                    ui.label("There's no résumé for this job yet.")
                    with ui.row().classes("gap-2"):
                        ui.button("Build résumé", icon="auto_awesome", on_click=lambda: (d.close(), build_dialog(job))) \
                            .props("flat").classes("ghost-btn")
                        ui.button("Add my own résumé", icon="attach_file",
                                  on_click=lambda: (d.close(), attach_dialog(job, on_done))).props("flat").classes("ghost-btn")
                    return
                if len(versions) > 1:
                    ui.select({v["version"]: f"v{v['version']} · {fmt_date(v['created_at'])}" for v in versions},
                              value=state["version"], label="Version",
                              on_change=lambda e: (state.update(version=e.value, error=""), resume_step.refresh())) \
                        .props("outlined dense" + (" disable" if state["busy"] else "")).classes("w-60")
                if state["busy"]:
                    with ui.row().classes("items-center gap-3"):
                        ui.spinner(size="22px")
                        ui.label("Getting the latest version from Google Docs… about 20 seconds.")
                    return
                if state["error"]:
                    ui.label(state["error"]).classes("text-warning")
                now = db.job(job_id)
                file = apply.ready_file(now, state["version"])
                if file:
                    ui.label(file.name).classes("text-weight-bold")
                    ui.label(f"Made from v{state['version']}, {apply.prepared_at(now):%b %d, %I:%M %p}. In "
                             f"Applications › {file.parent.name}").classes("muted text-sm")
                with ui.row().classes("gap-2"):
                    if file:
                        ui.button("Open folder and copy path", icon="folder_open", on_click=lambda: show(file)).classes("grad-btn")
                        ui.button("Get it again", icon="refresh", on_click=get).props("flat").classes("ghost-btn") \
                            .tooltip("Use this if you've edited the résumé in Google Docs since")
                    else:
                        ui.button("Get résumé file", icon="download", on_click=get).classes("grad-btn")
        resume_step()
        save_letter, combine_row = letter_step(job, state, show)

        with ui.card().classes("glass w-full q-pa-md gap-2"):
            ui.label("3. Apply on the site").classes("section-h q-ma-none")
            if job.get("url"):
                ui.button("Open posting", icon="open_in_new", on_click=lambda: safe.open_link(job["url"])).props("flat") \
                    .classes("ghost-btn")
            else:
                ui.label("This job has no link saved.").classes("muted")

        def applied() -> None:
            if state["busy"]:
                ui.notify("Your résumé is still downloading. Try again in a moment.", type="warning")
                return
            if not save_letter(True):
                return
            try:
                apply.mark_applied(job_id)
            except apply.ApplyError as e:
                ui.notify(str(e), type="warning")
                return
            d.close()
            ui.notify("Marked as applied.", type="positive")
            on_done()

        with ui.card().classes("glass w-full q-pa-md gap-2"):
            ui.label("4. Once you've submitted it").classes("section-h q-ma-none")
            early = job["status"] in ("new", "shortlisted", "resume_ready", "skipped")
            ui.button("Mark as applied" if early else "Save these as the ones I sent", icon="check",
                      on_click=applied).props("flat").classes("ghost-btn")
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=lambda: save_letter() and d.close()).props("flat").classes("ghost-btn")
    d.open()
    if len(versions) == 1 and job["status"] in ("new", "shortlisted", "resume_ready") \
            and not apply.ready_file(job, state["version"]):
        ui.timer(0.1, get, once=True)       # about to apply and nothing to choose, so start straight away


def letter_step(job: dict[str, Any], resume: dict[str, Any], show: Callable[[Path], Any]) -> tuple[Callable[..., bool], Any]:
    """The cover letter part of Apply. Returns a function that saves the letter, and the 'add to résumé' checkbox."""
    job_id = job["id"]
    a = job["application"]
    mode = a.get("letter_mode") or ("ai" if a.get("letter_ai") else config.load()["letters"]["default"])
    s: dict[str, Any] = {"mode": mode, "touched": False, "error": "", "again": False}
    s["text"] = (a.get("letter") if a.get("letter_mode") else "") or letters.text_for(job, mode)

    def writing() -> bool:
        run = runner.current()
        return bool(run and run.active and run.kind == "letter" and letters.job_id_of(run.prompt) == job_id)

    def save(using: bool = False) -> bool:
        """A letter that's only been looked at isn't saved as this job's choice until the user edits or uses it."""
        if not (s["touched"] or using) or writing():
            return True
        try:
            apply.save_letter(job_id, s["mode"], s["text"] or "")
        except apply.ApplyError as e:
            ui.notify(str(e), type="warning")
            return False
        s["touched"] = False
        return True

    def choose(value: str) -> None:
        save()
        s.update(mode=value, text=letters.text_for(db.job(job_id) or job, value), touched=True, error="", again=False)
        save()
        step.refresh()

    def edited(value: str) -> None:
        s.update(text=value or "", touched=True)

    def write(description: str, instructions: str) -> None:
        if not save():
            return
        run = runner.current()
        if run and run.active:
            ui.notify("A run is already in progress. Try again when it finishes.", type="warning")
            return
        if description != (job.get("description") or ""):
            db.update_fields(job_id, description=description)
            job["description"] = description
        s.update(error="", again=False)
        runner.start("letter", letters.request(db.job(job_id) or job, instructions, resume["version"]))
        step.refresh()

    def finished() -> None:
        if writing():
            return
        run = runner.current()
        if run and run.status == "done":
            s.update(mode="ai", text=letters.text_for(db.job(job_id) or job, "ai"), touched=True)
            save()
        else:
            s["error"] = next((t for k, t in reversed(run.lines if run else []) if k == "error"), "The letter wasn't written.")
        step.refresh()

    async def as_pdf() -> None:
        if save(True):
            try:
                await show(await background.io_bound(apply.make_letter, job_id))
            except apply.ApplyError as e:
                ui.notify(str(e), type="warning")

    async def copy() -> None:
        if save(True):
            ok = await background.io_bound(apply.copy_text, s["text"] or "")
            ui.notify("Letter copied." if ok else "Couldn't copy it. Select the text and press Ctrl+C.",
                      type="positive" if ok else "warning")

    def combine(on: bool) -> None:
        try:
            if save(True):
                apply.set_combined(job_id, on)
                if on:
                    ui.notify("The letter is the last page of your résumé PDF." if apply.ready_file(db.job(job_id) or job)
                              else "The letter will be added when you get the résumé file.", type="positive")
                return
        except apply.ApplyError as e:
            ui.notify(str(e), type="warning")
        combine_row.refresh()

    @ui.refreshable
    def combine_row() -> None:
        now = (db.job(job_id) or job)["application"]
        pdf = (now.get("file") or ".pdf").lower().endswith(".pdf")
        box = ui.checkbox("Add the cover letter to the résumé PDF", value=bool(now.get("combined")) and pdf,
                          on_change=lambda e: combine(bool(e.value)))
        box.set_enabled(pdf and not resume["busy"])
        ui.label("For sites with only one upload. The letter goes after the résumé." if pdf else
                 "Only possible when your résumé is a PDF.").classes("muted text-sm")

    def ask_claude(again: bool) -> None:
        desc = None
        if not job.get("description"):
            desc = ui.textarea("Job description", placeholder="Paste the posting text so the letter can speak to it.") \
                .props("outlined autogrow input-style='max-height:160px'").classes("w-full")
        wish = ui.textarea("Instructions for Claude (optional)", placeholder="e.g. Mention my payments work, keep it short") \
            .props("outlined autogrow").classes("w-full")
        with ui.row().classes("gap-2"):
            ui.button("Replace this letter" if again else "Write cover letter", icon="auto_awesome",
                      on_click=lambda: write((desc.value or "") if desc else job.get("description") or "", wish.value or "")) \
                .classes("grad-btn")
            if again:
                ui.button("Cancel", on_click=lambda: (s.update(again=False), step.refresh())).props("flat") \
                    .classes("ghost-btn")

    @ui.refreshable
    def step() -> None:
        with ui.card().classes("glass w-full q-pa-md gap-2"):
            ui.label("2. Cover letter (optional)").classes("section-h q-ma-none")
            busy = writing()
            ui.toggle(letters.MODES, value=s["mode"], on_change=lambda e: choose(e.value)) \
                .props("no-caps unelevated" + (" disable" if busy else ""))
            if busy:
                with ui.row().classes("items-center gap-3"):
                    ui.spinner(size="22px")
                    ui.label("Claude is writing your letter… You can close this and come back.")
                ui.timer(1.0, finished)
                return
            if s["error"]:
                ui.label(s["error"]).classes("text-warning")
            if s["mode"] == "none":
                return
            if s["mode"] == "mine" and not (s["text"] or letters.own()):
                ui.label("You haven't saved your own letter yet. Add it in Settings › Cover letter.")
                return
            if s["mode"] == "ai" and not s["text"]:
                ask_claude(False)
                return
            box = ui.textarea(value=s["text"], on_change=lambda e: edited(e.value)) \
                .props("outlined input-style='height:220px'").classes("w-full")
            box.on("blur", lambda: save())
            note = (db.job(job_id) or job)["application"].get("letter_note") if s["mode"] == "ai" else ""
            if note:
                with ui.row().classes("w-full items-start gap-2 no-wrap"):
                    ui.icon("lightbulb", color="warning", size="20px")
                    ui.label(note).classes("text-sm").style("white-space:pre-line")
            if letters.is_upwork(job):
                ui.label().classes("muted text-sm").bind_text_from(
                    box, "value", lambda v: f"{len(v or ''):,} of Upwork's {letters.UPWORK_LIMIT:,} characters"
                    + (". Shorten it before you submit." if len(v or "") > letters.UPWORK_LIMIT else ""))
            if s["again"]:
                ask_claude(True)
                return
            with ui.row().classes("gap-2"):
                ui.button("Copy text", icon="content_copy", on_click=copy).props("flat").classes("ghost-btn")
                ui.button("Save as PDF", icon="picture_as_pdf", on_click=as_pdf).props("flat").classes("ghost-btn") \
                    .tooltip("Opens the job's folder and copies the file's path")
                if s["mode"] == "ai":
                    ui.button("Write it again", icon="refresh", on_click=lambda: (s.update(again=True), step.refresh())) \
                        .props("flat").classes("ghost-btn")
            combine_row()
    step()
    return save, combine_row


def resume_picker() -> dict[str, Any]:
    """Link and file inputs for a résumé the user already has. The returned dict holds what they chose."""
    picked: dict[str, Any] = {"name": "", "content": b""}
    picked["link"] = ui.input("Link to the résumé (e.g. Google Docs)").props("outlined dense").classes("w-full")

    def uploaded(e) -> None:
        picked.update(name=e.name, content=e.content.read())
    ui.upload(label="Or choose a file (PDF, Word, text)", auto_upload=True, max_files=1, max_file_size=15_000_000,
              on_upload=uploaded,
              on_rejected=lambda: ui.notify("Use one PDF, Word, ODT, RTF, text or HTML file under 15 MB.", type="warning")) \
        .props(f'flat bordered accept="{",".join(ingest.RESUME_TYPES)}"').classes("w-full") \
        .on("removed", lambda: picked.update(name="", content=b""))
    return picked


def picked_link(picked: dict[str, Any]) -> str | None:
    """The link the user typed ('' if none), or None after warning that it isn't a web address."""
    link = (picked["link"].value or "").strip()
    if link and not safe.is_web_link(link):
        ui.notify("The résumé link needs to start with https:// or http://.", type="warning")
        return None
    return link


def attach_dialog(job: dict[str, Any], on_done: Callable[[], None]) -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:560px;max-width:90vw"):
        ui.label("Add my own résumé").classes("h-title text-xl")
        ui.label(f"{job.get('company')} – {job.get('title')}").classes("muted")
        picked = resume_picker()
        ui.label("A file is copied into JobScout's data folder on this PC.").classes("muted text-xs")

        def go() -> None:
            link = picked_link(picked)
            if link is None:
                return
            try:
                v = ingest.attach_resume(job["id"], link, picked["name"], picked["content"])
            except ValueError as e:
                ui.notify(str(e), type="warning")
                return
            if v is None:
                ui.notify("That résumé link is already on this job.", type="warning")
                return
            ui.notify(f"Résumé added as version {v}.", type="positive")
            d.close()
            on_done()
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Add résumé", icon="attach_file", on_click=go).classes("grad-btn")
    d.open()


def add_job_dialog() -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:640px;max-width:92vw"):
        ui.label("Add a job").classes("h-title text-xl")
        ui.label("Found something yourself, or already applied? Track it here.").classes("muted")
        with ui.row().classes("w-full no-wrap gap-3 q-mt-md"):
            company = ui.input("Company").props("outlined dense").classes("col")
            title = ui.input("Title").props("outlined dense").classes("col")
        url = ui.input("Link to the posting").props("outlined dense").classes("w-full")
        with ui.row().classes("w-full no-wrap gap-3"):
            loc = ui.input("Location").props("outlined dense").classes("col")
            remote = ui.select(["remote", "hybrid", "onsite"], label="Arrangement").props("outlined dense").classes("col")
            comp = ui.input("Pay").props("outlined dense").classes("col")
        desc = ui.textarea("Job description", placeholder="Paste the posting text").props("outlined autogrow "
                                                                                           "input-style='max-height:240px'").classes("w-full")
        with ui.row().classes("w-full items-center gap-4"):
            applied = ui.switch("I already applied")
            today = date.today().isoformat()
            applied_on = ui.input("Date applied", value=today).props(f'outlined dense type=date max={today} input-style="color-scheme:dark"') \
                .classes("w-44").bind_visibility_from(applied, "value")
        with ui.expansion("Add a résumé I already have (optional)", icon="attach_file").classes("w-full"):
            picked = resume_picker()

        def save(build: bool) -> None:
            if not (company.value and title.value):
                ui.notify("Company and title are required.", type="warning")
                return
            link = picked_link(picked)
            if link is None:
                return
            if applied.value and not applied_on.value:
                ui.notify("Enter the date you applied.", type="warning")
                return
            try:
                jid = ingest.add_manual(company.value, title.value, url.value or "", loc.value or "", comp.value or "",
                                        desc.value or "", remote.value or "", applied_on.value if applied.value else "")
                if link or picked["content"]:
                    v = ingest.attach_resume(jid, link, picked["name"], picked["content"])
                    if applied.value and v:
                        db.record_sent_version(jid, v, applied_on.value)      # the résumé that went with it
            except ValueError as e:
                ui.notify(str(e), type="warning")
                return
            d.close()
            refresh_page()
            ui.notify(f"Job added to {db.LABEL[db.job(jid)['status']]}.", type="positive")
            if build:
                build_dialog(db.job(jid))
            else:
                open_job(jid, refresh_page)
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Add", on_click=lambda: save(False)).props("flat").classes("ghost-btn")
            ui.button("Add and build résumé", icon="auto_awesome", on_click=lambda: save(True)).classes("grad-btn")
    d.open()


# ───────────────────────────── pages ─────────────────────────────

@ui.page("/")
def dashboard() -> None:
    frame("dashboard", "Dashboard", f"{datetime.now():%A, %B %d}")

    @ui.refreshable
    def body() -> None:
        c = db.counts()
        active = sum(c.get(s, 0) for s in db.OPEN[1:])
        tiles = [("Active pipeline", active, "rgba(124,92,255,.25)"),
                 ("Résumés ready", c.get("resume_ready", 0), "rgba(56,189,248,.22)"),
                 ("Applied", c.get("applied", 0) + c.get("screening", 0), "rgba(34,211,238,.22)"),
                 ("Interviewing", c.get("interviewing", 0), "rgba(163,230,53,.2)"),
                 ("Offers", c.get("offer", 0), "rgba(250,204,21,.22)")]
        with ui.row().classes("w-full gap-4"):
            for lbl, n, glow in tiles:
                with ui.card().classes("glass stat").style(f"--glow:{glow}"):
                    ui.label(lbl).classes("lbl")
                    ui.label(str(n)).classes("num")
        with ui.row().classes("w-full gap-4 no-wrap items-start"):
            with ui.card().classes("glass col-7 q-pa-lg"):
                with ui.row().classes("w-full items-center"):
                    ui.label("Top matches waiting on you").classes("h-title text-lg")
                    ui.space()
                    ui.link("Open pipeline →", "/board").classes("text-primary text-sm")
                top = db.jobs("j.status IN ('new','shortlisted','resume_ready') AND COALESCE(j.decision,'') NOT IN ('skip')")[:8]
                for j in top:
                    with ui.row().classes("w-full items-center no-wrap gap-3 q-py-sm cursor-pointer") \
                            .on("click", lambda _, i=j["id"]: open_job(i, body.refresh)):
                        theme.ring(j.get("score"))
                        with ui.column().classes("gap-0 col"):
                            ui.label(j["title"]).classes("text-weight-medium ellipsis")
                            ui.label(f"{j['company']} · {j.get('location') or ''}").classes("muted text-xs ellipsis")
                        ui.html(f'<span class="chip" style="color:{db.COLOR[j["status"]]}">{db.LABEL[j["status"]]}</span>')
                if not top:
                    ui.label("Nothing waiting. Run a search to find new jobs.").classes("muted q-mt-md")
            with ui.column().classes("col gap-4"):
                with ui.card().classes("glass w-full q-pa-lg"):
                    ui.label("Funnel").classes("h-title text-lg q-mb-sm")
                    peak = max([c.get(s, 0) for s in db.OPEN] + [1])
                    for s in db.OPEN:
                        n = c.get(s, 0)
                        with ui.row().classes("w-full items-center no-wrap gap-3 q-py-xs"):
                            ui.label(db.LABEL[s]).classes("text-sm w-28")
                            ui.html(f'<div style="flex:1"><div class="funnel-bar" style="width:{max(n / peak * 100, 2):.0f}%;'
                                    f'background:{db.COLOR[s]};opacity:.85"></div></div>').classes("col")
                            ui.label(str(n)).classes("text-sm w-8 text-right")
                with ui.card().classes("glass w-full q-pa-lg"):
                    ui.label("Coming up").classes("h-title text-lg q-mb-sm")
                    due = db.jobs("COALESCE(j.next_step,'') <> '' AND j.status NOT IN ('rejected','withdrawn','skipped')")
                    due.sort(key=lambda x: x.get("next_date") or "9999")
                    for j in due[:6]:
                        with ui.row().classes("w-full no-wrap gap-3 cursor-pointer q-py-xs") \
                                .on("click", lambda _, i=j["id"]: open_job(i, body.refresh)):
                            ui.icon("event", color="primary")
                            with ui.column().classes("gap-0"):
                                ui.label(j["next_step"]).classes("text-sm text-weight-medium")
                                ui.label(f"{j['company']} · {fmt_date(j.get('next_date')) or 'no date'}").classes("muted text-xs")
                    if not due:
                        ui.label("Add a next step in a job's Notes tab to see it here.").classes("muted text-sm")
    strip_refresh = queue_strip()
    body()
    page_timer([body.refresh, strip_refresh])


PICKABLE = ("new", "shortlisted", "resume_ready", "skipped")        # not jobs that have been applied for


@ui.page("/board")
def board() -> None:
    frame("board", "Pipeline", "Drag a card to move it through your application workflow.")
    opts = {"min": 60, "closed": False, "source": ""}
    drag: dict[str, int | None] = {"id": None}
    picked: list[int] = []                      # selected tiles, in the order they were ticked
    cards: dict[int, Any] = {}
    undo: dict[str, Any] = {"text": "", "back": []}
    ui.add_head_html("""<script>
      // The lists are redrawn when something changes; put them back where they were scrolled to.
      window.laneScroll = {};
      document.addEventListener('scroll', e => { const k = e.target.dataset && e.target.dataset.keep;
        if (k) laneScroll[k] = [e.target.scrollLeft, e.target.scrollTop]; }, true);
      window.restoreLanes = () => requestAnimationFrame(() => document.querySelectorAll('[data-keep]').forEach(
        e => { const p = laneScroll[e.dataset.keep]; if (p) { e.scrollLeft = p[0]; e.scrollTop = p[1]; } }));
    </script>""")

    @ui.refreshable
    def lanes() -> None:
        all_jobs = db.jobs()
        cfg = config.load()
        statuses = db.OPEN + (db.CLOSED if opts["closed"] else [])
        cards.clear()
        with ui.element("div").classes("board w-full").props('data-keep="board"') as area:
            for s in statuses:
                items = [j for j in all_jobs if j["status"] == s
                         and (s != "new" or (j.get("score") or 0) >= opts["min"])
                         and (not opts["source"] or (j.get("source") or "").lower() == opts["source"])]
                sort, reverse = lists.current(cfg, s)
                items = lists.order(items, sort, reverse)
                lane = ui.element("div").classes("lane glass").props(f'data-keep="{s}"')
                with lane:
                    ui.html(f'<div class="lane-head"><span class="lane-dot" style="background:{db.COLOR[s]};color:{db.COLOR[s]}">'
                            f'</span>{db.LABEL[s]}<span class="lane-count">{len(items)}</span></div>')
                    sort_bar(s, sort, reverse)
                    for j in items:
                        new = not j.get("opened_at")
                        fresh = new and bool(j.get("resume_count")) and s == "resume_ready"
                        card = ui.element("div").classes("jcard" + (" unseen" if new else "") + (" fresh-resume" if fresh else "")) \
                            .props("draggable=true")
                        cards[j["id"]] = card
                        with card:
                            if s in PICKABLE:
                                tick = ui.element("div").classes("pick").props('role=checkbox tabindex=0 aria-label="Select"')
                                with tick:
                                    ui.html('<span class="material-icons">check</span>')
                                tick.on("click.stop", lambda _, i=j["id"]: pick(i))
                                tick.on("keydown.space.prevent", lambda _, i=j["id"]: pick(i))
                            with ui.row().classes("no-wrap items-start gap-2"):
                                with ui.column().classes("gap-0 col"):
                                    if new:
                                        ui.html(f'<span class="new-pill">{"New résumé" if fresh else "New"}</span>') \
                                            .classes("q-mb-xs")
                                    ui.label(j.get("company") or "").classes("co ellipsis")
                                    ui.label(j.get("title") or "").classes("ti")
                                theme.ring(j.get("score"))
                            ui.html(f'<div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:8px">{chips(j, sort == "moved")}</div>')
                        card.on("dragstart", lambda _, i=j["id"]: drag.update(id=i))
                        card.on("click", lambda _, i=j["id"], can=s in PICKABLE:
                                pick(i) if picked and can else open_job(i, lanes.refresh))
                lane.on("dragover.prevent", lambda _, l=lane: l.classes(add="drag-over"))
                lane.on("dragleave", lambda _, l=lane: l.classes(remove="drag-over"))
                lane.on("drop", lambda _, st=s: dropped(st))
        state["area"] = area
        picked[:] = [i for i in picked if i in cards]           # never act on a tile that's been filtered out of view
        show_picked()
        ui.run_javascript("window.restoreLanes && restoreLanes()")

    state: dict[str, Any] = {"area": None}

    def show_picked() -> None:
        for i, card in cards.items():
            card.classes(add="picked") if i in picked else card.classes(remove="picked")
        state["area"].classes(add="picking") if picked else state["area"].classes(remove="picking")
        pick_bar.refresh()

    def pick(job_id: int) -> None:
        picked.remove(job_id) if job_id in picked else picked.append(job_id)
        undo.update(text="", back=[])
        show_picked()

    def clear() -> None:
        picked.clear()
        undo.update(text="", back=[])
        show_picked()

    def move_picked(status: str) -> None:
        back = [(j["id"], j["status"]) for j in map(db.job, picked) if j and j["status"] != status]
        for job_id, _ in back:
            db.set_status(job_id, status)
        picked.clear()
        undo.update(text=f"{len(back)} job{'' if len(back) == 1 else 's'} moved to {db.LABEL[status]}", back=back)
        lanes.refresh()

    def put_back() -> None:
        for job_id, status in undo["back"]:
            db.set_status(job_id, status)
        undo.update(text="", back=[])
        lanes.refresh()

    @ui.refreshable
    def pick_bar() -> None:
        if not picked and not undo["text"]:
            return
        with ui.element("div").classes("pick-bar"), ui.row().classes("glass items-center gap-2 no-wrap"):
            if picked:
                ui.label(f"{len(picked)} selected").classes("text-weight-medium q-mr-sm")
                ui.button("Build résumés" if len(picked) > 1 else "Build résumé", icon="auto_awesome",
                          on_click=lambda: build_many_dialog(list(picked), lambda: (clear(), lanes.refresh()))).classes("grad-btn")
                ui.button("Shortlist", icon="bookmark_add", on_click=lambda: move_picked("shortlisted")).props("flat").classes("ghost-btn")
                ui.button("Skip", icon="block", on_click=lambda: move_picked("skipped")).props("flat").classes("ghost-btn")
                ui.button("Clear", on_click=clear).props("flat no-caps").classes("muted")
            else:
                ui.label(undo["text"]).classes("q-mr-sm")
                ui.button("Undo", icon="undo", on_click=put_back).props("flat").classes("ghost-btn")
                ui.button(icon="close", on_click=clear).props('flat round dense aria-label="Close"')

    def sort_bar(status: str, sort: str, reverse: bool) -> None:
        def use(new_sort: str, new_reverse: bool) -> None:
            lists.remember(status, new_sort, new_reverse)
            ui.run_javascript(f"delete laneScroll['{status}']")         # a new order starts at the top
            lanes.refresh()

        name, normal, flipped = lists.SORTS[sort]
        with ui.row().classes("lane-sort no-wrap items-center"):
            with ui.button(name, icon="sort").props(f'flat dense no-caps size=sm aria-label="Sort {db.LABEL[status]} by"'):
                with ui.menu().props("auto-close"):
                    for key in lists.choices(status):
                        ui.menu_item(lists.SORTS[key][0], on_click=lambda k=key: use(k, reverse if k == sort else False)) \
                            .props(f'dense {"active" if key == sort else ""}')
            ui.button(flipped if reverse else normal, icon="swap_vert", on_click=lambda: use(sort, not reverse)) \
                .props("flat dense no-caps size=sm").tooltip("Reverse the order")

    def dropped(status: str) -> None:
        if drag["id"] is not None:
            db.set_status(drag["id"], status)
            moved(drag["id"], status, lanes.refresh)
            drag["id"] = None
        lanes.refresh()

    with ui.row().classes("items-center gap-6"):
        with ui.row().classes("items-center gap-2"):
            ui.label("Hide new jobs scoring under").classes("muted text-sm")
            ui.slider(min=0, max=90, step=5, value=opts["min"],
                      on_change=lambda e: (opts.update(min=e.value), lanes.refresh())).props("label-always dense").classes("w-48")
        ui.switch("Show closed (rejected, withdrawn, skipped)", value=False,
                  on_change=lambda e: (opts.update(closed=e.value), lanes.refresh())).classes("muted")
        found = sorted({(j.get("source") or "").lower() for j in db.jobs() if j.get("source")}, key=db.source_label)
        ui.select({"": "All sources", **{s: db.source_label(s) for s in found}}, value="", label="Source",
                  on_change=lambda e: (opts.update(source=e.value or ""), lanes.refresh())) \
            .props("outlined dense options-dense").classes("w-44")
        ui.space()
        ui.button("Mark all as seen", icon="done_all", on_click=lambda: (db.mark_all_opened(), lanes.refresh())) \
            .props("flat dense no-caps").classes("ghost-btn").tooltip("Remove the highlight from jobs you haven't opened")
    strip_refresh = queue_strip()
    pick_bar()
    lanes()
    page_timer([lanes.refresh, strip_refresh])


@ui.page("/jobs")
def jobs_page() -> None:
    frame("jobs", "All jobs", "Everything Job Scout has found or you've added.")
    cols = [
        {"name": "score", "label": "Score", "field": "score", "sortable": True, "align": "left"},
        {"name": "company", "label": "Company", "field": "company", "sortable": True, "align": "left"},
        {"name": "title", "label": "Title", "field": "title", "sortable": True, "align": "left",
         "style": "max-width:380px;white-space:normal"},
        {"name": "location", "label": "Location", "field": "location", "sortable": True, "align": "left"},
        {"name": "comp", "label": "Pay", "field": "comp", "align": "left"},
        {"name": "source", "label": "Source", "field": "source", "sortable": True, "align": "left"},
        {"name": "status", "label": "Status", "field": "status_label", "sortable": True, "align": "left"},
        {"name": "resume", "label": "Résumé", "field": "resume_count", "align": "center"},
        {"name": "first_seen", "label": "Found", "field": "first_seen", "sortable": True, "align": "left"},
    ]
    state = {"status": "all"}

    with ui.row().classes("w-full items-center gap-3"):
        search = ui.input(placeholder="Search company, title, location…").props("outlined dense clearable") \
            .classes("w-96").props("prepend-inner-icon=search")
        ui.toggle({"all": "All", "open": "Open", "closed": "Closed"}, value="all",
                  on_change=lambda e: (state.update(status=e.value), refresh())).props("no-caps rounded unelevated "
                                                                                     "toggle-color=primary")

    def rows() -> list[dict[str, Any]]:
        out = []
        for j in db.jobs():
            if state["status"] == "open" and j["status"] not in db.OPEN:
                continue
            if state["status"] == "closed" and j["status"] in db.OPEN:
                continue
            out.append({k: j.get(k) for k in ("id", "score", "company", "title", "location", "comp", "source",
                                               "status", "resume_count", "first_seen")}
                       | {"status_label": db.LABEL.get(j["status"], j["status"]), "color": db.COLOR.get(j["status"])})
        return out

    with ui.card().classes("glass w-full q-pa-sm"):
        table = ui.table(columns=cols, rows=rows(), row_key="id", pagination={"rowsPerPage": 25, "sortBy": "score",
                                                                                 "descending": True}) \
            .props("flat dark").classes("w-full bg-transparent")
    table.bind_filter_from(search, "value")
    table.add_slot("body-cell-score", r'''<q-td :props="props"><div class="ring" :style="{'--p': props.value||0,
        '--c': props.value>=80?'#34d399':props.value>=70?'#22d3ee':props.value>=60?'#a78bfa':'#64748b',
        width:'34px',height:'34px'}"><span style="width:26px;height:26px;font-size:11px">{{ props.value ?? '–' }}</span>
        </div></q-td>''')
    table.add_slot("body-cell-status", r'''<q-td :props="props"><span class="chip" :style="{color: props.row.color}">
        {{ props.value }}</span></q-td>''')
    table.add_slot("body-cell-resume", r'''<q-td :props="props"><q-icon v-if="props.value" name="description"
        color="info" size="18px"/></q-td>''')
    table.on("rowClick", lambda e: open_job(e.args[1]["id"], refresh))

    def refresh() -> None:
        table.rows = rows()
        table.update()
    page_timer([refresh])


# ───────────────────────────── résumés ─────────────────────────────

def pin_dialog(job: dict[str, Any], version: dict[str, Any], done: Callable[[], None] | None = None) -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:560px;max-width:90vw"):
        ui.label("Pin for reuse").classes("h-title text-xl")
        ui.label(f"{job.get('company') or ''} – {job.get('title') or ''}, v{version['version']}").classes("muted")
        name = ui.input("Name", placeholder="e.g. Ad tech, senior backend").props("outlined dense autofocus maxlength=80") \
            .classes("w-full")
        about = ui.textarea("What it's good for (optional)", placeholder="e.g. Real-time bidding and ad serving roles. Leads "
                            "with the bidder work.").props("outlined autogrow").classes("w-full")
        if pinned.mentions(resume_file(version.get("html_path") or ""), job.get("company") or ""):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("warning", color="warning", size="20px")
                ui.label(f"The version Claude wrote mentions “{job['company']}”. If it still does, edit the pinned copy in "
                         "Google Docs before reusing it.").classes("text-sm")
        ui.label("Makes a separate copy, with any edits you've made in Google Docs. Changing one doesn't change the other.") \
            .classes("muted text-xs")

        def go() -> None:
            try:
                pin_id = pinned.pin_version(job, version, name.value or "", about.value or "")
            except pinned.PinError as e:
                ui.notify(str(e), type="warning")
                return
            pinned.start(pin_id)
            ui.notify("Pinned. It's being copied to Google Drive, which takes about half a minute. See Résumés.",
                      type="positive")
            d.close()
            if done:
                done()
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Pin résumé", icon="push_pin", on_click=go).classes("grad-btn")
    d.open()


def own_resume_dialog(done: Callable[[], None]) -> None:
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:560px;max-width:90vw"):
        ui.label("Add my own résumé").classes("h-title text-xl")
        ui.label("Pin one you already have, so you can use it for any job.").classes("muted")
        name = ui.input("Name", placeholder="e.g. General, two pages").props("outlined dense autofocus maxlength=80") \
            .classes("w-full")
        about = ui.textarea("What it's good for (optional)").props("outlined autogrow").classes("w-full")
        picked = resume_picker()
        ui.label("A Google Doc or file is copied, and your original isn't changed. The copy goes in Pinned résumés on Google "
                 "Drive and on this PC.").classes("muted text-xs")

        def go() -> None:
            link = picked_link(picked)
            if link is None:
                return
            try:
                pin_id = pinned.pin_own(name.value or "", about.value or "", link, picked["name"], picked["content"])
            except pinned.PinError as e:
                ui.notify(str(e), type="warning")
                return
            pinned.start(pin_id)
            d.close()
            done()
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Add résumé", icon="push_pin", on_click=go).classes("grad-btn")
    d.open()


def use_pinned_dialog(job: dict[str, Any], done: Callable[[], None]) -> None:
    ready = [p for p in pinned.all_pinned() if pinned.usable(p)]
    client = ui.context.client
    company = job.get("company") or "this job"
    with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:600px;max-width:90vw"):
        ui.label("Use a pinned résumé").classes("h-title text-xl")
        ui.label(f"{job.get('company') or ''} – {job.get('title') or ''}").classes("muted")
        if not ready:
            ui.label("No pinned résumés are ready yet. Use Pin for reuse in a job's Résumé menu, or add your own on the "
                     "Résumés page.")
            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("Close", on_click=d.close).props("flat").classes("ghost-btn")
                ui.button("Go to Résumés", on_click=lambda: ui.navigate.to("/resumes")).classes("grad-btn")
            d.open()
            return
        by_id = {p["id"]: p for p in ready}
        choice = ui.select({p["id"]: p["name"] for p in ready}, value=ready[0]["id"], label="Résumé",
                           on_change=lambda: about.refresh()).props("outlined dense").classes("w-full")

        @ui.refreshable
        def about() -> None:
            p = by_id[choice.value]
            if p["description"]:
                ui.label(p["description"]).classes("text-sm").style("white-space:pre-wrap")
        about()
        ui.label("Use as it is adds a copy to this job, ready for Apply. Tailor with Claude writes a new version for this "
                 "job, starting from the pinned one.").classes("muted text-sm")

        async def as_is() -> None:
            p = by_id[choice.value]
            d.close()
            with client.content:
                note = ui.notification(f"Adding “{p['name']}” to {company}…", spinner=True, timeout=None)
            try:
                v = await background.io_bound(pinned.use_as_is, p["id"], job["id"])
                with client.content:
                    ui.notify(f"Added to {company} as version {v}.", type="positive")
                    done()
            except (pinned.PinError, apply.ApplyError) as e:
                with client.content:
                    ui.notify(str(e), type="warning", multi_line=True)
            finally:
                note.dismiss()

        def tailor() -> None:
            try:
                base = pinned.base_for_build(choice.value)
            except pinned.PinError as e:
                ui.notify(str(e), type="warning")
                return
            d.close()
            build_dialog(job, base)
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Tailor with Claude", icon="auto_awesome", on_click=tailor).props("flat").classes("ghost-btn")
            ui.button("Use as it is", icon="check", on_click=as_is).classes("grad-btn")
    d.open()


def file_time(file: Path) -> str:
    return fmt_date(datetime.fromtimestamp(file.stat().st_mtime).isoformat(timespec="minutes"))


def preview_dialog(title: str, look: Callable[[], tuple[Path | None, str]], link: str, update: Callable[[], Any] | None,
                   buttons: Callable[[ui.dialog], None] | None = None) -> None:
    """One résumé from this PC. Only the Update button contacts Google. look() returns the file and where it's from."""
    client = ui.context.client
    with top_dialog().props("position=right full-height") as d, ui.card().classes("detail q-pa-lg"):
        d.on("hide", d.delete)
        with ui.row().classes("w-full items-center no-wrap"):
            ui.label(title).classes("h-title text-xl col")
            ui.button(icon="close", on_click=d.close).props("flat round dense")

        async def go() -> None:
            btn.props("loading")
            problem = ""
            try:
                await background.io_bound(update)
            except (pinned.PinError, apply.ApplyError) as e:
                problem = str(e)
            with client.content:        # the preview may be closed by now
                ui.notify(problem or "Updated from Google Docs.", type="warning" if problem else "positive", multi_line=True)
            if not d.is_deleted:
                btn.props(remove="loading")
                pane.refresh()
        with ui.row().classes("items-center gap-2"):
            if link:
                ui.button("Open in Google Docs" if pinned.is_doc(link) else "Open link", icon="open_in_new",
                          on_click=lambda: safe.open_link(link)).props("flat").classes("ghost-btn")
            if update:
                btn = ui.button("Update from Google Docs" if look()[0] else "Get a copy", icon="sync", on_click=go) \
                    .props("flat").classes("ghost-btn")
            if buttons:
                buttons(d)

        @ui.refreshable
        def pane() -> None:
            file, origin = look()
            ui.label(origin if file else "No local copy yet.").classes("muted text-sm")
            if file and not preview_frame(file, f"{resume_src(str(file))}?t={int(file.stat().st_mtime)}"):
                ui.label(f"No preview for {file.suffix[1:].upper()} files.").classes("muted q-mt-md")
                ui.button("Open file", icon="description", on_click=lambda: open_path(file)).props("flat") \
                    .classes("ghost-btn")
        pane()
    d.open()


def pinned_card(p: dict[str, Any], redraw: Callable[[], None]) -> None:
    doc = pinned.is_doc(p["drive_url"])

    def look() -> tuple[Path | None, str]:
        file = pinned.local_file(pinned.get(p["id"]) or p)
        if not file:
            return None, ""
        return file, f"From Google Docs, {file_time(file)}" if doc else "The copy on this PC"

    def preview() -> None:
        def buttons(_: ui.dialog) -> None:
            ui.button("Show in folder", icon="folder_open", on_click=show_in_folder).props("flat") \
                .classes("ghost-btn")
        preview_dialog(p["name"], look, p["drive_url"], (lambda: pinned.refresh(p["id"])) if doc else None, buttons)

    def show_in_folder() -> None:
        file = look()[0]
        if not file:
            ui.notify("There's no copy on this PC yet. Click Get a copy first.", type="warning")
        elif apply.reveal(file):
            ui.notify("The file's path is copied, so you can paste it into an upload window.", type="positive")

    def edit() -> None:
        with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:520px;max-width:90vw"):
            ui.label("Edit name and description").classes("h-title text-xl")
            name = ui.input("Name", value=p["name"]).props("outlined dense maxlength=80").classes("w-full")
            about = ui.textarea("What it's good for", value=p["description"]).props("outlined autogrow").classes("w-full")
            ui.label("The copy on Google Drive keeps the title it was given.").classes("muted text-xs")

            def save() -> None:
                try:
                    pinned.edit(p["id"], name.value or "", about.value or "")
                except pinned.PinError as e:
                    ui.notify(str(e), type="warning")
                    return
                d.close()
                redraw()
            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
                ui.button("Save", icon="save", on_click=save).classes("grad-btn")
        d.open()

    def remove() -> None:
        with top_dialog() as d, ui.card().classes("glass q-pa-lg").style("width:480px;max-width:90vw"):
            ui.label(f"Unpin “{p['name']}”?").classes("h-title text-xl")
            drive = "The copy on Google Drive stays." if p["drive_url"] else "There is no copy on Google Drive."
            ui.label(f"This removes it from JobScout and deletes its copy on this PC. {drive} Résumés already added to jobs "
                     "aren't changed.").classes("muted")

            def go() -> None:
                pinned.unpin(p["id"])
                d.close()
                redraw()
            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
                ui.button("Unpin", icon="delete", on_click=go).props("color=negative unelevated no-caps")
        d.open()

    def retry() -> None:
        pinned.start(p["id"])
        redraw()

    with ui.card().classes("glass q-pa-md gap-2").style("width:340px"):
        with ui.row().classes("w-full items-start no-wrap gap-2"):
            ui.icon("push_pin", size="20px", color="primary")
            ui.label(p["name"]).classes("text-weight-bold col")
            with ui.button(icon="more_vert").props("flat round dense size=sm aria-label=More"):
                with ui.menu().props("auto-close").classes("glass"):
                    ui.menu_item("Edit name and description", edit)
                    ui.menu_item("Unpin", remove)
        if p["description"]:
            ui.label(p["description"]).classes("text-sm").style("white-space:pre-wrap")
        origin = f"from {p['source_label']} v{p['version']}" if p["source_label"] else "your own"
        out = [f'<span class="chip">{E(origin)}</span>',
               f'<span class="chip">pinned {E(fmt_date(p["created_at"][:10]))}</span>']
        if p["uses"]:
            used = E("\n".join(f"{u['company'] or ''} – {u['title'] or ''} ({u['how']})" for u in p["uses"]))
            out.append(f'<span class="chip ok" title="{used}">used {len(p["uses"])}×</span>')
        if pinned.outdated(p):
            out.append('<span class="chip warn" title="Your work history was edited after this copy was made">'
                       'older than your work history</span>')
        ui.html(f'<div style="display:flex;gap:6px;flex-wrap:wrap">{"".join(out)}</div>')
        if p["state"] == "copying":
            with ui.row().classes("items-center gap-2"):
                ui.spinner(size="16px")
                ui.label("Copying to Google Drive…").classes("muted text-sm")
        elif p["state"] == "failed":
            ui.label(f"Not copied to Google Drive. {p['error']}").classes("text-warning text-sm")
            ui.button("Try again", icon="refresh", on_click=retry).props("flat dense").classes("ghost-btn")
        with ui.row().classes("gap-2"):
            ui.button("Preview", icon="visibility", on_click=preview).props("flat dense").classes("ghost-btn")
            if p["drive_url"]:
                ui.button("Google Docs" if doc else "Google Drive", icon="open_in_new",
                          on_click=lambda: safe.open_link(p["drive_url"])).props("flat dense").classes("ghost-btn")


@ui.page("/resumes")
def resumes_page() -> None:
    """Everything here is read from this PC. Google is only contacted by the buttons that say so."""
    frame("resumes", "Résumés", "Pin the ones worth reusing. Find every version you have.")

    @ui.refreshable
    def cards() -> None:
        found = pinned.all_pinned()
        with ui.row().classes("w-full items-center"):
            ui.label("Pinned").classes("h-title text-lg")
            ui.space()
            ui.button("Add my own résumé", icon="attach_file", on_click=lambda: own_resume_dialog(cards.refresh)) \
                .props("flat").classes("ghost-btn")
        if not found:
            ui.label("Nothing pinned yet. Pin one from the list below, or add your own. To use a pinned résumé, open a job "
                     "and choose Résumé › Use a pinned résumé.").classes("muted")
        with ui.row().classes("w-full gap-4 items-stretch"):
            for p in found:
                pinned_card(p, cards.refresh)
    cards()

    ui.label("All résumés").classes("h-title text-lg q-mt-md")
    search = ui.input(placeholder="Search company, title…").props("outlined dense clearable").classes("w-96")
    cols = [{"name": "score", "label": "Score", "field": "score", "sortable": True, "align": "left"},
            {"name": "company", "label": "Company", "field": "company", "sortable": True, "align": "left"},
            {"name": "title", "label": "Title", "field": "title", "sortable": True, "align": "left",
             "style": "max-width:380px;white-space:normal"},
            {"name": "version", "label": "Version", "field": "version", "sortable": True, "align": "left"},
            {"name": "created_at", "label": "Made", "field": "created_at", "sortable": True, "align": "left"},
            {"name": "pin", "label": "", "field": "id", "align": "right"}]

    def rows() -> list[dict[str, Any]]:
        return [{k: r[k] for k in ("id", "score", "company", "title", "version", "created_at")}
                | {"made": fmt_date(r["created_at"])} for r in db.all_resumes()]

    with ui.card().classes("glass w-full q-pa-sm"):
        table = ui.table(columns=cols, rows=rows(), row_key="id",
                         pagination={"rowsPerPage": 25, "sortBy": "created_at", "descending": True}) \
            .props("flat dark").classes("w-full bg-transparent")
    table.bind_filter_from(search, "value")
    table.add_slot("body-cell-version", '<q-td :props="props">v{{ props.value }}</q-td>')
    table.add_slot("body-cell-created_at", '<q-td :props="props">{{ props.row.made }}</q-td>')
    table.add_slot("body-cell-pin", '''<q-td :props="props"><q-btn flat dense no-caps icon="push_pin" label="Pin"
        @click.stop="$parent.$emit('pin', props.row.id)"/></q-td>''')

    def find(resume_id: int) -> tuple[dict[str, Any], dict[str, Any]] | None:
        r = next((x for x in db.all_resumes() if x["id"] == resume_id), None)
        job = db.job(r["job_id"]) if r else None
        return (job, r) if r and job else None

    def pin(resume_id: int) -> None:
        if hit := find(resume_id):
            pin_dialog(*hit, cards.refresh)

    def show(resume_id: int) -> None:
        hit = find(resume_id)
        if not hit:
            return
        job, r = hit

        def look() -> tuple[Path | None, str]:
            file = pinned.local_version(job["id"], r)
            if not file:
                return None, ""
            if file == apply.docs_preview(job["id"], r["version"]):
                return file, f"From Google Docs, {file_time(file)}"
            return file, "The version Claude wrote" if file.suffix.lower() in (".html", ".htm") else "The file you added"

        def more(d: ui.dialog) -> None:
            ui.button("Pin for reuse", icon="push_pin", on_click=lambda: pin_dialog(job, r, cards.refresh)) \
                .props("flat").classes("ghost-btn")
            ui.button("Open job", icon="work", on_click=lambda: (d.close(), open_job(job["id"], refresh))) \
                .props("flat").classes("ghost-btn")
        link = r["drive_url"] or ""
        preview_dialog(f"{job['company'] or ''} – {job['title'] or ''}, v{r['version']}", look, link,
                       (lambda: apply.update_preview(job["id"], r["version"])) if pinned.is_doc(link) else None, more)
    table.on("pin", lambda e: pin(e.args))
    table.on("rowClick", lambda e: show(e.args[1]["id"]))

    def refresh() -> None:
        cards.refresh()
        table.rows = rows()
        table.update()

    def states() -> list[tuple[int, str]]:
        return [(p["id"], p["state"]) for p in pinned.all_pinned()]
    seen = {"v": states()}

    def watch() -> None:        # a copy finished; only redraw when something changed
        now = states()
        if now != seen["v"]:
            seen["v"] = now
            cards.refresh()
    ui.timer(1.5, watch)
    page_timer([refresh])


@ui.page("/runs")
def runs_page() -> None:
    frame("runs", "Runs", "Searches and résumé builds Claude has run for you.")
    with ui.row().classes("w-full gap-4 no-wrap items-start"):
        with ui.card().classes("glass col-8 q-pa-lg"):
            with ui.row().classes("w-full items-center"):
                ui.label("Live").classes("h-title text-lg")
                status = ui.label("").classes("muted text-sm")
                ui.space()
                cancel_btn = ui.button("Stop", icon="stop", on_click=runner.cancel).props("flat dense").classes("ghost-btn")
            log = ui.log(max_lines=2000).classes("console w-full q-mt-sm").style("height:56vh")
        with ui.column().classes("col gap-4"):
            with ui.card().classes("glass w-full q-pa-lg"):
                ui.label("Run a search").classes("h-title text-lg")
                ui.label("Uses the options in Settings › Search.").classes("muted text-sm")
                with ui.row().classes("gap-2 q-mt-sm"):
                    ui.button("Find jobs now", icon="travel_explore",
                              on_click=lambda: start(False)).classes("grad-btn")
                    ui.button("Dry run", icon="science", on_click=lambda: start(True)).props("flat").classes("ghost-btn")
                ui.label("A dry run finds and scores jobs but writes nothing.").classes("muted text-xs q-mt-xs")
            with ui.card().classes("glass w-full q-pa-lg"):
                ui.label("History").classes("h-title text-lg q-mb-sm")
                history_box = ui.column().classes("w-full gap-1")

    shown = {"n": 0, "run": None}

    def start(dry: bool) -> None:
        if runner.start("manual", runner.scan_prompt(config.load(), dry_run=dry)) is None:
            ui.notify("A run is already in progress.", type="warning")

    def history() -> None:
        history_box.clear()
        with history_box:
            for r in db.runs(15):
                icon, color = {"done": ("check_circle", "positive"), "failed": ("error", "negative"),
                               "running": ("autorenew", "info")}.get(r["status"], ("remove_circle", "grey"))
                with ui.expansion(f"{fmt_date(r['started_at'])} · {r['kind']}", icon=icon).classes("w-full") \
                        .props(f"dense header-class=text-{color}"):
                    ui.label(r["prompt"]).classes("muted text-xs")
                    safe.SafeMarkdown(r.get("summary") or "_No summary._").classes("text-sm")
                    if r.get("log_path"):
                        ui.button("Open full log", on_click=lambda _, p=r["log_path"]: open_path(p)) \
                            .props("flat dense no-caps").classes("text-primary")
            if not db.runs(1):
                ui.label("No runs yet.").classes("muted text-sm")

    def tick() -> None:
        run = runner.current()
        if run is not shown["run"]:
            shown.update(run=run, n=0)
            log.clear()
        if run:
            for kind, text in run.lines[shown["n"]:]:
                prefix = {"tool": "  ⚙ ", "error": "✖ ", "info": "● "}.get(kind, "")
                log.push(prefix + text)
            if len(run.lines) > shown["n"] and not run.active:
                history()
            shown["n"] = len(run.lines)
            elapsed = int(__import__("time").time() - run.started)
            status.text = f"{run.status} · {elapsed // 60}m {elapsed % 60:02d}s" + \
                          (f" · ${run.cost:.2f}" if run.cost else "")
            cancel_btn.set_visibility(run.active)
        else:
            status.text = "Idle"
            cancel_btn.set_visibility(False)
            if not shown["n"]:
                log.push("No run yet in this session. Click Find jobs now to start one.")
                shown["n"] = -1
        run_badge.refresh()
    history()
    ui.timer(1.0, tick)


@ui.page("/settings")
def settings_page(saved: str = "") -> None:
    frame("settings", "Settings", "What to look for, where to look, and when.")
    if saved.isdigit():
        ui.notify("Saved. You're ready to search." if saved == "0" else
                  f"Saved. {saved} field(s) marked TODO still need filling in.", type="positive" if saved == "0" else "warning")
    cfg = config.load()
    with ui.tabs().props("align=left no-caps inline-label indicator-color=primary").classes("w-full") as tabs:
        t_req = ui.tab("Requirements", icon="checklist")
        t_prof = ui.tab("Profile", icon="badge")
        t_hist = ui.tab("Work history", icon="history_edu")
        t_letter = ui.tab("Cover letter", icon="mail")
        t_search = ui.tab("Search", icon="travel_explore")
        t_sched = ui.tab("Schedule", icon="schedule")
        t_mail = ui.tab("Email", icon="outgoing_mail")
        t_setup = ui.tab("Setup check", icon="health_and_safety")
        t_adv = ui.tab("Advanced", icon="settings")
    with ui.tab_panels(tabs, value=t_setup if not cfg.get("setup_done") else t_req) \
            .classes("w-full bg-transparent").props("animated"):
        for tab, path, help_text in (
                (t_req, paths.REQUIREMENTS, "Target roles, deal-breakers, sources and your résumé header. Claude reads this "
                                            "file fresh on every run."),
                (t_prof, paths.PROFILE, "Where your master work history lives and the private rules every résumé must "
                                        "follow. This stays on this computer."),
                (t_hist, paths.HISTORY, "JobScout's own copy of your work history. Every résumé is written only from this, so "
                                        "the more detail the better.")):
            with ui.tab_panel(tab).classes("q-pa-none"):
                md_editor(path, help_text)
        with ui.tab_panel(t_letter).classes("q-pa-none"):
            letter_settings(cfg)
        with ui.tab_panel(t_search).classes("q-pa-none"):
            search_settings(cfg)
        with ui.tab_panel(t_sched).classes("q-pa-none"):
            schedule_settings(cfg)
        with ui.tab_panel(t_mail).classes("q-pa-none"):
            email_settings(cfg)
        with ui.tab_panel(t_setup).classes("q-pa-none"):
            setup_check()
        with ui.tab_panel(t_adv).classes("q-pa-none"):
            advanced_settings(cfg)


def md_editor(path: Path, help_text: str) -> None:
    with ui.card().classes("glass w-full q-pa-lg"):
        with ui.row().classes("w-full items-center"):
            ui.label(help_text).classes("muted col")
            import_button()
            if path == paths.HISTORY and not path.exists():
                return
            ui.button("Open in Notepad", icon="open_in_new", on_click=lambda: open_path(path)).props("flat dense") \
                .classes("ghost-btn")
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        ed = ui.codemirror(text, language="Markdown", theme="tokyoNight", line_wrapping=True) \
            .classes("w-full q-mt-md").style("height:58vh")
        todo = ui.label("").classes("text-warning text-sm")

        def count() -> None:
            n = system.todo_count(ed.value or "")
            todo.text = f"{n} TODO field(s) still to fill in." if n else ""
        count()

        def save() -> None:
            path.write_text(ed.value or "", encoding="utf-8")
            count()
            ui.notify(f"Saved {path.name}", type="positive")
        with ui.row().classes("w-full justify-end q-mt-sm"):
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")


def import_button(main: bool = False) -> None:
    ui.button("Import work history", icon="upload_file", on_click=lambda: ui.navigate.to("/import")) \
        .props("" if main else "flat dense").classes("grad-btn" if main else "ghost-btn")


# ───────────────────────────── work history import ─────────────────────────────

@ui.page("/import")
def import_page() -> None:
    frame("settings", "Import work history", "Fill in your settings from a document you already have. You review every "
                                             "change before it's saved.")

    def running() -> bool:
        run = runner.current()
        return bool(run and run.active and run.kind == "import")

    @ui.refreshable
    def body() -> None:
        with ui.column().classes("w-full gap-4").style("max-width:1200px"):
            if running():
                import_progress()
            elif importer.pending():
                import_review(body.refresh)
            else:
                import_source(body.refresh)
    body()
    state = {"running": running()}

    def tick() -> None:
        if running() != state["running"]:
            state["running"] = not state["running"]
            body.refresh()
            run_badge.refresh()
    ui.timer(1.0, tick)


def import_progress() -> None:
    with ui.card().classes("glass w-full q-pa-lg gap-3"):
        with ui.row().classes("items-center gap-3"):
            ui.spinner(size="28px")
            ui.label("Claude is reading your work history…").classes("h-title text-lg")
        ui.label("This usually takes a minute or two. You can leave this page and come back.").classes("muted")
        with ui.row().classes("gap-2"):
            ui.button("Watch live", icon="bolt", on_click=lambda: ui.navigate.to("/runs")).props("flat").classes("ghost-btn")
            ui.button("Stop", icon="stop", on_click=runner.cancel).props("flat").classes("ghost-btn")


def import_source(refresh: Callable[[], None]) -> None:
    run = runner.current()
    if run and run.kind == "import" and run.status == "failed":
        errors = [text for kind, text in run.lines if kind == "error"]
        with ui.card().classes("glass w-full q-pa-md"), ui.row().classes("items-center no-wrap gap-3"):
            ui.icon("error", color="negative", size="22px")
            ui.label(errors[-1] if errors else "The import didn't finish. See the Runs page for details.")

    def go(prepare: Callable[[], str]) -> None:
        now = runner.current()
        if now and now.active:
            ui.notify("A run is already in progress. Try again when it finishes.", type="warning")
            return
        try:
            prompt = prepare()
        except importer.ImportFailed as e:
            ui.notify(str(e), type="warning", multi_line=True)
            return
        runner.start("import", prompt)
        refresh()

    with ui.card().classes("glass w-full q-pa-lg gap-3"):
        ui.label("Where is your work history?").classes("h-title text-lg")
        ui.label("Use your most detailed document: a long, messy list of projects and results is better than a polished "
                 "one-page résumé. JobScout keeps its own copy.").classes("muted")
        with ui.row().classes("w-full items-center no-wrap gap-3 q-mt-sm"):
            link = ui.input("Google Docs link").props("outlined dense").classes("col")
            ui.button("Import", icon="auto_awesome", on_click=lambda: go(lambda: importer.prepare_doc(link.value or ""))) \
                .classes("grad-btn")
        ui.label("or").classes("muted self-center")
        ui.upload(label="Choose a file (PDF, text or Markdown)", auto_upload=True, max_files=1, max_file_size=15_000_000,
                  on_upload=lambda e: go(lambda: importer.prepare_file(e.name, e.content.read())),
                  on_rejected=lambda: ui.notify("Use one PDF, text or Markdown file under 15 MB.", type="warning")) \
            .props(f'flat bordered accept="{",".join(importer.FILE_TYPES)}"').classes("w-full")
        ui.label("Have a Word file? Open it in Google Docs and use its link.").classes("muted text-xs")
    last = importer.last_backup()
    if last:
        with ui.card().classes("glass w-full q-pa-md"), ui.row().classes("w-full items-center"):
            ui.label(f"Your settings from before {last:%b %d, %I:%M %p} are saved.").classes("muted col")

            def restore() -> None:
                importer.restore_previous()
                ui.notify("Previous settings restored. Restore again to undo that.", type="positive")
                refresh()
            ui.button("Restore previous", icon="history", on_click=restore).props("flat").classes("ghost-btn")


def diff_html(before: str, after: str) -> tuple[str, str]:
    """Both versions as HTML, with removed lines marked on the left and new lines on the right."""
    a, b = before.strip().splitlines(), after.strip().splitlines()
    left, right = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        cls = ("", "") if op == "equal" else (" del", " add")
        left += [f'<div class="dl{cls[0]}">{E(x) or "&nbsp;"}</div>' for x in a[i1:i2]]
        right += [f'<div class="dl{cls[1]}">{E(x) or "&nbsp;"}</div>' for x in b[j1:j2]]
    return "".join(left) or '<span class="muted">Nothing yet</span>', "".join(right)


def import_review(refresh: Callable[[], None]) -> None:
    draft = importer.load_draft()
    found = importer.changes(draft)
    with ui.card().classes("glass w-full q-pa-lg gap-2"):
        ui.label("Review before saving" if found else "Nothing new to import").classes("h-title text-lg")
        ui.label("Nothing has been saved yet. Tick what you want to keep: sections you've already filled in start "
                 "unticked. You can edit everything in Settings afterwards." if found else
                 "Your settings already match this document.").classes("muted")
        for w in importer.warnings(draft):
            with ui.row().classes("items-start no-wrap gap-2"):
                ui.icon("lightbulb", color="warning", size="18px").classes("q-mt-xs")
                ui.label(w).classes("text-sm")

    boxes: list[tuple[importer.Change, ui.checkbox]] = []
    for c in found:
        with ui.card().classes("glass w-full q-pa-md gap-2"):
            with ui.row().classes("w-full items-center"):
                boxes.append((c, ui.checkbox(c.title, value=c.selected).classes("text-weight-bold")))
                ui.space()
                ui.label("New" if c.selected else "Replaces what you have").classes("chip ok" if c.selected else "chip warn")
            if c.note:
                ui.label(c.note).classes("muted text-sm")
            left, right = diff_html(c.before, c.after)
            with ui.row().classes("w-full no-wrap gap-3 items-stretch"):
                for title, content in (("Now", left), ("After import", right)):
                    with ui.column().classes("col gap-1").style("min-width:0"):
                        ui.label(title).classes("section-h")
                        ui.html(f'<div class="diff">{content}</div>').classes("w-full")

    answers: dict[str, Callable[[], str]] = {}
    missing = importer.questions([c for c in found if c.selected])
    if missing:
        with ui.card().classes("glass w-full q-pa-lg gap-3"):
            ui.label("A few things only you know").classes("h-title text-lg")
            ui.label("JobScout needs these before it can search.").classes("muted")
            import_questions(missing, answers)

    def save() -> None:
        picked = [c for c, box in boxes if box.value]
        given = {k: get() for k, get in answers.items()}
        if not picked and not any(given.values()):
            ui.notify("Tick at least one section to save, or choose Discard.", type="warning")
            return
        try:
            importer.apply(picked, given)
        except importer.ImportFailed as e:
            ui.notify(str(e), type="warning", multi_line=True)
            return
        left = system.todo_count(paths.REQUIREMENTS.read_text(encoding="utf-8")) + \
            system.todo_count(paths.PROFILE.read_text(encoding="utf-8"))
        ui.navigate.to("/settings?saved=" + str(left))

    def cancel() -> None:
        importer.discard()
        ui.notify("Import discarded. Nothing was changed.")
        refresh()
    with ui.row().classes("w-full justify-end gap-2"):
        ui.button("Discard", on_click=cancel).props("flat").classes("ghost-btn")
        if found or missing:
            ui.button("Save to my settings", icon="save", on_click=save).classes("grad-btn")


def import_questions(missing: list[str], answers: dict[str, Callable[[], str]]) -> None:
    """Inputs for required requirements the document can't answer. Fills `answers` with label -> value getters."""
    left = list(missing)

    def take(start: str) -> str | None:
        label = next((x for x in left if x.lower().startswith(start)), None)
        if label:
            left.remove(label)
        return label

    where, salary, hourly, types = take("location / remote"), take("minimum base"), take("minimum hourly"), take("employment")
    kinds = None
    if where:
        with ui.row().classes("w-full items-center no-wrap gap-3"):
            place = ui.select(["Remote", "Hybrid", "On-site"], multiple=True, label="Where can you work?") \
                .props("outlined dense use-chips").classes("w-72")
            area = ui.input("Which area?", placeholder="e.g. anywhere in the US, or within 30 miles of Denver") \
                .props("outlined dense").classes("col")

        def where_value() -> str:
            spots = " or ".join(place.value or [])
            return f"{spots} ({area.value.strip()})" if spots and (area.value or "").strip() else spots
        answers[where] = where_value
    if types:
        kinds = ui.select(["Full-time", "Part-time", "Contract", "Contract-to-hire"], multiple=True,
                          label="Which job types?").props("outlined dense use-chips").classes("w-72")
        answers[types] = lambda: ", ".join(kinds.value or [])
    with ui.row().classes("w-full no-wrap gap-3"):
        contract_only = lambda: bool(kinds and kinds.value) and all(k == "Contract" for k in kinds.value)  # noqa: E731
        contract = lambda: kinds is None or any(k.startswith("Contract") for k in kinds.value or [])        # noqa: E731
        if salary:
            s_in = ui.input("Lowest yearly salary you'd accept", placeholder="e.g. $90K").props("outlined dense").classes("w-72")
            answers[salary] = lambda: s_in.value or ("n/a (contract work only)" if contract_only() else "")
            if kinds:
                s_in.bind_visibility_from(kinds, "value", backward=lambda _: not contract_only())
        if hourly:
            h_in = ui.input("Lowest hourly rate for contract work", placeholder="e.g. $50").props("outlined dense") \
                .classes("w-72")
            answers[hourly] = lambda: (h_in.value or "") if contract() else \
                ("n/a (not looking for contract work)" if kinds and kinds.value else "")
            if kinds:
                h_in.bind_visibility_from(kinds, "value", backward=lambda _: contract())
    for label in left:
        field = ui.input(label).props("outlined dense").classes("w-full")
        answers[label] = lambda field=field: field.value or ""


def letter_settings(cfg: dict[str, Any]) -> None:
    with ui.card().classes("glass w-full q-pa-lg gap-3"):
        ui.label("Your own cover letter").classes("section-h q-ma-none")
        ui.label("Paste it here once and use it for any job. {company} and {job title} are replaced with each job's own; "
                 "everything else stays word for word. When Claude writes a letter, it also uses this as a guide to your "
                 "tone.").classes("muted text-sm")
        text = ui.textarea(value=letters.own(),
                           placeholder="Dear {company} hiring team,\n\nI'm applying for the {job title} role…") \
            .props("outlined input-style='min-height:34vh'").classes("w-full")
        ui.separator().classes("q-my-sm")
        ui.label("When you click Apply").classes("section-h q-ma-none")
        first = ui.select(letters.MODES, value=cfg["letters"]["default"], label="Start with") \
            .props("outlined dense").classes("w-64")
        auto = ui.switch("Have Claude write a cover letter with every résumé it builds", value=cfg["letters"]["auto"])
        ui.label("Off: Claude writes one only when you ask. On: uses more of your Claude allowance.").classes("muted text-sm")

        def save() -> None:
            paths.LETTER.write_text(letters.clean(text.value) + "\n", encoding="utf-8")
            cfg["letters"] = {"default": first.value, "auto": bool(auto.value)}
            config.save(cfg)
            ui.notify("Cover letter settings saved", type="positive")
        with ui.row().classes("w-full justify-end"):
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")


def search_settings(cfg: dict[str, Any]) -> None:
    r = cfg["run"]
    with ui.card().classes("glass w-full q-pa-lg gap-4"):
        own_sources(cfg)
        ui.label("LinkedIn jobs are read only from the alert emails LinkedIn sends you: JobScout never opens linkedin.com. "
                 "Set up job alerts on each site to feed Gmail job alerts.").classes("muted text-sm")
        ui.separator().classes("q-my-sm")
        ui.label("Each run").classes("section-h")
        with ui.row().classes("gap-6 items-end"):
            mx = ui.number("Most résumés per run", value=r["max"], min=0, max=20).props("outlined dense").classes("w-48")
            mpd = ui.number("Most résumés per day", value=r.get("max_per_day", 10), min=0, max=50) \
                .props("outlined dense").classes("w-48").tooltip("Counts résumés built by searches today, scheduled or not")
            ms = ui.number("Build résumés for scores of at least", value=r["min_score"], min=0, max=100) \
                .props("outlined dense").classes("w-64")
            since = ui.select({"1d": "1 day", "2d": "2 days", "3d": "3 days", "7d": "1 week", "14d": "2 weeks"},
                              value=r["since"], label="Look back in email").props("outlined dense").classes("w-48")

        def save() -> None:
            cfg["run"] = {"max": int(mx.value or 0), "max_per_day": int(mpd.value or 0), "min_score": int(ms.value or 0),
                          "since": since.value,
                          "sources": cfg["run"]["sources"]}       # switched in the list above, saved right away
            config.save(cfg)
            ui.notify("Search settings saved", type="positive")
        with ui.row().classes("w-full justify-end"):
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")


SOURCE_ICONS = {"website": "language", "connector": "extension", "email": "mark_email_unread"}


def own_sources(cfg: dict[str, Any]) -> None:
    """Every source in one list: the built-in ones (switch, Try it, Edit) and the user's own (also Remove), and an Add
    source button. Changes are saved right away."""
    @ui.refreshable
    def listing() -> None:
        items = sources.custom(cfg)
        with ui.row().classes("w-full items-center"):
            ui.label("Sources").classes("section-h q-ma-none")
            ui.space()
            ui.button("Add source", icon="add", on_click=lambda: source_dialog(cfg, None, listing.refresh)) \
                .props("flat").classes("ghost-btn")
        for b in sources.BUILTIN:
            with ui.row().classes("w-full items-center no-wrap gap-3 q-py-xs"):
                ui.switch(value=b["id"] in cfg["run"]["sources"], on_change=lambda e, x=b: toggle_builtin(x, e.value)) \
                    .tooltip("Use it in searches")
                ui.icon(SOURCE_ICONS[b["type"]], size="20px").classes("muted")
                with ui.column().classes("gap-0 col").style("min-width:0"):
                    ui.label(b["name"]).classes("text-weight-bold")
                    ui.label(b["about"]).classes("muted text-sm ellipsis")
                ui.button("Try it", icon="science", on_click=lambda x=b: try_it(x)).props("flat dense no-caps") \
                    .classes("ghost-btn").tooltip("A dry run with only this source: it finds and scores, but saves nothing")
                ui.button(icon="edit", on_click=lambda x=b: builtin_dialog(x, listing.refresh)).props("flat round dense")
                ui.element("div").style("width:34px")         # where Remove is for the user's own sources
        for s in items:
            detail = {"website": urlsplit(s.get("url", "")).hostname or "", "email": ", ".join(s.get("senders", [])),
                      "connector": f"{s.get('connector', '')}: {len(s.get('tools', []))} tool(s)"}[s["type"]]
            with ui.row().classes("w-full items-center no-wrap gap-3 q-py-xs"):
                ui.switch(value=s.get("enabled", True), on_change=lambda e, x=s: toggle(x, e.value)) \
                    .tooltip("Use it in searches")
                ui.icon(SOURCE_ICONS[s["type"]], size="20px").classes("muted")
                with ui.column().classes("gap-0 col").style("min-width:0"):
                    ui.label(s["name"]).classes("text-weight-bold")
                    ui.label(f"{sources.TYPES[s['type']]} · {detail}").classes("muted text-sm ellipsis")
                ui.button("Try it", icon="science", on_click=lambda x=s: try_it(x)).props("flat dense no-caps") \
                    .classes("ghost-btn").tooltip("A dry run with only this source: it finds and scores, but saves nothing")
                ui.button(icon="edit", on_click=lambda x=s: source_dialog(cfg, x, listing.refresh)).props("flat round dense")
                ui.button(icon="delete", on_click=lambda x=s: remove(x)).props("flat round dense")

    def toggle_builtin(b: dict[str, Any], on: bool) -> None:
        rest = [x for x in cfg["run"]["sources"] if x != b["id"]]
        cfg["run"]["sources"] = [x["id"] for x in sources.BUILTIN if x["id"] in rest or (on and x["id"] == b["id"])]
        config.save(cfg)
        ui.notify(f"{b['name']} {'will' if on else 'won’t'} be searched", type="positive")

    def toggle(s: dict[str, Any], on: bool) -> None:
        s["enabled"] = on
        config.save(cfg)
        ui.notify(f"{s['name']} {'will' if on else 'won’t'} be searched", type="positive")

    def try_it(s: dict[str, Any]) -> None:
        if runner.start("manual", sources.try_prompt(s["id"])) is None:
            ui.notify("A run is already in progress.", type="warning")
        else:
            ui.navigate.to("/runs")

    def remove(s: dict[str, Any]) -> None:
        with top_dialog() as d, ui.card().classes("glass q-pa-lg gap-3"):
            ui.label(f"Remove {s['name']}?").classes("h-title text-lg")
            ui.label("Jobs it already found stay in JobScout.").classes("muted")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")

                def yes() -> None:
                    cfg["custom_sources"] = [x for x in sources.custom(cfg) if x["id"] != s["id"]]
                    config.save(cfg)
                    d.close()
                    listing.refresh()
                ui.button("Remove", icon="delete", on_click=yes).classes("grad-btn")
        d.open()
    listing()


def builtin_dialog(b: dict[str, Any], done: Callable[[], None]) -> None:
    """A built-in source has only one thing to set: its line in the Sources section of Requirements."""
    with top_dialog() as d, ui.card().classes("glass q-pa-lg gap-3").style("width:600px;max-width:92vw"):
        ui.label(b["name"]).classes("h-title text-xl")
        ui.label(b["about"]).classes("muted")
        box = ui.textarea(b["field"], value=sources.requirement(b["line"]), placeholder=b["placeholder"]) \
            .props("outlined dense autogrow").classes("w-full")
        ui.label(f"Saved in Requirements, under Sources › {b['line']}.").classes("muted text-sm")

        def save() -> None:
            sources.set_requirement(b["line"], box.value or "")
            d.close()
            done()
            ui.notify(f"{b['name']} saved", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")
    d.open()


def source_dialog(cfg: dict[str, Any], old: dict[str, Any] | None, done: Callable[[], None]) -> None:
    state: dict[str, Any] = {"type": (old or {}).get("type", "website"), "found": None, "busy": False}
    if old and old["type"] == "connector":
        state["found"] = [{"name": t, "description": "", "addable": sources.addable(t), "suggested": True}
                          for t in old.get("tools", [])]
    ticked: dict[str, Any] = {}
    o = old or {}
    vals = {"url": o.get("url", ""), "senders": ", ".join(o.get("senders", [])), "connector": o.get("connector", ""),
            "notes": o.get("notes", "")}      # kept while the form is redrawn

    def field(key: str, label: str, placeholder: str, area: bool = False) -> Any:
        f = (ui.textarea if area else ui.input)(label, value=vals[key], placeholder=placeholder,
                                                on_change=lambda e: vals.update({key: e.value}))
        return f.props("outlined dense" + (" autogrow" if area else "")).classes("w-full")

    with top_dialog() as d, ui.card().classes("glass q-pa-lg gap-3").style("width:640px;max-width:92vw"):
        ui.label("Edit source" if old else "Add a source").classes("h-title text-xl")
        kind = ui.toggle(sources.TYPES, value=state["type"], on_change=lambda e: (state.update(type=e.value), body.refresh())) \
            .props("no-caps unelevated" + (" disable" if old else ""))
        name = ui.input("Name", value=(old or {}).get("name", ""), placeholder="e.g. Working Nomads").props("outlined dense") \
            .classes("w-80")
        if old:
            name.props("readonly")

        @ui.refreshable
        def body() -> None:
            t = state["type"]
            if t == "website":
                ui.label("A page that lists jobs, already filtered the way you want if the site allows it. Claude reads it "
                         "signed out, like any visitor, and never signs in.").classes("muted text-sm")
                field("url", "Page address", "https://www.workingnomads.com/jobs?category=development")
            elif t == "email":
                ui.label("Alert emails from another job site. Set up the alerts on that site first; Claude finds them in "
                         "Gmail.").classes("muted text-sm")
                field("senders", "Sender address or domain", "e.g. jobs@theladders.com")
            else:
                ui.label("A job-search connector you've turned on at claude.ai › Settings › Connectors. JobScout lets "
                         "searches use only its tools that read: never ones that apply, message or change anything.") \
                    .classes("muted text-sm")
                with ui.row().classes("items-end gap-2 w-full"):
                    field("connector", "Connector name", "e.g. Dice").classes(remove="w-full", add="col")
                    ui.button("Find its tools", icon="search", on_click=find).props("flat" + (" disable" if state["busy"] else "")) \
                        .classes("ghost-btn")
                if state["busy"]:
                    with ui.row().classes("items-center gap-3"):
                        ui.spinner(size="22px")
                        ui.label("Asking Claude which tools this connector has… about 15 seconds.")
                elif state["found"] is not None:
                    ticked.clear()
                    for tool in state["found"]:
                        short = tool["name"].rsplit("__", 1)[-1]
                        with ui.row().classes("items-start no-wrap gap-2"):
                            box = ui.checkbox(short, value=tool["suggested"] and tool["addable"])
                            if tool["addable"]:
                                ticked[tool["name"]] = box
                            else:
                                box.props("disable")
                            note = tool["description"] if tool["addable"] else "Can't be used: it can change things."
                            if note:
                                ui.label(note).classes("muted text-sm q-pt-sm")
            field("notes", "Search terms and what to look for (optional)", 'e.g. "Staff Software Engineer", ".NET". '
                  "Only the Development category.", area=True)

        async def find() -> None:
            connector = vals["connector"].strip()
            state.update(busy=True)
            body.refresh()
            try:
                state["found"] = await background.io_bound(sources.find_tools, connector)
                if not name.value:
                    name.value = connector
            except sources.SourceError as e:
                with d:
                    ui.notify(str(e), type="warning", multi_line=True)
            finally:
                state["busy"] = False
                with d:
                    body.refresh()

        body()

        def save() -> None:
            t = state["type"]
            entry = {"type": t, "name": name.value, "enabled": o.get("enabled", True), "notes": vals["notes"]}
            if t == "website":
                entry["url"] = vals["url"]
            elif t == "email":
                entry["senders"] = vals["senders"]
            else:
                entry["connector"] = vals["connector"]
                entry["tools"] = [n for n, b in ticked.items() if b.value]
            try:
                clean = sources.clean(entry, cfg, editing=(old or {}).get("id", ""))
            except sources.SourceError as e:
                ui.notify(str(e), type="warning", multi_line=True)
                return
            items = sources.custom(cfg)
            cfg["custom_sources"] = [clean if x["id"] == clean["id"] else x for x in items] if old else items + [clean]
            config.save(cfg)
            d.close()
            done()
            ui.notify(f"{clean['name']} saved. Use Try it to see what it finds.", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=d.close).props("flat").classes("ghost-btn")
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")
    _ = kind
    d.open()


def email_settings(cfg: dict[str, Any]) -> None:
    with ui.card().classes("glass w-full q-pa-lg gap-4"):
        ui.label("Email yourself what a search found: the résumés with their Google Docs links, other good matches, what was "
                 "skipped and why, and anything that went wrong. It's sent from your own Gmail, even when this window is "
                 "closed.").classes("muted")
        with ui.row().classes("gap-4 items-end"):
            when = ui.select(mailer.WHEN, value=cfg["email"]["when"], label="Send the results").props("outlined dense") \
                .classes("w-72")
            only_new = ui.select({False: "Every run (a short note when nothing's new)",
                                  True: "Only when there's something new"}, value=bool(cfg["email"].get("only_new")),
                                 label="Which runs").props("outlined dense").classes("w-80")
        ui.label("A search that fails is always emailed. Next steps and unused résumés are included once a day.") \
            .classes("muted text-sm")
        to = ui.input("Send to", value=mailer.address(cfg)).props("outlined dense").classes("w-96")
        ui.label("Needs the Gmail connector. A separate Claude session does the sending, and it can only send JobScout's own "
                 "email to this address.").classes("muted text-sm")

        def save() -> bool:
            if not mailer.valid((to.value or "").strip()) and (when.value != "off" or to.value):
                ui.notify("Enter one email address, such as you@gmail.com.", type="warning")
                return False
            cfg["email"] = {"when": when.value, "to": (to.value or "").strip(), "only_new": bool(only_new.value)}
            config.save(cfg)
            return True

        async def test() -> None:
            if not (to.value and save()):
                ui.notify("Enter your email address first.", type="warning") if not to.value else None
                return
            test_btn.disable()
            status.text = "Sending… usually under half a minute."
            try:
                await background.io_bound(mailer.send_test)
                status.text = f"Sent to {to.value}. Check your phone."
            except mailer.MailError as e:
                status.text = str(e)
            finally:
                test_btn.enable()
        status = ui.label("").classes("text-sm")
        with ui.row().classes("w-full justify-end gap-2"):
            test_btn = ui.button("Send a test email", icon="send", on_click=test).props("flat").classes("ghost-btn")
            ui.button("Save", icon="save", on_click=lambda: save() and ui.notify("Email settings saved", type="positive")) \
                .classes("grad-btn")


def schedule_settings(cfg: dict[str, Any]) -> None:
    s = json.loads(json.dumps(cfg["schedule"]))           # edited here, saved with Save schedule

    def split_days(on: bool) -> None:
        """Setting each day separately starts from what the shared plan showed."""
        if on:
            s["day"] = {d: {"on": d in s["days"], "start": s["start"], "repeat": s["repeat"], "until": s["until"]}
                        for d in schedule.DAYS}
        else:
            s["days"] = [d for d in schedule.DAYS if s["day"].get(d, {}).get("on")] or s["days"]
        s["per_day"] = on
        plan.refresh()
        preview.refresh()

    def time_input(label: str, value: str, on: Callable[[str], None]) -> Any:
        t = ui.input(label, value=value, on_change=lambda e: on(e.value)).props("outlined dense mask=time").classes("w-28")
        with t.add_slot("append"):
            with ui.icon("access_time").classes("cursor-pointer"):
                with ui.menu():
                    ui.time().bind_value(t).props("dark format24h")
        return t

    def repeat_select(value: int, on: Callable[[int], None]) -> Any:
        return ui.select(schedule.REPEATS, value=value, label="Repeat", on_change=lambda e: on(int(e.value))) \
            .props("outlined dense options-dense").classes("w-44")

    with ui.card().classes("glass w-full q-pa-lg gap-4"):
        ui.label("Search automatically. Windows starts each search in the background, even when this window is closed. "
                 "Your PC needs to be on and awake, and you need to be signed in.").classes("muted")
        enabled = ui.switch("Search automatically", value=cfg["schedule"]["enabled"], on_change=lambda e: preview.refresh())

        @ui.refreshable
        def plan() -> None:
            ui.switch("Set each day separately", value=s["per_day"], on_change=lambda e: split_days(e.value))
            if not s["per_day"]:
                with ui.row().classes("gap-1"):
                    for d in schedule.DAYS:
                        ui.button(schedule.DAY_NAMES[d], on_click=lambda _, d=d: toggle_day(d)) \
                            .props(f"{'unelevated color=primary' if d in s['days'] else 'outline color=grey-7'} no-caps dense") \
                            .classes("q-px-sm").style("border-radius:10px;min-width:48px")
                with ui.row().classes("items-center gap-4"):
                    time_input("Start at", s["start"], lambda v: change(s, start=v))
                    repeat_select(s["repeat"], lambda v: (change(s, repeat=v), plan.refresh()))
                    if s["repeat"]:
                        time_input("Until", s["until"], lambda v: change(s, until=v))
                return
            for d in schedule.DAYS:
                row = s["day"][d]
                with ui.row().classes("items-center gap-4 no-wrap"):
                    ui.switch(schedule.DAY_NAMES[d], value=row["on"],
                              on_change=lambda e, r=row: (r.update(on=e.value), plan.refresh(), preview.refresh())) \
                        .classes("w-24")
                    if row["on"]:
                        time_input("Start at", row["start"], lambda v, r=row: change(r, start=v))
                        repeat_select(row["repeat"], lambda v, r=row: (change(r, repeat=v), plan.refresh()))
                        if row["repeat"]:
                            time_input("Until", row["until"], lambda v, r=row: change(r, until=v))
            ui.button("Copy Monday to Tue–Fri", icon="content_copy", on_click=copy_monday).props("flat dense no-caps") \
                .classes("ghost-btn")

        def toggle_day(d: str) -> None:
            s["days"] = [x for x in schedule.DAYS if (x in s["days"]) != (x == d)]
            plan.refresh()
            preview.refresh()

        def change(target: dict[str, Any], **values: Any) -> None:
            target.update(values)
            preview.refresh()

        def copy_monday() -> None:
            for d in ("TUE", "WED", "THU", "FRI"):
                s["day"][d] = dict(s["day"]["MON"])
            plan.refresh()
            preview.refresh()

        plan()

        @ui.refreshable
        def preview() -> None:
            with ui.column().classes("gap-1 q-mt-sm"):
                try:
                    lines = schedule.summary(s)
                    soon = schedule.upcoming(s)
                except schedule.ScheduleError as e:
                    ui.label(str(e)).classes("text-warning")
                    return
                for ln in lines[:-1]:
                    ui.label(ln).classes("text-sm")
                ui.label(lines[-1]).classes("muted text-sm")
                if enabled.value and soon:
                    ui.label("Next: " + ", ".join(f"{t:%a} {schedule.nice(t.hour * 60 + t.minute)}" for t in soon)) \
                        .classes("muted text-sm")
        preview()
        info = ui.label("").classes("muted text-sm")

        def show_info() -> None:
            found = system.tasks(fresh=True)
            info.text = ("In Windows: " + "; ".join(f"{t['name']}" + (f", next {datetime.fromisoformat(t['next']):%a %I:%M %p}"
                                                                     if t.get("next") else "") for t in found)
                         if found else "Nothing is scheduled in Windows.")
        show_info()

        def save() -> None:
            out = {**s, "enabled": enabled.value}
            try:
                if out["enabled"]:
                    schedule.groups(out)
            except schedule.ScheduleError as e:
                ui.notify(str(e), type="warning")
                return
            cfg["schedule"] = out
            config.save(cfg)
            ok, msg = system.schedule_apply(out) if out["enabled"] else system.schedule_clear()
            ui.notify("Schedule saved" if ok else f"Windows said: {msg}", type="positive" if ok else "negative",
                      multi_line=True)
            show_info()
            run_badge.refresh()
        with ui.row().classes("w-full justify-end"):
            ui.button("Save schedule", icon="save", on_click=save).classes("grad-btn")


@ui.refreshable
def setup_check() -> None:
    with ui.card().classes("glass w-full q-pa-lg gap-3"):
        ui.label("Everything JobScout needs, checked.").classes("h-title text-lg")
        for c in system.checks():
            with ui.row().classes("w-full items-center no-wrap gap-3 q-py-xs"):
                ui.icon("check_circle" if c["ok"] else "error", color="positive" if c["ok"] else "warning", size="22px")
                with ui.column().classes("gap-0 col"):
                    ui.label(c["name"]).classes("text-weight-medium")
                    ui.label(c["detail"]).classes("muted text-sm")
                if c.get("fix") == "import":
                    import_button(main=True)
                if c.get("fix") == "skill":
                    ui.button("Install skill", on_click=lambda: (system.install_skill(), setup_check.refresh(),
                                                                 ui.notify("Skill installed", type="positive"))) \
                        .classes("grad-btn")
        ui.separator()
        ui.label("Connectors").classes("section-h")
        ui.markdown("Job Scout reads **Gmail** job alerts and writes résumés to **Google Drive**, and can search "
                    "**Upwork** and **Indeed**. Turn these connectors on at **claude.ai → Settings → Connectors**, signed in with "
                    "the same account you use in Claude Code. A test run (Runs › Dry run) shows any that are missing.") \
            .classes("muted text-sm")
        ui.separator()
        with ui.row().classes("gap-2"):
            ui.button("Open data folder", icon="folder_open", on_click=lambda: open_path(paths.DATA)).props("flat") \
                .classes("ghost-btn")

            def legacy() -> None:
                n = ingest.import_legacy_tracker()
                ui.notify(f"Imported {n} jobs from tracker.csv", type="positive")
            if paths.LEGACY_TRACKER.exists():
                ui.button("Import old tracker.csv", icon="upload", on_click=legacy).props("flat").classes("ghost-btn")

            def done() -> None:
                cfg = config.load()
                cfg["setup_done"] = True
                config.save(cfg)
                ui.navigate.to("/")
            ui.button("I'm all set", icon="rocket_launch", on_click=done).classes("grad-btn")


def advanced_settings(cfg: dict[str, Any]) -> None:
    with ui.card().classes("glass w-full q-pa-lg gap-3"):
        native = ui.switch("Open as an app window (off: open in your browser)", value=cfg["app"]["native_window"])
        cpath = ui.input("Claude Code path (leave empty to find it automatically)", value=cfg["app"]["claude_path"]) \
            .props("outlined dense").classes("w-full")
        model = ui.input("Model (leave empty for your Claude Code default)", value=cfg["app"]["model"]) \
            .props("outlined dense").classes("w-96")
        ui.label("Tools a background run may use without asking").classes("section-h q-mt-md")
        ui.label("Kept narrow on purpose: job postings are untrusted text, so by default runs can't use a shell, send "
                 "email or messages, or write outside a few JobScout data folders. Adding tools here loosens that.").classes("muted text-sm")
        tools = ui.textarea(value="\n".join(cfg["allowed_tools"])).props("outlined autogrow").classes("w-full")

        def save() -> None:
            cfg["app"] = {"native_window": native.value, "claude_path": cpath.value or "", "model": model.value or ""}
            cfg["allowed_tools"] = [t.strip() for t in (tools.value or "").splitlines() if t.strip()]
            config.save(cfg)
            ui.notify("Saved. Window changes apply next launch.", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Reset tools", on_click=lambda: tools.set_value("\n".join(config.DEFAULT_TOOLS))).props("flat") \
                .classes("ghost-btn")
            ui.button("Save", icon="save", on_click=save).classes("grad-btn")


# ───────────────────────────── launch ─────────────────────────────

def launch(browser: bool = False) -> None:
    db.init()
    ingest.import_legacy_tracker() if not db.jobs() else None
    ingest.import_inbox()
    pinned.interrupted()
    app.on_startup(build_queue.open_app)
    app.on_shutdown(chat.close_all)
    app.add_static_files("/resume-files", str(paths.RESUMES))
    cfg = config.load()
    native = cfg["app"]["native_window"] and not browser
    if native:
        try:
            import webview  # noqa: F401
        except ImportError:
            native = False
    # Always bind to this PC only: there is no login, and NiceGUI's browser mode would listen on the whole network.
    kwargs: dict[str, Any] = dict(host="127.0.0.1", title="JobScout", dark=True, reload=False, favicon=str(paths.APP_DIR / "assets" / "jobscout.png"), show_welcome_message=False)
    if native:
        from nicegui import native as nn
        app.native.window_args["min_size"] = (1100, 700)
        app.native.window_args["background_color"] = "#070a12"
        kwargs |= dict(native=True, window_size=(1500, 950), port=nn.find_open_port())
    else:
        kwargs |= dict(port=8765)
    ui.run(**kwargs)
