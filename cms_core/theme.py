"""The look of the public site: the sheet /theme.css with what differs from static/css/site.css, and the pictures."""
import hashlib
import re
from functools import lru_cache

from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_safe

from . import state
from .models import Theme, hex_colour

COLOURS = {"ink": "ink", "ink2": "ink2", "paper": "paper", "gold": "gold", "orange": "or"}  # field -> variable in site.css
DEFAULTS = {name: Theme._meta.get_field(name).default for name in COLOURS}
READABLE = 4.5
YEAR = 365 * 24 * 3600


# ---------- colours

def rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def mix(one, two, share):
    """share = 0 gives the first colour, 1 the second."""
    return "#" + "".join(f"{round(a + (b - a) * share):02x}" for a, b in zip(rgb(one), rgb(two)))


def luminance(colour):
    red, green, blue = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (c / 255 for c in rgb(colour)))
    return .2126 * red + .7152 * green + .0722 * blue


def contrast(one, two):
    low, high = sorted((luminance(one), luminance(two)))
    return (high + .05) / (low + .05)


def soften(text, ground, share):
    """The text colour moved towards its ground by that share, or less if it would become hard to read."""
    while share > 0 and contrast(mix(text, ground, share), ground) < READABLE:
        share -= .02
    return mix(text, ground, max(share, 0))


def text_on(ground, *wished):
    """The first wished colour that can be read on the ground, otherwise near-black or white, whichever is clearer."""
    for colour in wished:
        if contrast(colour, ground) >= READABLE:
            return colour
    return max("#111111", "#ffffff", key=lambda colour: contrast(colour, ground))


def darken(colour, ground):
    """The same tint as a text on a light ground."""
    share = 0
    while share < 1 and contrast(mix(colour, "#000000", share), ground) < READABLE:
        share += .04
    return mix(colour, "#000000", min(share, 1))


def colours(theme):
    """The five colours. A value that did not come through the form and is no colour gives the default."""
    return {name: value.lower() if hex_colour.regex.search(value := str(getattr(theme, name))) else DEFAULTS[name] for name in COLOURS}


def variables(theme):
    """Variables of site.css that differ from it. Shades follow their colour; those of an unchanged colour stay as designed."""
    now = colours(theme)
    changed = {name for name in COLOURS if now[name] != DEFAULTS[name]}
    ink, ink2, paper, gold, orange = now.values()
    out = {COLOURS[name]: now[name] for name in COLOURS if name in changed}
    if "ink" in changed:
        out |= {"ink-top": ink + "f5", "night": mix(ink, "#000000", .4), "ink3": mix(ink, "#ffffff", .12)}
    if changed & {"ink", "paper"}:
        out |= {"mute": soften(ink, paper, .36), "soft": soften(paper, ink, .18),
                "line": mix(paper, ink, .14), "line2": mix(paper, ink, .17), "line3": mix(paper, ink, .27),
                "tint": mix(paper, ink, .06), "tint2": mix(paper, ink, .03), "tint3": mix(paper, ink, .07)}
    if changed & {"ink2", "paper"}:
        on = text_on(ink2, paper)
        out |= {"on-ink2": on, "soft-ink2": soften(on, ink2, .18), "fog-ink2": soften(on, ink2, .32)}
    if "gold" in changed:
        out |= {"gold-hi": mix(gold, "#ffffff", .2), "gold-lo": mix(gold, "#000000", .32), "on-gold": text_on(gold, "#1a1202"),
                "gold-bg": mix(gold, "#ffffff", .8), "gold-0": gold + "00", "gold-1": gold + "26", "gold-2": gold + "42",
                "glow": mix(gold, "#ffffff", .45) + "5c", "floor": mix(gold, "#000000", .55) + "26"}
    if changed & {"gold", "ink"}:
        out["ink-on-gold"] = text_on(gold, ink)
    if "orange" in changed:
        out |= {"or-hi": mix(orange, "#ffffff", .2), "or-2": mix(orange, "#ffffff", .1), "on-or": text_on(orange, "#1d0d00"),
                "or-dark": darken(orange, "#ffffff"), "or-dark2": darken(orange, "#ffffff")}
    if changed & {"orange", "ink"}:
        out["ink-on-or"] = text_on(mix(orange, "#ffffff", .1), ink)
    if changed & {"gold", "orange"}:
        out |= {"lamp1": mix(gold, "#ffffff", .3), "lamp2": mix(gold, orange, .35), "lamp3": mix(orange, "#000000", .3)}
    if changed & {"gold", "orange", "ink"}:
        out["on-lamp"] = text_on(mix(gold, orange, .35), ink)
    if theme.heading_font == Theme.Font.ALEXANDRIA:
        # Its letters are wider; at the size of Rubik the big title would leave the screen.
        out |= {"head": "var(--alt)", "hs": "min(4.8vw,12vh,4.1rem)", "hm": "min(8.4vw,3.4rem)"}
    return out


# ---------- the owner's own CSS

# A comment or a string that is never closed is taken to its end here (and refused below), so that no part is read twice.
_CSS_PIECES = re.compile(r"""/\*(?:.*?\*/|.*)|"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?|url\((?:\s*"[^"]*"\s*|\s*'[^']*'\s*|[^"'()]*)\)""", re.S | re.I)
_CLOSED = re.compile(r"""/\*.*\*/|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""", re.S)
_OWN = re.compile(r"/(?!/)[^\s\\\x00-\x1f]*|data:image/[^\s\\\x00-\x1f]*", re.I)
_OPEN = "یک گیومه، پرانتز یا توضیح بسته نشده است."


def css_problem(css):
    """Why this CSS is refused, or "". It may not fetch anything from another host, also not in disguise."""
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", css):  # form feed and a lone CR end a line, and with it a string
        return "یک حرف نامرئی در کد هست. آن را پاک کنید و دوباره بنویسید."
    rest, end, tail = [], 0, ""  # tail: the end of the declaration that is being written

    def keep(text):
        nonlocal tail
        rest.append(text)
        tail = (tail + text[-2000:])[-2000:]
        tail = tail[max(tail.rfind(mark) for mark in ";{}") + 1:]

    for piece in _CSS_PIECES.finditer(css):
        keep(css[end:piece.start()])
        end, word = piece.end(), piece[0]
        if word[:3].lower() == "url":
            address = word[4:-1].strip()
            if len(address) > 1 and address[0] == address[-1] and address[0] in "\"'":
                address = address[1:-1]
            if not _OWN.fullmatch(address.strip()):
                return "در url() فقط آدرس همین سایت (با / شروع شود) یا data:image/ مجاز است."
        elif not _CLOSED.fullmatch(word):
            return _OPEN
        elif word.startswith("/*"):
            keep(" ")
        elif "\\" in word and not re.search(r"content\s*:", tail, re.I):
            return "علامت \\ فقط در نوشتهٔ content مجاز است."
        else:
            keep(" '' ")
    plain = "".join(rest) + css[end:]
    if "\\" in plain:
        return "علامت \\ فقط در نوشتهٔ content مجاز است."
    if re.search(r"@import|url\s*\(|(?:image-set|\bsrc|\bimage)\s*\(", plain, re.I):
        return "آوردن فایل با @import، image-set یا url ناقص مجاز نیست."
    if re.search(r"""["']""", plain.replace("''", "")) or "/*" in plain or plain.count("{") != plain.count("}"):
        return _OPEN
    return ""


# ---------- the sheet

@lru_cache(maxsize=8)
def _sheet(values, custom):
    css = ":root{" + ";".join(f"--{name}:{value}" for name, value in values) + "}\n" if values else ""
    # Checked here too, whatever the table holds; the cache makes that once per change.
    css += "" if css_problem(custom) else custom
    return css, hashlib.sha256(css.encode()).hexdigest()[:12]


def sheet():
    """(css, its fingerprint). Built from checked values only, whatever the table holds."""
    theme = state.current().theme
    return _sheet(tuple(variables(theme).items()), theme.custom_css.replace("\r\n", "\n").strip())


def sheet_url():
    """"" while nothing differs from the design."""
    css, version = sheet()
    if state.current().once("look_preview", lambda: False):  # the visual editor: the sheet of what is being tried
        return reverse("look_preview_css", args=[version]) if css else ""
    return f"{reverse('theme_css')}?v={version}" if css else ""


@require_safe
def theme_css(request):
    css, version = sheet()
    answer = HttpResponse(css, content_type="text/css; charset=utf-8")
    # An old page may still ask for an older sheet: it gets the present one, but may not keep it under that name.
    fresh = request.GET.get("v") == version
    answer["Cache-Control"] = f"public, max-age={YEAR}, immutable" if fresh else "public, max-age=60"
    return answer


# ---------- pictures

def picture(name):
    """The uploaded picture of that field, or None when there is none or its file is gone."""
    file = getattr(state.current().theme, name)
    return file if file and file.storage.exists(file.name) else None


def logo():
    file = picture("logo")
    return file.url if file else ""


def icon():
    return reverse("site_icon") if picture("favicon") else ""


def share_image():
    file = picture("share_image")
    return settings.SITE_URL + (file.url if file else static("img/share.png"))


def search_logo():
    """Google wants a nearly square logo of at least 112 x 112."""
    theme, file = state.current().theme, picture("logo")
    sides = sorted((theme.logo_width or 0, theme.logo_height or 0))
    fits = file and sides[0] >= 112 and sides[1] <= sides[0] * 1.2
    return settings.SITE_URL + (file.url if fits else static("img/icon-512.png"))


@require_safe
def site_icon(request):
    """One address that never changes, whatever file is behind it."""
    file = picture("favicon")
    if not file:
        return redirect(static("img/icon-512.png"))
    answer = FileResponse(file.open(), content_type="image/png")
    answer["Cache-Control"] = "public, max-age=86400"
    return answer


@require_safe
def favicon_ico(request):
    return redirect("site_icon" if picture("favicon") else static("img/favicon.ico"))
