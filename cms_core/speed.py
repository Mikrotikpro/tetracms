"""The built-in feature «سرعت و کش»: whole public pages are kept for visitors without a session. Off until the superuser switches it on.

Each worker keeps its own copies in the memory alias "pages". What makes them agree is one random stamp in the default cache, which all
workers share: a change writes a new stamp, and a page made under another stamp is never served. A restore empties the default cache, so
the stamp goes with it. The default cache itself is never cleared here: it holds the counters of the login limits.
"""
import copy
import hashlib
import logging
import re
import secrets

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.sessions.models import Session
from django.contrib.staticfiles.storage import ManifestFilesMixin, staticfiles_storage
from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connections, router, transaction
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import Resolver404, path, resolve, reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST, require_safe

from . import features, reach, registry, security
from .models import Extension

log = logging.getLogger("cms")

PAGES_CACHE, STAMP = "pages", "speed.stamp"
# Names of the public pages that look the same to every visitor. A part adds its own with @on("speed.pages"); a new address is not kept until then.
PAGES = {"home", "blog", "blog_category", "blog_tag", "article"}
PAGED = {"blog", "blog_category", "blog_tag"}  # the only ones that read a query: ?page=N
MAX_BYTES = 512 * 1024
LARGE_PICTURE = 300 * 1024


# ---------- the stamp

def stamp():
    shared = caches["default"]
    if (value := shared.get(STAMP)) is None:
        shared.add(STAMP, secrets.token_hex(8), None)
        value = shared.get(STAMP)
    return value


def bump():
    """Every page that is kept, in every worker, is out of date from now on."""
    try:
        caches["default"].set(STAMP, secrets.token_hex(8), None)
    except Exception:  # before `createcachetable`; the copies live for a minute at most
        log.warning("speed: the stamp could not be written", exc_info=True)


# Rows that no public page shows, so that a visitor who logs in or writes to us does not throw the kept pages away.
QUIET = {"sessions.session", "admin.logentry", "academy.user", "cms.missing", "cms.staffdevice", "cms.lookdraft"}


def bump_if_on():
    """With the switch off nothing is written: there is no page to throw away, and switching on writes a stamp of its own."""
    try:
        on = features.on(features.SPEED)
    except DatabaseError:  # the table is not there yet
        return
    if on:
        bump()


def changed(sender, using=None, action="post", **kwargs):
    if action.startswith("pre") or sender._meta.label_lower in QUIET or sender._meta.db_table in registry.personal_tables():
        return
    # The switches themselves always count: off, a change, and on again within a minute must not show the old page.
    transaction.on_commit(bump if sender is Extension else bump_if_on, using=using)


for signal in (post_save, post_delete, m2m_changed):
    signal.connect(changed, dispatch_uid="cms.speed")


# ---------- keeping pages

def page_to_keep(request):
    """The match of the address when this request may be answered from a kept page, else None. Asks the database nothing."""
    cookies = request.COOKIES
    if request.method != "GET" or settings.SESSION_COOKIE_NAME in cookies or "messages" in cookies or "HTTP_AUTHORIZATION" in request.META:
        return None
    try:
        match = resolve(request.path_info)
    except Resolver404:
        return None
    if match.namespace or match.url_name not in registry.apply("speed.pages", set(PAGES)):
        return None
    query = request.META.get("QUERY_STRING", "")
    if query and not (match.url_name in PAGED and re.fullmatch(r"page=[1-9][0-9]{0,3}", query)):
        return None
    return match


def key_of(request):
    answer = request.COOKIES.get(reach.COOKIE, "")  # the statistics question and tools are part of the page
    parts = [request.scheme, request.get_host(), request.path, request.META.get("QUERY_STRING", ""), answer if answer in ("yes", "no") else ""]
    return "page." + hashlib.sha256("\n".join(parts).encode()).hexdigest()


def may_store(request, response):
    """Nothing that was made for one visitor: cookies are added by middleware outside this one, so their causes are asked too."""
    storage = getattr(request, "_messages", None)
    session = getattr(request, "session", None)
    return (response.status_code == 200 and not response.streaming and not response.cookies
            and response.get("Content-Type", "").startswith("text/html")
            and not response.has_header("Cache-Control") and not response.has_header("Vary")
            and not request.META.get("CSRF_COOKIE_NEEDS_UPDATE")
            and not (session is not None and session.modified)
            and not (storage is not None and (storage.added_new or getattr(storage, "_queued_messages", None)))
            and not getattr(request, "is_error", False) and len(response.content) <= MAX_BYTES)


def answer(request, get_response):
    """What CmsMiddleware calls in place of the view."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        response = get_response(request)
        user = getattr(request, "user", None)
        # The live score of the assistant is sent while an editor types and saves nothing.
        if user is not None and user.is_staff and not request.path.endswith("/seo/score/"):  # also what was changed with .update(), which sends no signal
            bump_if_on()
        return response
    match = page_to_keep(request)
    if match is None or not features.on(features.SPEED):
        return get_response(request)
    try:
        kept = caches[PAGES_CACHE]
        # Read before the page is made: a change while it is made gives it an old stamp, and it is never served.
        now, key = stamp(), key_of(request)
        found = kept.get(key)
    except Exception:
        log.warning("speed: the cache cannot be read", exc_info=True)
        return get_response(request)
    if found and found[0] == now:
        request.resolver_match = match
        reach.measure(request)  # sets what the security headers allow for the statistics tools, as a fresh page would
        page = HttpResponse(found[1], headers={**found[2], "X-Page-Cache": "hit"})
        patch_vary_headers(page, ["Cookie"])  # a fresh page says so too: who is logged in gets another one
        return page
    response = get_response(request)
    if may_store(request, response):
        kept.set(key, (now, response.content, dict(response.headers)))
        response.headers["X-Page-Cache"] = "miss"
    return response


# ---------- pictures inside a text load when they come near

def lazy(html, keep_first=False):
    """`loading=lazy` without quotes: should "<img " stand inside a quoted attribute, nothing can break out of it."""
    seen = []

    def add(found):
        seen.append(found)
        return found[0] if keep_first and len(seen) == 1 else found[0] + " loading=lazy"

    return re.sub(r"<img(?=\s)(?![^<>]*\sloading=)", add, html)


def _wants(html):
    return "<img" in html and features.on(features.SPEED)


@registry.on("article.context")
def lazy_article(context, item):
    if _wants(item.body):
        shown = copy.copy(item)
        # Without a cover or a video the first picture of the text is what the visitor sees first.
        shown.body = lazy(item.body, keep_first=not (item.image or item.aparat_id))
        context = {**context, "item": shown}
    return context


@registry.on("page.context")
def lazy_page(context, item):
    body = context.get("body") or item.body
    return {**context, "body": lazy(body, keep_first=True)} if _wants(body) else context


# ---------- the page of the panel

def large_pictures():
    """(number of pictures, number of those over LARGE_PICTURE)."""
    found = large = 0
    for file in settings.MEDIA_ROOT.rglob("*"):
        if file.suffix.lower() in (".webp", ".jpg", ".jpeg", ".png", ".gif") and file.is_file():
            found += 1
            large += file.stat().st_size > LARGE_PICTURE
    return found, large


def _database_cache():
    config = settings.CACHES["default"]
    return config["LOCATION"] if config["BACKEND"].endswith(".DatabaseCache") else ""


def _expired_rows(delete=False):
    """Rows of the default cache whose time is over; they are gone for every reader already."""
    model = caches["default"].cache_model_class
    db = router.db_for_write(model)
    connection = connections[db]
    table = connection.ops.quote_name(_database_cache())
    now = connection.ops.adapt_datetimefield_value(timezone.now().replace(tzinfo=None, microsecond=0))
    with connection.cursor() as cursor:
        cursor.execute(f"{'DELETE' if delete else 'SELECT COUNT(*)'} FROM {table} WHERE {connection.ops.quote_name('expires')} < %s", [now])
        return cursor.rowcount if delete else cursor.fetchone()[0]


def _owner_only(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@require_safe
def speed_page(request):
    _owner_only(request)
    pictures, large = large_pictures()
    return render(request, "panel/speed.html", {
        **admin.site.each_context(request), "title": "سرعت و کش", "on": features.on(features.SPEED), "pictures": pictures, "large": large, "limit": LARGE_PICTURE // 1024,
        "fingerprints": isinstance(staticfiles_storage, ManifestFilesMixin),
        "sessions": Session.objects.filter(expire_date__lt=timezone.now()).count(),
        "rows": _expired_rows() if _database_cache() else None,
    })


@require_POST
def clear(request):
    _owner_only(request)
    bump()
    caches[PAGES_CACHE].clear()
    security.record(request, Extension, "کش صفحه‌ها پاک شد.")
    messages.success(request, "کش صفحه‌ها پاک شد.")
    return HttpResponseRedirect(reverse("admin:speed_page"))


@require_POST
def clean(request):
    _owner_only(request)
    if request.POST.get("what") == "rows" and _database_cache():
        done = f"{_expired_rows(delete=True)} ردیف منقضی کش پاک شد."
    else:
        count = Session.objects.filter(expire_date__lt=timezone.now()).delete()[0]
        done = f"{count} نشست تمام‌شده پاک شد."
    security.record(request, Extension, done)
    messages.success(request, done)
    return HttpResponseRedirect(reverse("admin:speed_page"))


def panel_urls(admin_site):
    return [path("speed/", admin_site.admin_view(speed_page), name="speed_page"),
            path("speed/clear/", admin_site.admin_view(clear), name="speed_clear"),
            path("speed/clean/", admin_site.admin_view(clean), name="speed_clean")]


def panel_items(request):
    if not request.user.is_superuser or not features.on(features.SPEED):
        return []
    return [{"group": "تنظیمات", "title": "سرعت و کش", "url": reverse("admin:speed_page")}]
