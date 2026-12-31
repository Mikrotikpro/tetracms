"""Which theme shows the public site, how a page of an installed theme is made, and installing, switching and previewing.

The built-in look (the templates of the core and of the parts) is the theme with the key "". While it is chosen, render() below is
exactly Django's render(). An installed theme is a package of plain templates, CSS and pictures: it runs in its own engine
(cms_core/theming/engine.py), sees only plain values, and runs no code. Whatever it cannot show (and every page about an account or
money) stays with the core.
"""
import base64
import json
import logging
import re
import uuid
from contextvars import ContextVar
from functools import lru_cache
from types import SimpleNamespace

from django.conf import settings
from django.contrib import messages as django_messages
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import render as django_render
from django.template import engines
from django.template.context import make_context
from django.template.engine import Engine
from django.templatetags.static import static
from django.urls import Resolver404, resolve, reverse
from django.utils.html import format_html
from django.utils.safestring import SafeData, mark_safe
from django.views.decorators.http import require_safe

from cms_core.base.middleware import policy
from cms_core.base.published import published_articles

from . import registry, state, theme
from .models import Theme, ThemeDraft, ThemeFile, ThemePackage
from .packages import gate
from .packages.format import numbers
from .theming import engine as themes_engine
from .theming import package

log = logging.getLogger("cms")
BUILTIN, DEFAULT = "", "default"
BUILTIN_NAME = "ظاهر اصلی سایت"
CUSTOM = "_custom"  # the end of the id of the child theme that the code editor writes; no uploaded theme may have it
FOLDER = settings.BASE_DIR / "themes"
_preview = ContextVar("theme_preview", default=None)
DRAFT = "code-"  # a preview key: the saved draft of the code editor for that parent
MARK = "<!--part:{}-->"
SHELL = {"_shell.html": "{% extends \"base.html\" %}{% block content %}{{ shell }}{% endblock %}"}


class Loaded:
    def __init__(self, info, files, made, inherited=None):
        self.info, self.files, self.engine = info, files, made
        self.inherited = inherited or {}  # {path: "slug@version" of the parent} for static files that only the parent has
        self.names = {name.removeprefix("templates/") for name in files if name.startswith("templates/")}

    def has(self, path):
        return path in self.files


# ---------- what there is

def folder_files(key):
    """The files of a theme that ships with the program."""
    root = FOLDER / key
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def unpack(stored):
    try:
        return {name: base64.b64decode(data, validate=True) for name, data in stored.items()}
    except (AttributeError, TypeError, ValueError):
        raise themes_engine.ThemeError("فایل‌های این قالب خراب است.") from None


def split(key):
    slug, _, version = key.partition("@")
    return slug, version


def row_of(key):
    slug, version = split(key)
    return ThemePackage.objects.filter(slug=slug, version=version).first()


def newest(slug):
    rows = sorted((row for row in ThemePackage.objects.filter(slug=slug) if package.VERSION.fullmatch(row.version)),
                  key=lambda row: [int(part) for part in row.version.split(".")])
    return rows[-1] if rows else None


def parent_files(slug):
    """(key, files) of the theme that a child names as its parent: the newest installed version, or the default folder."""
    if slug == DEFAULT:
        files = folder_files(DEFAULT)
        return f"{DEFAULT}@{package.manifest(files, installed_from_zip=False)['version']}", files
    above = newest(slug)
    if not above:
        raise themes_engine.ThemeError(f"قالب والد «{slug}» نصب نیست.")
    return f"{above.slug}@{above.version}", unpack(above.files)


def raw(key):
    """(files, files of the parent or None) of a theme, or ThemeError."""
    if key == DEFAULT:
        return folder_files(DEFAULT), None
    if key.startswith(DRAFT):
        from . import theme_editor  # the other direction of its import of this module

        base = theme_editor.base_of(key.removeprefix(DRAFT))["slug"]
        return theme_editor.assemble(base, theme_editor.overrides(base)), parent_files(base)[1]
    row = row_of(key)
    if not row:
        raise themes_engine.ThemeError("این قالب نصب نیست.")
    files = unpack(row.files)
    parent = package.manifest(files)["parent"]
    return (files, parent_files(parent)[1]) if parent else (files, None)


def built(files, parent):
    """(manifest, engine) after all checks. ThemeError when the package breaks a rule."""
    info = package.manifest(files, installed_from_zip=False)
    templates = package.check_files(files)
    theirs = package.check_files(parent) if parent else {}
    package.check_pages(templates, theirs)
    made = themes_engine.make([templates, theirs, SHELL])
    return info, made


@lru_cache(maxsize=4)
def _cached(key, stamp):
    files, parent = raw(key)
    info, made = built(files, parent)
    return loaded_of(info, files, parent, made)


def loaded_of(info, files, parent, made):
    inherited = {}
    if parent:
        above = parent_files(info["parent"])[0]
        inherited = {path: above for path in parent if path.startswith("static/") and path not in files}
    return Loaded(info, {**(parent or {}), **files}, made, inherited)


def load(key):
    """The checked theme of this key. Built once per process and again when its rows change."""
    if key.startswith(DRAFT):  # changes with every save, and only its author sees it
        files, parent = raw(key)
        info, made = built(files, parent)
        return loaded_of(info, files, parent, made)
    if key == DEFAULT:
        stamp = max(path.stat().st_mtime_ns for path in (FOLDER / DEFAULT).rglob("*"))
    else:
        slug, version = split(key)
        row = ThemePackage.objects.filter(slug=slug, version=version).values_list("pk", "installed_at").first()
        if not row:
            raise themes_engine.ThemeError("این قالب نصب نیست.")
        stamp = (row, tuple(ThemePackage.objects.order_by("pk").values_list("pk", "installed_at")))  # also the parent
    return _cached(key, str(stamp))


def available():
    """[{key, name, version, parent}] of every theme of the site, the built-in one first."""
    info = package.manifest(folder_files(DEFAULT), installed_from_zip=False)
    found = [{"key": BUILTIN, "name": BUILTIN_NAME, "version": "", "parent": ""},
             {"key": DEFAULT, "name": info["name"], "version": info["version"], "parent": ""}]
    for row in ThemePackage.objects.defer("files").order_by("slug", "version"):
        found.append({"key": f"{row.slug}@{row.version}", "name": row.name, "version": row.version, "parent": "", "row": row})
    return found


def chosen():
    """The key of the theme of this request."""
    preview = _preview.get()
    return preview if preview is not None else state.current().theme.package


def active():
    return chosen() != BUILTIN


# ---------- showing a page

# The head and the foot of templates/base.html with blocks, so that the built-in templates say what a theme cannot know: title,
# description, canonical and social tags, structured data, statistics. cms_core/tests/test_themes.py compares it with base.html.
FRAGMENT = """{% load static look %}{% url 'home' as home %}<!--part:{{ nonce }}-->{% block title %}{{ brand }}{% endblock %}<!--part:{{ nonce }}-->\
{% block description %}{{ t.site_description|put:teacher }}{% endblock %}<!--part:{{ nonce }}-->\
{% block robots %}<link rel="canonical" href="{{ canonical }}">
<meta property="og:type" content="{% block og_type %}website{% endblock %}"><meta property="og:locale" content="fa_IR"><meta property="og:site_name" content="{{ brand }}">
<meta property="og:url" content="{{ canonical }}"><meta property="og:title" content="{% block og_title %}{{ brand }}{% endblock %}"><meta property="og:description" content="{% block og_description %}{{ t.site_description|put:teacher }}{% endblock %}">
<meta property="og:image" content="{% block og_image %}{{ share_image }}{% endblock %}"><meta name="twitter:card" content="summary_large_image">{% block og %}{% endblock %}{% endblock %}<!--part:{{ nonce }}-->\
<meta name="theme-color" content="{{ theme_color }}">{% for name, code in site_codes %}<meta name="{{ name }}" content="{{ code }}">{% endfor %}
{% if icon %}<link rel="icon" href="{{ icon }}" type="image/png"><link rel="apple-touch-icon" href="{{ icon }}">
{% else %}<link rel="icon" href="{% static 'favicon.svg' %}" type="image/svg+xml">
<link rel="icon" href="{% static 'img/favicon.ico' %}" sizes="48x48">
<link rel="apple-touch-icon" href="{% static 'img/icon-180.png' %}">{% endif %}<!--part:{{ nonce }}-->\
{% block head %}{% endblock %}{% block early %}{% endblock %}<!--part:{{ nonce }}-->\
{% block main %}{% block content %}{% endblock %}{% endblock %}<!--part:{{ nonce }}-->\
<script src="{% static 'js/site.js' %}" data-text-copy="{{ t.copy }}" data-text-copied="{{ t.copied }}" data-text-failed="{{ t.copy_failed }}" defer></script>
{% if measure %}<button type="button" class="ask-open" hidden>{{ t.consent_change }}</button>{% include "academy/_measure.html" %}{% endif %}<!--part:{{ nonce }}-->\
{% block scripts %}{% endblock %}<!--part:{{ nonce }}-->"""


@lru_cache(maxsize=1)
def _capture():
    """The engine of the site, with the fragment above in place of base.html."""
    site = engines["django"].engine
    return Engine(dirs=site.dirs, loaders=[("django.template.loaders.locmem.Loader", {"base.html": FRAGMENT}),
                                           "django.template.loaders.filesystem.Loader", "django.template.loaders.app_directories.Loader"],
                  context_processors=site.context_processors, libraries=site.libraries, builtins=site.builtins, autoescape=True,
                  debug=site.debug, string_if_invalid=site.string_if_invalid)


def parts(request, template, context):
    """What the built-in template says about this page: title, description, robots, meta, head, content, scripts."""
    nonce = uuid.uuid4().hex
    out = _capture().get_template(template).render(make_context({**context, "nonce": nonce}, request))
    found = out.split(MARK.format(nonce))
    if len(found) != 10:
        raise themes_engine.ThemeError("the template of the site has changed, the parts of a page cannot be read")
    return dict(zip(("title", "description", "robots", "meta", "head", "content", "scripts", "own_scripts"), found[1:9]))


def included(request, name, context):
    """A small template of the site, as safe text."""
    return mark_safe(_capture().get_template(name).render(make_context(context, request)))


def static_of(loaded, key):
    slug, version = split(key) if "@" in key else (key, loaded.info["version"])

    def answer(path):
        if above := loaded.inherited.get(f"static/{path}"):
            return reverse("theme_file", args=[*split(above), path])
        if loaded.has(f"static/{path}"):
            if key.startswith(DRAFT):
                return reverse("theme_draft_file", args=[key.removeprefix(DRAFT), path])
            return reverse("theme_file", args=[slug, version, path])
        return static(path)  # a file of the site; a missing one is an error, and the built-in look is shown
    return answer


def picture(item, name="image"):
    file = getattr(item, name)
    if not file:
        return ""
    return {"url": file.url, "alt": item.image_alt, "width": item.image_width, "height": item.image_height}


def card(item):
    """An article in a list."""
    return {"title": item.title, "url": item.get_absolute_url(), "summary": item.meta_description, "image": picture(item),
            "category": {"name": item.category.name, "url": reverse("blog_category", args=[item.category.slug])}}


def data_home(request, context):
    return {"articles": [card(item) for item in published_articles()[:12]]}


def video(item):
    """The player of an article with a video, made here: a theme may not write an iframe."""
    if not item.aparat_id:
        return ""
    return format_html('<div class="embed"><iframe src="https://www.aparat.com/video/video/embed/videohash/{}/vt/frame" title="{}" loading="lazy" allowfullscreen></iframe></div>',
                       item.aparat_id, item.title)


def data_article(request, context):
    item = context["item"]
    extras = "".join(included(request, part, context) for part in context.get("parts") or ())
    return {"article": {**card(item), "body": mark_safe(item.body), "is_published": item.is_published, "updated": item.updated_at,
                        "video": video(item)},
            "related": [card(other) for other in context.get("related") or ()],
            "tags": [{"name": tag.name, "url": tag.get_absolute_url()} for tag in context.get("tags") or ()], "extras": mark_safe(extras)}


def pages_of(found):
    return {"number": found.number, "previous": f"?page={found.previous_page_number()}" if found.has_previous() else "",
            "next": f"?page={found.next_page_number()}" if found.has_next() else ""}


def data_blog(request, context):
    current = context["current"]
    return {"current": current.name if current else "", "heading": current.name if current else state.current().texts["blog_heading"],
            "categories": [{"name": item.name, "url": reverse("blog_category", args=[item.slug]), "current": item == current}
                           for item in context["categories"]],
            "items": [card(item) for item in context["page"]], "page": pages_of(context["page"])}


def data_tag(request, context):
    return {"tag": context["tag"].name, "items": [card(item) for item in context["page"]], "page": pages_of(context["page"])}


def data_page(request, context):
    item = context["item"]
    body = context.get("body") or item.body
    if context.get("measuring"):
        body += str(included(request, "academy/_measure_privacy.html", context))
    return {"page": {"title": item.title, "body": mark_safe(body), "is_published": item.is_published}}


DATA = {"home": data_home, "article": data_article, "blog": data_blog, "tag": data_tag, "page": data_page, "404": lambda request, context: {}}


def common(request):
    from . import menus

    now = state.current()
    site = now.site
    user = request.user
    cta = registry.apply("layout.cta", "", request=SimpleNamespace(path=""))  # without the anchors of the site's own home page
    return {
        "t": dict(now.texts), "brand": now.texts["brand"], "teacher": now.texts["teacher"], "logo": theme.logo(),
        "site": {name: getattr(site, name) for name in ("support_url", "support_text", "telegram_url", "youtube_url", "instagram_url", "aparat_url")},
        "menu": {place: [{"label": item.label, "href": item.href, "external": item.external} for item in items]
                 for place, items in menus.shown().items()},
        "user": {"is_authenticated": user.is_authenticated},
        "urls": {"home": reverse("home"), "blog": reverse("blog"), "account": reverse("account"), "login": reverse("login")},
        "cta": cta, "path": request.path,
        "messages": [{"text": str(message), "tags": message.tags} for message in django_messages.get_messages(request)],
    }


class Holes:
    """The HTML that the core made (head, scripts, body of a text) is not given to the theme: it gets a mark in its place. So the
    theme cannot cut it, and what the theme itself wrote can be checked before the parts are put in."""

    def __init__(self):
        self.nonce, self.parts = uuid.uuid4().hex, []

    def hold(self, value):
        if isinstance(value, dict):
            return {key: self.hold(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.hold(item) for item in value]
        if not isinstance(value, SafeData) or not value:
            return value
        self.parts.append(str(value))
        return mark_safe(f"\x02{self.nonce}:{len(self.parts) - 1}\x03")

    def fill(self, out):
        pattern = re.compile(f"\x02{self.nonce}:(\\d+)\x03")
        used = pattern.findall(out)
        if any(used.count(number) > 2 for number in set(used)):  # a body printed a thousand times
            raise themes_engine.ThemeError("قالب یک بخش سایت را بیش از دو بار چاپ می‌کند.")
        return pattern.sub(lambda found: self.parts[int(found[1])], out)


def themed(request, key, page, template, context):
    """The HTML of a page in the theme `key`."""
    loaded = load(key)
    found = parts(request, template, context)
    native = page and f"{page}.html" in loaded.names
    files = static_of(loaded, key)
    core_css = [f'<link rel="stylesheet" href="{static("css/site.css")}">'] if not native else []
    if theme_measure := context_measure(request):
        core_css.append(f'<link rel="stylesheet" href="{static("css/measure.css")}">')
    head = str(context.get("ld") or "") if page == "home" else found["head"]
    page_head = "\n".join([f"<title>{found['title']}</title>", f'<meta name="description" content="{found["description"]}">',
                           found["robots"], found["meta"], *core_css, head])
    # The script of the built-in home page moves its scenes; a theme with a home page of its own has none of them.
    scripts = found["scripts"] + ("" if native and page == "home" else found["own_scripts"])
    data = {**common(request), "page_head": mark_safe(page_head), "page_scripts": mark_safe(scripts)}
    if native:
        data |= DATA[page](request, context)
        name = f"{page}.html"
    else:
        data["shell"] = mark_safe(found["content"])
        name = "_shell.html"
    holes = Holes()
    return holes.fill(themes_engine.render(loaded.engine, name, holes.hold(data), files))


def context_measure(request):
    from . import reach

    return reach.measure(request)


def render(request, page, template, context=None, status=200):
    """The page `template` of the site, in the chosen theme. page: the name of the theme's own template for it, or None."""
    context = context if context is not None else {}
    key = chosen()
    if key == BUILTIN:
        return django_render(request, template, context, status=status)
    try:
        out = themed(request, key, page, template, context)
    except Exception as error:
        if settings.THEME_RAISE or _preview.get() is not None:
            raise
        log.exception("theme %s failed on %s", key, request.path)
        # A query, not save(): only this column, and nothing else is read again.
        Theme.objects.filter(pk=1, package=key).exclude(package_error=describe(request, error)).update(package_error=describe(request, error))
        return django_render(request, template, context, status=status)
    return HttpResponse(out, status=status)


def describe(request, error):
    return f"{request.path[:80]}: {str(error)[:200]}"


# ---------- choosing

def use(key):
    """Makes `key` the theme of the site, after all its checks and a trial of every page. ThemeError when it may not be used."""
    if key.startswith(DRAFT):
        raise themes_engine.ThemeError("پیش‌نویس فعال نمی‌شود. اول منتشرش کنید.")
    if key != BUILTIN:
        load_checked(key)
    row = Theme.load()
    if row.package == key:
        return
    row.package_before, row.package, row.package_error = row.package, key, ""
    row.save()


def load_checked(key):
    loaded = load(key)
    files, parent = raw(key)
    package.trial(loaded.engine, {**(package.check_files(parent) if parent else {}), **package.check_files(files)})
    return loaded


def way_back():
    """The theme chosen before this one, also when it was the built-in look."""
    row = Theme.load()
    try:
        use(row.package_before)
    except themes_engine.ThemeError:
        use(BUILTIN)
    return Theme.load().package


def install(data):
    """The row of an uploaded package: a signed package file, or a plain ZIP with CMS_DEV_MODE."""
    try:
        data, signed, seen = gate.open_package(data, "theme", settings.THEME_DEV_MODE)
    except gate.Refused as error:
        raise themes_engine.ThemeError(f"امضای بسته پذیرفته نشد: {error}") from None
    files = package.read_zip(data)
    info = package.manifest(files)
    if signed:
        if (info["id"], info["version"]) != (seen["id"], seen["version"]):
            raise themes_engine.ThemeError("بسته همان بستهٔ امضاشده نیست.")
        above = newest(info["id"])
        if above and numbers(info["version"]) <= numbers(above.version):
            raise themes_engine.ThemeError(f"نسخهٔ {above.version} این قالب نصب است؛ نسخهٔ قدیمی‌تر نصب نمی‌شود.")
    if info["id"].endswith(CUSTOM):
        raise themes_engine.ThemeError(f"شناسه‌ای که به {CUSTOM} ختم می‌شود برای ویرایشگر کد است.")
    parent = None
    if info["parent"] and (info["parent"] == DEFAULT or newest(info["parent"])):
        theirs = parent_files(info["parent"])[1]
        parent = (package.manifest(theirs, installed_from_zip=False), theirs)
    package.check(files, parent)
    active_row = row_of(Theme.load().package) if "@" in Theme.load().package else None
    if active_row and parent_of(active_row) == info["id"]:  # it would change the public site at once, without "activate"
        raise themes_engine.ThemeError("قالب فعال فرزند این قالب است. اول قالب دیگری را فعال کنید.")
    with transaction.atomic():
        row = store(info, files)
        gate.remember(seen)
    return row


def store(info, files):
    """The rows of a checked theme."""
    packed = {name: base64.b64encode(content).decode() for name, content in files.items()}
    try:
        with transaction.atomic():
            row = ThemePackage.objects.create(slug=info["id"], version=info["version"], name=info["name"], files=packed)
            ThemeFile.objects.bulk_create(ThemeFile(package=row, path=name, data=data) for name, data in packed.items()
                                          if name.startswith("static/"))
    except IntegrityError:
        raise themes_engine.ThemeError(f"نسخهٔ {info['version']} از این قالب نصب است. شمارهٔ نسخه را بالا ببرید.") from None
    return row


def parent_of(row):
    """The parent that a stored theme names; None also for a row that cannot be read."""
    try:
        return package.manifest(unpack(row.files))["parent"]
    except themes_engine.ThemeError:
        return None


def remove(key):
    row, chosen_row = row_of(key), Theme.load()
    if not row:
        raise themes_engine.ThemeError("این قالب نصب نیست.")
    if chosen_row.package == key:
        raise themes_engine.ThemeError("قالب فعال حذف نمی‌شود. اول قالب دیگری را فعال کنید.")
    children = [other for other in ThemePackage.objects.exclude(pk=row.pk) if parent_of(other) == row.slug]
    if children and not ThemePackage.objects.filter(slug=row.slug).exclude(pk=row.pk).exists():
        raise themes_engine.ThemeError(f"قالب «{children[0].name}» فرزند این قالب است. اول آن را حذف کنید.")
    if chosen_row.package_before == key:
        Theme.objects.filter(pk=1).update(package_before="")
    row.delete()


# ---------- the public addresses of themes

def asset(slug, version, path):
    """The bytes of one static file of an installed theme, or None. Only that file is read."""
    rows = ThemeFile.objects.filter(package__slug=slug, package__version=version)
    data = rows.filter(path=path).values_list("data", flat=True).first()
    if data is None and not rows.exists():  # installed before the files had rows of their own
        stored = ThemePackage.objects.filter(slug=slug, version=version).values_list("files", flat=True).first()
        data = stored.get(path) if isinstance(stored, dict) else None
    try:
        return None if data is None else base64.b64decode(data, validate=True)
    except (TypeError, ValueError):
        return None


@require_safe
def theme_file(request, slug, version, path):
    """A CSS, picture or font of a theme. Only files under static/, with the type of their name; nothing here can run."""
    if slug == DEFAULT:
        files = {name: data for name, data in folder_files(DEFAULT).items()}
        if package.manifest(files, installed_from_zip=False)["version"] != version:
            raise Http404
        data = files.get(f"static/{path}")
    else:
        data = asset(slug, version, f"static/{path}")
    return served(path, data, f"public, max-age={theme.YEAR}, immutable")


def served(path, data, cache):
    kind = package.TYPES.get(path[path.rfind("."):]) if package.STATIC.fullmatch(f"static/{path}") else None
    if data is None or not kind:
        raise Http404
    answer = HttpResponse(data, content_type=kind)
    answer["Cache-Control"] = cache
    answer["X-Content-Type-Options"] = "nosniff"
    answer["Content-Security-Policy"] = "default-src 'none'"
    return answer


# Pages that only read. The order page, for one, can change an order on GET.
PREVIEWABLE = {"home", "article", "blog", "blog_category", "courses", "course", "tag"}


def preview_page(request, key, path=""):
    """A public page as another theme, a draft of the code editor or a draft of the visual editor would show it. Nothing on the
    site changes, and only this address may be shown in a frame."""
    from . import look_editor, theme_editor
    from .security import is_trusted_staff

    if request.method not in ("GET", "HEAD") or not (is_trusted_staff(request) and request.user.has_perm("cms.change_theme")):
        raise Http404
    target = "/" + path
    try:
        match = resolve(target)
    except Resolver404:
        raise Http404 from None
    if match.url_name not in PREVIEWABLE:
        raise Http404
    if key.startswith(DRAFT):
        if not theme_editor.may_use(request):
            raise Http404
        theme_editor.base_of(key.removeprefix(DRAFT))
    elif key not in (BUILTIN, DEFAULT, "builtin", look_editor.PREVIEW) and not row_of(key):
        raise Http404
    if key == look_editor.PREVIEW:
        look_editor.wear()  # the look that is being tried, for this request only
    token = _preview.set(BUILTIN if key in ("builtin", look_editor.PREVIEW) else key)
    try:
        request.path = request.path_info = target
        request.is_error = True  # no statistics for a preview, see cms_core/reach.py
        response = match.func(request, *match.args, **match.kwargs)
    except Exception as error:
        if isinstance(error, Http404):
            raise
        log.info("preview of %s failed: %s", key, error)
        # What a theme did wrong is said to whoever may change the look; anything else only to the superuser.
        said = str(error)[:300] if isinstance(error, (themes_engine.ThemeError, RuntimeError)) or request.user.is_superuser else ""
        response = HttpResponse(f"قالب خطا دارد: {said}", content_type="text/plain; charset=utf-8", status=200)
    finally:
        _preview.reset(token)
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = "private, no-store"
    # The one exception to "nobody may frame this site": the editors of the panel, which are on this site.
    response["Content-Security-Policy"] = policy(ancestors="'self'")
    response["X-Frame-Options"] = "SAMEORIGIN"
    return response
