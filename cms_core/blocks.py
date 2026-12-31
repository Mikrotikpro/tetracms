"""Block editor: the data of the blocks and the HTML made from them.

The stored body of an article or page stays the final HTML, so templates, search, the check of links and the places of pictures
need nothing new. A text with blocks (the column `blocks`, NULL = the classic editor) makes its body from them on every save.
The data is versioned JSON: {"v": 1, "blocks": [{"type": "heading", ...}]}. Markup stays readable when its classes are stripped.
"""
import json
import re

from django.core.exceptions import ValidationError
from django.utils.html import escape

from cms_core.base.html import clean_html

from . import registry

VERSION = 1
MOST = 300  # blocks in one text
MOST_CHARS = 1_000_000

_HREF = re.compile(r"(?:/(?![/\\])|#|https://|mailto:|tel:)[^\s\\\x00-\x1f\x7f]*\Z")
_PICTURE = re.compile(r"(?:/(?![/\\])|https://)[^\s\\\x00-\x1f\x7f]*\Z")
APARAT = re.compile(r"https://www\.aparat\.com/v/([A-Za-z0-9]+)/?\Z")

KINDS = {}  # type -> (name in the editor, render(block) -> HTML)


def block(kind, name, render):
    KINDS[kind] = (name, render)


def _text(data, name, default=""):
    value = data.get(name, default)
    if not isinstance(value, str):
        raise ValidationError("دادهٔ بلوک‌ها خراب است.")
    return value.replace("\r\n", "\n").replace("\x00", "")


def _lines(value):
    return "<br>".join(escape(line) for line in value.strip().split("\n"))


def _list(data, name):
    value = data.get(name, [])
    if not isinstance(value, list):
        raise ValidationError("دادهٔ بلوک‌ها خراب است.")
    return value


def _items(data):
    return [f"<li>{escape(line.strip())}</li>" for line in (x if isinstance(x, str) else "" for x in _list(data, "items")) if line.strip()]


def _html(data):
    """Cleaned like every classic text. A text that cleaning would only give rel="noopener" stays byte for byte: pages that came with the site
    were stored without it, and turning a page into blocks must not change it."""
    value = _text(data, "html")
    cleaned = clean_html(value)
    plain = lambda text: text.replace(' rel="noopener"', "")
    return value if plain(cleaned) == plain(value) else cleaned


def _heading(data):
    level = data.get("level") if data.get("level") in (2, 3, 4) else 2
    text = _text(data, "text").strip()
    return f"<h{level}>{escape(text)}</h{level}>" if text else ""


def _image(data):
    source = _text(data, "src")
    if not _PICTURE.match(source):
        return ""
    size = "".join(f' {name}="{value}"' for name in ("width", "height") if isinstance(value := data.get(name), int) and 0 < value < 20000)
    caption = _text(data, "caption").strip()
    return (f'<figure><img src="{escape(source)}" alt="{escape(_text(data, "alt").strip())}"{size}>'
            f'{f"<figcaption>{escape(caption)}</figcaption>" if caption else ""}</figure>')


def _bullets(data):
    items = _items(data)
    tag = "ol" if data.get("ordered") else "ul"
    return f"<{tag}>{''.join(items)}</{tag}>" if items else ""


def _checklist(data):
    items = _items(data)
    return f'<ul class="checklist">{"".join(items)}</ul>' if items else ""


def _table(data):
    rows = []
    for row in _list(data, "rows"):
        if not isinstance(row, list):
            raise ValidationError("دادهٔ بلوک‌ها خراب است.")
        cells = [cell if isinstance(cell, str) else "" for cell in row]
        if any(cell.strip() for cell in cells):
            rows.append(cells)
    if not rows:
        return ""
    head = bool(data.get("header")) and len(rows) > 1
    make = lambda row, tag: "<tr>" + "".join(f"<{tag}>{escape(cell.strip())}</{tag}>" for cell in row) + "</tr>"
    parts = [f"<thead>{make(rows[0], 'th')}</thead>"] if head else []
    parts.append("<tbody>" + "".join(make(row, "td") for row in rows[head:]) + "</tbody>")
    return f"<table>{''.join(parts)}</table>"


def _command(data):
    code = _text(data, "code").strip("\n")
    return f'<pre dir="ltr"><code>{escape(code)}</code></pre>' if code.strip() else ""


def _alert(data):
    text = _text(data, "text").strip()
    tone = "warn" if data.get("tone") == "warn" else "info"
    return f'<blockquote class="note note-{tone}"><p>{_lines(text)}</p></blockquote>' if text else ""


def _qa(data):
    parts = []
    for pair in _list(data, "items"):
        if not isinstance(pair, dict):
            raise ValidationError("دادهٔ بلوک‌ها خراب است.")
        question, answer = _text(pair, "q").strip(), _text(pair, "a").strip()
        if question and answer:
            parts.append(f'<h3 class="qa">{escape(question)}</h3><p>{_lines(answer)}</p>')
    return "".join(parts)


def _button(data):
    label, url = _text(data, "label").strip(), _text(data, "url").strip()
    return f'<p class="button"><a href="{escape(url)}" rel="noopener">{escape(label)}</a></p>' if label and _HREF.match(url) else ""


def _video(data):
    match = APARAT.match(_text(data, "url").strip())
    if not match:
        return ""
    title = escape(_text(data, "title").strip() or "ویدیو")
    return (f'<div class="embed"><iframe src="https://www.aparat.com/video/video/embed/videohash/{match[1]}/vt/frame" '
            f'title="{title}" loading="lazy" allowfullscreen></iframe></div>')


block("text", "متن", _html)
block("heading", "تیتر", _heading)
block("image", "عکس", _image)
block("list", "فهرست", _bullets)
block("checklist", "چک‌لیست", _checklist)
block("table", "جدول", _table)
block("command", "دستور", _command)
block("alert", "هشدار", _alert)
block("qa", "پرسش و پاسخ", _qa)
block("button", "دکمه", _button)
block("video", "ویدیو", _video)


def _cleaned(one):
    """HTML that a block carries is cleaned before it is stored: the editor of whoever opens the text loads it."""
    if one["type"] == "text" and "html" in one:
        return {**one, "html": _html(one)}
    if "out" in one:
        return {**one, "out": clean_html(one["out"] if isinstance(one["out"], str) else "")}
    return one


def check(data):
    """The data as stored, or a ValidationError. A block of a kind that nothing offers now is kept, its HTML cleaned."""
    if not isinstance(data, dict) or data.get("v") != VERSION or not isinstance(data.get("blocks"), list) or len(data["blocks"]) > MOST:
        raise ValidationError("دادهٔ بلوک‌ها خراب است.")
    for one in data["blocks"]:
        if not isinstance(one, dict) or not isinstance(one.get("type"), str):
            raise ValidationError("دادهٔ بلوک‌ها خراب است.")
    data = {**data, "blocks": [_cleaned(one) for one in data["blocks"]]}
    render(data)
    return data


def parse(text):
    if len(text) > MOST_CHARS:
        raise ValidationError("متن خیلی بلند است.")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise ValidationError("دادهٔ بلوک‌ها خراب است.")
    return check(data)


def render(data):
    parts = []
    for one in data["blocks"]:
        if found := KINDS.get(one["type"]):
            parts.append(found[1](one))
        else:  # an extension that is off: what it made last stays readable
            parts.append(clean_html(one.get("out") if isinstance(one.get("out"), str) else ""))
    return "\n".join(part for part in parts if part)


def of_html(html):
    """The blocks of a text that the classic editor wrote: one text block."""
    return {"v": VERSION, "blocks": [{"type": "text", "html": html}]}


# ---------- versions and the recycle bin: only texts with blocks get the extra field, so the versions of all others stay as they are

@registry.on("version.stored")
def keep_the_blocks(stored, item):
    if getattr(item, "blocks", None) is not None:
        (row,), _ = stored
        row["fields"]["blocks"] = item.blocks
    return stored


@registry.on("version.fill")
def bring_the_blocks(notes, item, stored):
    if hasattr(item, "blocks"):
        value = stored.get("blocks")
        try:
            item.blocks = None if value is None else check(value)
        except (ValidationError, TypeError, AttributeError):
            raise ValidationError({"body": "دادهٔ بلوک‌های این نسخه خواندنی نیست."})
    return notes
