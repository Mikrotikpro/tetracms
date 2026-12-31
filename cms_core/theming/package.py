"""A theme as files: what a ZIP may hold, its theme.json, and the sample data that every page of it must be able to show.

    theme.json             {"name": "...", "id": "...", "version": "1.0.0", "theme_api": 1, "parent": null}
    templates/base.html    home.html are needed (or come from the parent); article, blog, page, tag, 404 are optional
    static/css, img, fonts
    screenshot.webp
"""
import io
import json
import re
import stat
import zipfile
from datetime import datetime, timezone

from django.conf import settings
from django.utils.safestring import mark_safe

from cms_core.theme import css_problem

from . import engine, output

API = 1
ID = re.compile(r"[a-z][a-z0-9_]{2,30}")
VERSION = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,2}")
RESERVED = {"builtin", "default", "core", "cms", "django", "static", "media", "preview", "theme", "themes"}  # and the parts of the site
MAX_ZIP = 5 * 1024 * 1024
MAX_TOTAL = 8 * 1024 * 1024
MAX_FILES = 150
MAX_CSS = 500_000  # one stylesheet
NEEDED = ("base.html", "home.html")
PAGES = NEEDED + ("article.html", "blog.html", "page.html", "tag.html", "404.html")
TYPES = {".html": "", ".css": "text/css; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp",
         ".woff2": "font/woff2", ".json": ""}
STATIC = re.compile(r"static/([a-z0-9_-]+/){0,3}[a-z0-9_.-]{1,80}\.(css|png|jpg|webp|woff2)")

Error = engine.ThemeError


def _magic(path, data):
    """A picture or font is what its name says."""
    return {".png": data.startswith(b"\x89PNG\r\n\x1a\n"), ".jpg": data.startswith(b"\xff\xd8\xff"),
            ".webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP", ".woff2": data.startswith(b"wOF2")}.get(path[path.rfind("."):], True)


def read_zip(data):
    """{path: bytes} of a ZIP, refused before anything large is unpacked."""
    if len(data) > MAX_ZIP:
        raise Error("فایل ZIP باید کمتر از ۵ مگابایت باشد.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        if len(entries) > MAX_FILES:
            raise Error("تعداد فایل‌های قالب بیش از حد است.")
        if sum(entry.file_size for entry in entries) > MAX_TOTAL:
            raise Error("حجم قالب بازشده بیش از حد است.")
        files, room = {}, MAX_TOTAL
        for entry in entries:
            name = entry.filename
            # Only these can be stopped while they unpack: bzip2 and lzma take the memory first and say the size after.
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise Error("فشرده‌سازی این ZIP پشتیبانی نمی‌شود. ZIP معمولی (Deflate) بسازید.")
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise Error("قالب نباید لینک نمادین داشته باشد.")
            if name in files or name.startswith("/") or "\\" in name or ".." in name.split("/") or "\x00" in name:
                raise Error(f"مسیر «{name[:80]}» مجاز نیست.")
            with archive.open(entry) as source:
                files[name] = source.read(room + 1)
            room -= len(files[name])
            if room < 0:
                raise Error("حجم قالب بازشده بیش از حد است.")
        return files
    except Error:
        raise
    except Exception:  # a damaged or protected archive
        raise Error("این فایل ZIP سالم نیست.") from None


def manifest(files, installed_from_zip=True):
    """theme.json, checked."""
    try:
        found = json.loads(files["theme.json"].decode("utf-8"))
        slug, version, name = found["id"], found["version"], found["name"]
    except (KeyError, ValueError, UnicodeError, TypeError, RecursionError):
        raise Error("فایل theme.json نیست یا ناقص است (id، version و name لازم است).") from None
    if not (isinstance(slug, str) and ID.fullmatch(slug)) or (installed_from_zip and (slug in RESERVED or slug in settings.PARTS)):
        raise Error("شناسهٔ قالب (id) مجاز نیست.")
    if not (isinstance(version, str) and VERSION.fullmatch(version)):
        raise Error("نسخهٔ قالب مثل 1.0.0 باشد.")
    if not (isinstance(name, str) and 0 < len(name) <= 80):
        raise Error("نام قالب لازم است.")
    if found.get("theme_api") != API:
        raise Error(f"این قالب برای نسخهٔ دیگری از سیستم ساخته شده است (theme_api باید {API} باشد).")
    parent = found.get("parent")
    if parent is not None and not (isinstance(parent, str) and ID.fullmatch(parent)):
        raise Error("والد قالب (parent) مجاز نیست.")
    return {"id": slug, "version": version, "name": name, "parent": parent}


def check_files(files):
    """Every file belongs to a known kind and is what its name says."""
    templates = {}
    for path, data in files.items():
        if path in ("theme.json", "screenshot.webp"):
            pass
        elif path.startswith("templates/") and path.endswith(".html"):
            try:
                templates[path.removeprefix("templates/")] = data.decode("utf-8")
            except UnicodeError:
                raise Error(f"«{path}» باید UTF-8 باشد.") from None
            continue
        elif not STATIC.fullmatch(path):
            raise Error(f"فایل «{path[:80]}» در قالب مجاز نیست. فقط قالب HTML، CSS، عکس و فونت (بدون جاوااسکریپت، SVG و پایتون).")
        if not _magic(path, data):
            raise Error(f"«{path}» آن چیزی نیست که نامش می‌گوید.")
        if path.endswith(".css"):
            if len(data) > MAX_CSS:
                raise Error(f"«{path}» خیلی بزرگ است.")
            try:
                problem = css_problem(data.decode("utf-8"))
            except UnicodeError:
                problem = "CSS باید UTF-8 باشد."
            if problem:
                raise Error(f"«{path}»: {problem}")
    return templates


def check_pages(own, parent):
    """What must exist, and the rule that the frame prints what the core needs on every page."""
    both = {**parent, **own}
    missing = [name for name in NEEDED if name not in both]
    if missing:
        raise Error("قالب این فایل‌ها را لازم دارد: " + "، ".join("templates/" + name for name in missing))
    base = both["base.html"]
    for name in ("page_head", "page_scripts", "content"):
        if not re.search(r"\{\{\s*%s\s*\}\}|\{%%\s*block\s+%s\s*%%\}" % (name, name), base):
            raise Error(f"base.html باید «{name}» را داشته باشد.")


def samples(static=lambda path: "/static/" + path):
    """The data of every page with invented words, for the trial rendering at installation."""
    item = {"title": "نمونه <b>", "url": "/sample/", "summary": "خلاصه", "category": {"name": "دسته", "url": "/blog/c/"},
            "image": {"url": "/media/a.webp", "alt": "", "width": 10, "height": 10}}
    common = {
        "t": _Anything(), "brand": "سایت", "teacher": "نویسنده", "logo": "", "site": {"support_url": "https://example.com"},
        "menu": {place: ({"label": "لینک", "href": "/a/", "external": False},) for place in ("desktop", "mobile", "footer")},
        "user": {"is_authenticated": False}, "urls": {"home": "/", "blog": "/blog/", "account": "/account/", "login": "/account/login/"},
        "cta": "/courses/", "path": "/", "messages": ({"text": "پیام", "tags": "info"},),
    }
    part = mark_safe(output.HOLE)  # stands for HTML of the core: a theme may print it only between tags
    common |= {"page_head": part, "page_scripts": part}
    moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
    pages = {
        "home.html": {"articles": (item,)},
        "article.html": {"article": {**item, "body": part, "is_published": True, "updated": moment, "video": ""},
                         "related": (item,), "tags": ({"name": "برچسب", "url": "/tag/a/"},), "extras": part},
        "blog.html": {"current": "", "heading": "آموزش", "categories": ({"name": "دسته", "url": "/blog/c/", "current": False},),
                      "items": (item,), "page": {"number": 1, "previous": "", "next": "?page=2"}},
        "page.html": {"page": {"title": "صفحه", "body": part, "is_published": True}},
        "tag.html": {"tag": "برچسب", "items": (item,), "page": {"number": 1, "previous": "", "next": ""}},
        "404.html": {},
        "base.html": {},
    }
    return {name: {**common, **data} for name, data in pages.items()}


class _Anything(dict):
    """A sample of the texts: every key answers."""

    def __missing__(self, key):
        return key


def trial(made, templates):
    """Every page renders with sample data."""
    data = samples()
    for name in PAGES:
        if name not in templates:
            continue
        try:
            engine.render(made, name, data[name], lambda path: "/static/" + path)
        except Exception as error:
            raise Error(f"«{name}» در آزمایش رندر خطا داد: {str(error)[:200]}") from None


def check(files, parent=None, installed_from_zip=True):
    """(manifest, engine) of a theme that may be installed. parent: (manifest, files) of the parent, or None."""
    info = manifest(files, installed_from_zip)
    if info["parent"] and not parent:
        raise Error(f"اول قالب والد «{info['parent']}» را نصب کنید.")
    if parent and parent[0]["parent"]:
        raise Error("قالب فرزند خودش نمی‌تواند والد باشد.")
    templates = check_files(files)
    theirs = check_files(parent[1]) if parent else {}
    check_pages(templates, theirs)
    made = engine.make([templates, theirs])
    trial(made, {**theirs, **templates})
    return info, made
