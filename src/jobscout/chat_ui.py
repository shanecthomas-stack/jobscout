"""The Ask Claude panel, on the right of every page. The conversations themselves are in chat.py."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Callable

from nicegui import app, ui

from . import chat, db, history, safe

CSS = """
.ask { position: fixed; top: 0; right: 0; bottom: 0; width: 430px; z-index: 6500; display: none; flex-direction: column;
  gap: 0; background: rgba(13, 17, 28, .985); border-left: 1px solid var(--line); box-shadow: -12px 0 40px rgba(0,0,0,.45); }
body.ask-open .ask { display: flex; }
body.ask-open .q-page-container { padding-right: 430px !important; }
body.ask-open .q-dialog__inner { right: 430px; }
body.ask-open .q-dialog__inner > div { max-width: 100% !important; }
body.ask-open .q-menu { z-index: 7000; }
body.ask-open .detail { width: min(980px, calc(100vw - 450px)) !important; }
body.ask-open .ask-open-btn { display: none; }
.ask-list { flex: 1 1 0; min-height: 0; overflow-y: auto; width: 100%; padding: 14px 16px; display: flex; flex-direction: column;
  gap: 12px; box-sizing: border-box; }
/* the app window turns text selection off everywhere else */
.ask-list { user-select: text; -webkit-user-select: text; } .ask-me, .ask-claude, .ask-error { cursor: text; }
.ask-list .q-btn { user-select: none; -webkit-user-select: none; }
.ask-me { align-self: flex-end; max-width: 88%; background: rgba(124,92,255,.24); border-radius: 14px 14px 4px 14px;
  padding: 8px 12px; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; }
.ask-claude { width: 100%; font-size: 14px; line-height: 1.5; overflow-wrap: anywhere; }
.ask-claude p { margin: 0 0 8px; } .ask-claude ul, .ask-claude ol { margin: 0 0 8px; padding-left: 20px; }
.ask-claude li { margin: 2px 0; } .ask-claude a { color: #a5b4fc; }
.ask-claude h1, .ask-claude h2, .ask-claude h3, .ask-claude h4 { font-size: 14.5px; line-height: 1.4; font-weight: 700;
  margin: 10px 0 4px; letter-spacing: 0; }
.ask-claude table { display: block; overflow-x: auto; border-collapse: collapse; margin-bottom: 8px; }
.ask-claude td, .ask-claude th { border: 1px solid var(--line); padding: 3px 7px; text-align: left; }
.ask-claude pre { white-space: pre-wrap; background: rgba(5,8,14,.7); border-radius: 10px; padding: 8px 10px; font-size: 12.5px; position: relative; }
.ask-pre-copy { position: absolute; top: 5px; right: 5px; border: 1px solid var(--line); border-radius: 8px; cursor: pointer;
  background: #1b2436; color: var(--text); font: 600 11px "Segoe UI", sans-serif; padding: 2px 8px; user-select: none; }
.ask-claude pre:has(.ask-pre-copy) { padding-top: 32px; }
.ask-error { width: 100%; box-sizing: border-box; background: rgba(248,113,113,.12); border-radius: 12px; padding: 8px 12px;
  font-size: 13px; overflow-wrap: anywhere; }
"""

# Job links in answers open the job here. The list follows new text unless the user has scrolled up.
SCRIPT = """<script>
document.addEventListener("click", e => {
    const a = e.target.closest && e.target.closest(".ask a[href^='#job-']");
    if (a) { e.preventDefault(); e.stopPropagation(); emitEvent("ask_open_job", a.getAttribute("href").slice(5)); }
}, true);
window.askScroll = force => { const l = document.querySelector(".ask-list");
    if (l && (force || l.scrollHeight - l.scrollTop - l.clientHeight < 160)) l.scrollTop = l.scrollHeight; };
// Copies formatted text for Google Docs or email, and plain text for everything else.
window.askCopy = async (plain, html) => {
    try {
        const item = {"text/plain": new Blob([plain], {type: "text/plain"})};
        if (html) item["text/html"] = new Blob([html], {type: "text/html"});
        await navigator.clipboard.write([new ClipboardItem(item)]);
        return true;
    } catch (_) {
        const t = document.createElement("textarea");
        t.value = plain; t.style.position = "fixed"; t.style.opacity = "0";
        document.querySelector(".ask").append(t); t.select();
        const ok = document.execCommand("copy");
        t.remove();
        return ok;
    }
};
window.askCopyAnswer = async (button, plain) => {
    const answer = button.closest(".ask-answer").querySelector(".ask-claude").cloneNode(true);
    answer.querySelectorAll(".ask-pre-copy").forEach(x => x.remove());
    answer.querySelectorAll("a[href^='#']").forEach(x => x.replaceWith(...x.childNodes));     // these only work in JobScout
    askSay(button.querySelector(".block") || button, await askCopy(plain, answer.innerHTML));
};
window.askSay = (e, ok) => { e.textContent = ok ? "Copied" : "Couldn't copy"; setTimeout(() => e.textContent = "Copy", 1500); };
window.askBlocks = () => document.querySelectorAll(".ask-answer pre").forEach(pre => {
    if (pre.querySelector(".ask-pre-copy")) return;
    const text = pre.textContent.replace(/\\n+$/, ""), b = document.createElement("button");
    b.className = "ask-pre-copy"; b.textContent = "Copy";
    b.onclick = async () => askSay(b, await askCopy(text));
    pre.append(b);
});
</script>"""

IDEAS = ["Which jobs should I apply to first, and why?", "Which applications need a follow-up?",
         "How could I get better matches from my searches?"]
JOB_IDEAS = ["Why did this job get this score?", "What's missing from my résumé for this job?",
             "What are they likely to ask me in an interview?"]


def open_button() -> None:
    ui.button("Ask Claude", icon="forum", on_click=lambda: ui.context.client.ask_open()).props("flat") \
        .classes("ghost-btn ask-open-btn")


def viewing(job_id: int | None) -> None:
    """Tell the panel which job is open on this page."""
    ui.context.client.viewing_job = job_id


def panel(page: str, open_job: Callable[[int], None]) -> None:
    client = ui.context.client
    client.viewing_job = None
    ui.add_css(CSS)
    ui.add_body_html(SCRIPT)
    state: dict[str, Any] = {"chat": None, "shown": None, "open": False, "live": None, "job": None}

    def remember() -> None:
        """So this window keeps its chat when the page changes."""
        if client.has_socket_connection:
            app.storage.tab["ask"] = {"chat": state["chat"], "open": state["open"]}

    def show(open_: bool = True) -> None:
        state["open"] = open_
        ui.run_javascript(f"document.body.classList.toggle('ask-open', {str(open_).lower()});"
                          + ("askScroll(true);" if open_ else ""))
        remember()
        if open_:
            history.prepare()
            box.run_method("focus")
            tick()

    def pick(chat_id: int | None) -> None:
        state.update(chat=chat_id, shown=None)
        remember()
        tick()
        ui.run_javascript("askScroll(true)")

    def job() -> dict[str, Any] | None:
        return db.job(client.viewing_job) if client.viewing_job else None

    def ask(text: str) -> None:
        if not text.strip():
            return
        j = job()
        where = f"The user is on the {page} page." + (
            f" Open job: id {j['id']}, {j['company']}: {j['title']}." if j else " No job is open.")
        chat_id = chat.send(state["chat"], text, where)
        if chat_id is None:
            ui.notify("Claude is still answering. Wait for it, or press Stop.", type="warning")
            return
        box.value = ""
        pick(chat_id)

    def history_menu() -> None:
        menu.clear()
        with menu, ui.column().classes("gap-0 q-pa-sm").style("width:380px;max-height:60vh;overflow-y:auto;flex-wrap:nowrap"):
            saved = chat.chats()
            if not saved:
                ui.label("No chats yet.").classes("muted q-pa-sm")
            for c in saved:
                with ui.row().classes("w-full items-center no-wrap gap-1"):
                    ui.button(c["title"], on_click=lambda _, i=c["id"]: (menu.close(), pick(i))) \
                        .props(f"flat dense no-caps align=left {'color=primary' if c['id'] == state['chat'] else 'color=white'}") \
                        .classes("col ellipsis").tooltip(f"{when(c['updated_at'])} · {c['title']}")
                    ui.button(icon="delete_outline", on_click=lambda _, i=c["id"]: remove(i)) \
                        .props("flat round dense size=sm color=grey").tooltip("Delete this chat")

    def remove(chat_id: int) -> None:
        chat.delete(chat_id)
        if state["chat"] == chat_id:
            pick(None)
        history_menu()

    with ui.element("div").classes("ask"):
        with ui.row().classes("w-full items-center no-wrap gap-1 q-pa-sm").style("border-bottom:1px solid var(--line)"):
            ui.icon("forum", color="primary", size="20px").classes("q-ml-sm")
            title = ui.label("Ask Claude").classes("h-title col ellipsis q-ml-xs")
            with ui.button(icon="history").props("flat round dense").tooltip("Earlier chats"):
                menu = ui.menu().props("anchor='bottom right' self='top right'")
                menu.on("before-show", history_menu)
            ui.button(icon="add_comment", on_click=lambda: (pick(None), box.run_method("focus"))).props("flat round dense") \
                .tooltip("New chat")
            ui.button(icon="psychology", on_click=lambda: notes_dialog()).props("flat round dense") \
                .tooltip("What Claude remembers")
            ui.button(icon="close", on_click=lambda: show(False)).props("flat round dense").tooltip("Close")
        messages = ui.element("div").classes("ask-list")
        with ui.column().classes("w-full gap-1 q-pa-md").style("border-top:1px solid var(--line)"):
            about = ui.label("").classes("chip acc ellipsis").style("max-width:100%")
            with ui.row().classes("w-full items-end no-wrap gap-2"):
                box = ui.textarea(placeholder="Ask about your jobs, résumés or settings") \
                    .props("outlined dense autogrow input-style='max-height:180px'").classes("col")
                send = ui.button(icon="send", on_click=lambda: ask(box.value or "")).props("round dense").classes("grad-btn")
                stop = ui.button(icon="stop", on_click=lambda: state["chat"] and chat.stop(state["chat"])) \
                    .props("round dense").classes("ghost-btn").tooltip("Stop")
            ui.label("Claude can look things up but can't change anything. Uses your Claude plan's limits.") \
                .classes("muted text-xs")
    # Enter sends and Shift+Enter starts a new line. The text comes with the event, as the last keys may not have synced yet.
    box.on("keydown.enter", lambda e: ask(str(e.args or "")),
           js_handler="(e) => { if (!e.shiftKey && !e.isComposing) { e.preventDefault(); emit(e.target.value); } }")

    def draw() -> None:
        """All saved messages, then the answer being written."""
        messages.clear()
        state["live"] = None
        items = chat.messages(state["chat"]) if state["chat"] else []
        j = job()
        with messages:
            if not items:
                ui.label("Ask anything about your search").classes("h-title text-lg q-mt-md")
                ui.label("Claude can read your tracked jobs, résumés, work history, settings and earlier chats.") \
                    .classes("muted text-sm")
                for idea in (JOB_IDEAS if j else IDEAS):
                    ui.button(idea, on_click=lambda _, i=idea: ask(i)).props("flat no-caps align=left").classes("ghost-btn w-full")
            for m in items:
                if m["role"] == "user":
                    ui.label(m["text"]).classes("ask-me").tooltip(when(m["at"]))
                elif m["role"] == "error":
                    ui.label(m["text"]).classes("ask-error")
                else:
                    with ui.element("div").classes("ask-answer w-full"):
                        safe.SafeMarkdown(m["text"]).classes("ask-claude")
                        ui.button("Copy", icon="content_copy").props("flat dense no-caps size=sm color=grey-5") \
                            .on("click", js_handler=f"(e) => askCopyAnswer(e.currentTarget, {json.dumps(plain_text(m['text']))})")
            if state["chat"] and chat.session(state["chat"]).working:
                answer = safe.SafeMarkdown("").classes("ask-claude")
                with ui.row().classes("items-center gap-2") as busy:
                    ui.spinner("dots", size="22px")
                    doing = ui.label("").classes("muted text-sm")
                state["live"] = (answer, busy, doing)

    def tick() -> None:
        if not state["open"]:
            return
        saved = chat.get(state["chat"]) if state["chat"] else None
        if state["chat"] and not saved:                 # deleted in another window
            state["chat"] = None
            remember()
        s = chat.session(state["chat"]) if state["chat"] else None
        working = bool(s and s.working)
        j = job()
        now = (state["chat"], working, saved and message_count(state["chat"]), j and not saved and j["id"])
        if now != state["shown"]:
            state["shown"] = now
            draw()
            title.text = saved["title"] if saved else "Ask Claude"
            send.set_visibility(not working)
            stop.set_visibility(working)
            ui.run_javascript("setTimeout(() => { askBlocks(); askScroll(); }, 60)")
        if (j and j["id"]) != state["job"] or not about.text:
            state["job"] = j and j["id"]
            about.text = f"About: {j['company']}: {j['title']}" if j else " "
            about.set_visibility(bool(j))
        if s and state["live"]:
            answer, busy, doing = state["live"]
            if answer.content != s.text:
                answer.set_content(s.text)
                ui.run_javascript("setTimeout(() => askScroll(), 60)")
            doing.text = s.activity
            busy.set_visibility(bool(s.activity) or not s.text)

    def opened(e: Any) -> None:
        if str(e.args).isdigit() and db.job(int(e.args)):
            open_job(int(e.args))
        else:
            ui.notify("That job isn't in JobScout any more.", type="warning")
    ui.on("ask_open_job", opened)
    client.ask_open = show

    async def restore() -> None:
        await client.connected()
        recent = chat.chats(1)
        kept = app.storage.tab.get("ask") or {"chat": recent[0]["id"] if recent else None, "open": False}
        state["chat"] = kept["chat"]
        if kept["open"]:
            show()
    ui.timer(0.05, restore, once=True)
    ui.timer(0.25, tick)


def plain_text(markdown: str) -> str:
    """An answer as plain text to paste: its lists kept, without bold marks, code fences or links that only work here."""
    text = re.sub(r"\[([^\]]+)\]\(#job-\d+\)", r"\1", markdown)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"^[ \t]*```.*\n?", "", text, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    return re.sub(r"^#{1,6} +", "", text, flags=re.M).strip()


def message_count(chat_id: int) -> int:
    with db.connect() as con:
        return con.execute("SELECT COUNT(*) FROM chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0]


def when(at: str) -> str:
    return f"{datetime.fromisoformat(at):%b %d, %I:%M %p}"


def notes_dialog() -> None:
    with ui.context.client.content:
        dlg = ui.dialog()

    @ui.refreshable
    def items() -> None:
        found = chat.notes()
        if not found:
            ui.label("Nothing yet. Claude adds a note when you tell it something lasting, such as a preference or a goal.") \
                .classes("muted")
        for n in found:
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.label(n["text"]).classes("col text-sm").tooltip(when(n["at"]))
                ui.button(icon="delete_outline", on_click=lambda _, i=n["id"]: (chat.delete_note(i), items.refresh())) \
                    .props("flat round dense size=sm color=grey").tooltip("Forget this")

    def add() -> None:
        try:
            chat.add_note(new.value or "")
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        new.value = ""
        items.refresh()
    with dlg.props("allow-focus-outside"), ui.card().classes("glass q-pa-lg gap-3").style("width:min(620px,92vw);background:var(--panel-solid)"):
        ui.label("What Claude remembers").classes("h-title text-lg")
        ui.label("Claude gets these notes in every chat. Delete any that are wrong, or add your own.").classes("muted text-sm")
        items()
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            new = ui.input(placeholder="Add a note").props("outlined dense").classes("col").on("keydown.enter", add)
            ui.button("Add", on_click=add).props("flat").classes("ghost-btn")
        with ui.row().classes("w-full justify-end"):
            ui.button("Done", on_click=dlg.close).classes("grad-btn")
    dlg.on("hide", dlg.delete)
    dlg.open()
