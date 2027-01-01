"""Sanitizer for the bundled example-report HTML served by GET /api/dataset/samples/{id}/example-report.

Defence in depth next to the CSP sandbox and security headers (those stay): the HTML itself is made safe before it is
returned. The document skeleton is rebuilt here (escaped <title>, CSS from app.core.report_css) and only the body
fragment goes through nh3, a maintained Rust (ammonia) sanitizer, with a strict tag/attribute allow-list. Scripts,
event handlers, URLs (no <a>/<img>/<link>), forms, frames, objects, embeds, SVG/MathML, comments and inline `style`
attributes are all removed; <style> blocks survive only through the CSS allow-list sanitizer.
"""
import html
from html.parser import HTMLParser

import nh3

from app.core.report_css import sanitize_css

ALLOWED_TAGS = frozenset({
    "h1", "h2", "h3", "h4", "p", "div", "span", "em", "strong", "code", "pre", "br", "ul", "ol", "li",
    "table", "caption", "thead", "tbody", "tfoot", "tr", "th", "td",
})
# Removed together with their content (ammonia's default would only remove script/style content).
CLEAN_CONTENT_TAGS = frozenset({
    "script", "style", "head", "title", "noscript", "template", "iframe", "frame", "frameset", "object", "embed",
    "applet", "svg", "math", "form", "textarea", "select", "option", "button", "audio", "video", "canvas",
})
ALLOWED_ATTRIBUTES = {"*": {"class"}}
DEFAULT_TITLE = "Example report"
_MAX_TITLE_LENGTH = 200


class _HeadParts(HTMLParser):
    """Collects <style> text and the first <title> text. The stdlib parser treats style content as raw text up to
    </style>, so the CSS is taken verbatim and then handed to the CSS allow-list sanitizer (never trusted as-is)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.styles, self.title = [], None
        self._style_buffer, self._title_buffer = None, None

    def handle_starttag(self, tag, attrs):
        if tag == "style":
            self._style_buffer = []
        elif tag == "title" and self.title is None:
            self._title_buffer = []

    def handle_endtag(self, tag):
        if tag == "style" and self._style_buffer is not None:
            self.styles.append("".join(self._style_buffer))
            self._style_buffer = None
        elif tag == "title" and self._title_buffer is not None:
            self.title = "".join(self._title_buffer)
            self._title_buffer = None

    def handle_data(self, data):
        if self._style_buffer is not None:
            self._style_buffer.append(data)
        elif self._title_buffer is not None:
            self._title_buffer.append(data)


def sanitize_report_html(raw_html: str) -> str:
    """Returns a complete, safe HTML document built from `raw_html`. Call immediately before building the response."""
    parts = _HeadParts()
    parts.feed(raw_html)
    parts.close()
    css = "\n".join(filter(None, (sanitize_css(block) for block in parts.styles)))
    title = html.escape((parts.title or DEFAULT_TITLE).strip()[:_MAX_TITLE_LENGTH] or DEFAULT_TITLE, quote=True)
    body = nh3.clean(
        raw_html,
        tags=set(ALLOWED_TAGS),
        clean_content_tags=set(CLEAN_CONTENT_TAGS),
        attributes={tag: set(values) for tag, values in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(),
        link_rel=None,
        strip_comments=True,
    )
    style = f"<style>\n{css}\n</style>\n" if css else ""
    return (f'<!DOCTYPE html>\n<html>\n<head>\n<meta charset="utf-8">\n<title>{title}</title>\n{style}</head>\n'
            f"<body>\n{body}\n</body>\n</html>\n")
