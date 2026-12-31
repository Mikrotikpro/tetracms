"""What a theme may write, read from what came out of its templates, before the parts of the core are put in.

A reader of the source can be fooled (a comment in the middle of a tag); this reads the result. It is strict on purpose, so that a
browser cannot read it in another way: every `<` must be the start of a plainly written tag, comment or doctype; only listed tags
and attributes; no form, field, script, frame or raw-text element; no address that runs something.
"""
import html
import re

SPACE = r"[ \t\r\n\f]"
VALUE = r"""(?:"[^"<>]*"|'[^'<>]*'|[^ \t\r\n\f"'<>=`]+)"""
NAME = r"""[^ \t\r\n\f"'<>/=`]+"""
TAG = re.compile(rf"<(/?)([a-zA-Z][a-zA-Z0-9]*)((?:{SPACE}+{NAME}(?:{SPACE}*={SPACE}*{VALUE})?)*){SPACE}*/?>")
ATTRIBUTE = re.compile(rf"""({NAME})(?:{SPACE}*={SPACE}*({VALUE}))?""")
OTHER = re.compile(r"<!--[^<>]*-->|<!DOCTYPE html>", re.I)
HOLE = "\x02"  # the mark of a part of the core: only between tags

ALL = {"class", "id", "title", "lang", "dir", "role", "tabindex", "hidden", "translate", "itemprop", "itemscope", "itemtype"}
PICTURE = {"src", "srcset", "sizes", "width", "height", "type", "media"}
TAGS = {name: frozenset() for name in (
    "abbr address article aside b bdi bdo body br caption cite code dd dfn div dl dt em figcaption figure footer h1 h2 h3 h4 h5 h6 head header hr "
    "i kbd main mark nav p picture pre s samp section small span strong sub summary sup table tbody tfoot thead tr u ul var wbr").split()}
TAGS |= {
    "html": {"prefix"}, "a": {"href", "rel", "target", "hreflang", "download"}, "img": PICTURE | {"alt", "loading", "decoding", "fetchpriority"},
    "source": PICTURE, "link": {"rel", "href", "type", "sizes", "media", "as", "crossorigin"}, "meta": {"charset", "name", "content"},
    "ol": {"start", "reversed", "type"}, "li": {"value"}, "td": {"colspan", "rowspan", "headers"}, "th": {"colspan", "rowspan", "headers", "scope"},
    "col": {"span"}, "colgroup": {"span"}, "time": {"datetime"}, "del": {"datetime", "cite"}, "ins": {"datetime", "cite"},
    "blockquote": {"cite"}, "q": {"cite"}, "details": {"open", "name"},
}
ADDRESS = {"href", "src", "srcset", "cite"}
LOADED = {("img", "src"), ("img", "srcset"), ("source", "src"), ("source", "srcset"), ("link", "href")}  # fetched: this site only
SCHEMES = {"http", "https", "mailto", "tel"}
RELS = {"stylesheet", "icon", "preload", "apple-touch-icon"}
METAS = {"viewport", "theme-color", "color-scheme", "format-detection"}  # not robots or referrer: those decide for the whole site


def _address(tag, name, value):
    # As a browser reads it: entities first, then spaces and line ends do not count.
    plain = re.sub(r"[\x00-\x20]", "", html.unescape(value))
    if "\\" in plain:
        return False
    if plain.lower().startswith("data:image/"):
        return tag in ("img", "source")
    scheme = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", plain)
    if (tag, name) in LOADED:
        return not scheme and not plain.startswith("//") and (name != "srcset" or not re.search(r",\s*(?:[a-zA-Z][a-zA-Z0-9+.-]*:|//)", html.unescape(value)))
    return not scheme or scheme[1].lower() in SCHEMES


def _tag_problem(tag, attributes):
    if tag not in TAGS:
        return f"تگ <{tag}>"
    for found in ATTRIBUTE.finditer(attributes):
        name, value = found[1].lower(), found[2] or ""
        if value[:1] in "\"'":
            value = value[1:-1]
        if not (name in ALL or name in TAGS[tag] or re.fullmatch(r"(?:aria|data)-[a-z0-9-]+", name)):
            return f"ویژگی «{name[:30]}» در <{tag}>"
        if name in ADDRESS and not _address(tag, name, value):
            return f"آدرس «{name}» در <{tag}>"
        if tag == "link" and name == "rel" and not set(value.lower().split()) <= RELS:
            return f"rel=\"{value[:30]}\""
        if tag == "meta" and name == "name" and value.lower() not in METAS:
            return f"<meta name=\"{value[:30]}\">"
    return ""


def problem(out):
    """What in this output a theme may not write, or "". Linear: each `<` is matched once, and no part of a match holds another."""
    if "\x00" in out:
        return "حرف NUL"
    at = out.find("<")
    while at >= 0:
        found = TAG.match(out, at)
        if found:
            if wrong := _tag_problem(found[2].lower(), found[3]):
                return wrong
        else:
            found = OTHER.match(out, at)
            if not found:
                return "یک «<» که تگ کامل نیست: " + " ".join(out[at:at + 30].split())
        if HOLE in found[0]:
            return "بخشی از سایت داخل یک تگ"
        at = out.find("<", found.end())
    return ""
