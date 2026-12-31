import html
import re

import nh3

TAGS = {
    "p", "br", "hr", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s", "a", "img", "ul", "ol", "li",
    "blockquote", "pre", "code", "table", "thead", "tbody", "tr", "th", "td", "figure", "figcaption",
}
ATTRIBUTES = {
    "*": {"dir"},
    "a": {"href", "title"},
    "img": {"src", "alt", "width", "height"},
    "th": {"colspan", "rowspan", "scope"},
    "td": {"colspan", "rowspan"},
}


def clean_html(value):
    """Keep only what an article needs. Scripts, styles and event handlers never reach the database."""
    return nh3.clean(value or "", tags=TAGS, attributes=ATTRIBUTES, url_schemes={"http", "https", "mailto", "tel"},
                     link_rel="noopener")


def first_text(value, length):
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())
    return text if len(text) <= length else text[:length].rsplit(" ", 1)[0] + "…"
