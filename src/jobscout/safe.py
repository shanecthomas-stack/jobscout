"""Safe display of text that came from job postings: no scripts, no remote images, web links only."""
from __future__ import annotations

from urllib.parse import urlsplit

import nh3
from nicegui import ui
from nicegui.elements.markdown import prepare_content

TAGS = nh3.ALLOWED_TAGS - {"img", "map", "area"}


def clean_markdown(text: str, extras: str = "fenced-code-blocks tables") -> str:
    """Markdown to HTML, keeping only harmless formatting and http(s)/mailto links."""
    return nh3.clean(prepare_content(text, extras), tags=TAGS, url_schemes={"http", "https", "mailto"})


class SafeMarkdown(ui.markdown):
    """ui.markdown with the rendered HTML sanitized (NiceGUI 2 passes raw HTML through)."""

    def _handle_content_change(self, content: str) -> None:
        html = clean_markdown(content, " ".join(self.extras))
        if self._props.get("innerHTML") != html:
            self._props["innerHTML"] = html
            self.update()


def is_web_link(url: str) -> bool:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def open_link(url: str) -> None:
    """Open a job or résumé link in a new tab. Refuses javascript: and other non-web links."""
    if is_web_link(url):
        ui.navigate.to(url.strip(), new_tab=True)
    else:
        ui.notify("This job's link isn't a web address, so it wasn't opened.", type="warning")
