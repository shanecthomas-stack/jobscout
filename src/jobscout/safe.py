"""Safe display of text that came from job postings: no scripts, no remote images, web links only."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote, urlsplit

import nh3
from nicegui import app, ui
from nicegui.elements.markdown import prepare_content

TAGS = nh3.ALLOWED_TAGS - {"img", "map", "area"}


def clean_markdown(text: str, extras: str = "fenced-code-blocks tables") -> str:
    """Markdown to HTML, keeping only harmless formatting and http(s)/mailto links.
    A list may start right under a line of text, as Claude often writes them."""
    return nh3.clean(prepare_content(text, f"{extras} cuddled-lists"), tags=TAGS, url_schemes={"http", "https", "mailto"},
                     set_tag_attribute_values={"a": {"target": "_blank"}})


class SafeMarkdown(ui.markdown):
    """ui.markdown with the rendered HTML sanitized (NiceGUI 2 passes raw HTML through)."""

    def _handle_content_change(self, content: str) -> None:
        html = clean_markdown(content, " ".join(self.extras))
        if self._props.get("innerHTML") != html:
            self._props["innerHTML"] = html
            self.update()


def catch_links() -> None:
    """In the app window, send every click on an outside link (e.g. in a job description) through open_link."""
    if not app.native.main_window:
        return
    ui.on("outside_link", lambda e: open_link(str(e.args)))
    ui.add_head_html("""<script>
        document.addEventListener("click", e => {
            const a = e.target.closest && e.target.closest("a[href]");
            if (a && /^https?:$/.test(a.protocol) && a.origin !== location.origin) {
                e.preventDefault();
                emitEvent("outside_link", a.href);
            }
        });
    </script>""")


def is_web_link(url: str) -> bool:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def browser_command(url: str) -> list[str] | None:
    """The user's default browser and its arguments for opening a link, from the Windows registry."""
    if os.name != "nt":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            prog_id = winreg.QueryValueEx(k, "ProgId")[0]
        command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command")
    except OSError:
        return None
    parts = [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', command)]
    if not parts or not Path(parts[0]).is_file() or not any("%1" in p for p in parts[1:]):
        return None
    url = quote(url, safe="%/:?#[]@!$&'()*+,;=~")       # no spaces or quotes: some browsers read the raw command line
    return [parts[0], *(p.replace("%1", url) for p in parts[1:])]


def open_link(url: str) -> None:
    """Open a job or résumé link in the user's browser. Refuses javascript: and other non-web links.

    From the app window the browser is started directly. Asking Windows to open the link lets installed apps such as
    LinkedIn's take it over.
    """
    if is_web_link(url):
        command = browser_command(url.strip()) if app.native.main_window else None
        try:
            if command:
                subprocess.Popen(command)
                return
        except OSError:
            pass
        ui.navigate.to(url.strip(), new_tab=True)
    else:
        ui.notify("This job's link isn't a web address, so it wasn't opened.", type="warning")
