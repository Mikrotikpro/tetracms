"""Revisions, the recycle bin, the picture library, previews, redirects and pages that were not found.

content_addresses.py  what answers at an address, redirects, the 404 list, links inside texts
content_history.py    versions, recycle bin, private preview
content_library.py    pictures and where they are used
admin_content.py      the pages of the panel
"""
import logging

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.http import HttpResponsePermanentRedirect
from django.urls import path, reverse
from django.urls.base import is_valid_path

from cms_core.base.models import Category

from . import content_addresses as addresses
from . import content_history as history
from .models import Missing, Redirect

log = logging.getLogger("cms")


def ready():
    from django.contrib.admin.models import LogEntry
    from django.db.models.signals import post_save

    history.watch_addresses(Category)
    post_save.connect(history.after_log, sender=LogEntry, dispatch_uid="cms.content")


def panel_urls(admin_site):
    from . import admin_content

    return admin_content.urls(admin_site)


def public_urls():
    return [path("preview/<str:token>/", history.preview, name="content_preview")]


def tiles(request):
    if not request.user.has_perm("cms.view_missing"):
        return []
    count = Missing.objects.count()
    return [{"title": count, "text": "صفحهٔ پیدانشده", "url": reverse("admin:cms_missing_changelist"), "hot": False}] if count else []


def menu(request):
    return []


CLOSED = (f"/{settings.ADMIN_PATH}/", "/preview/", settings.STATIC_URL, settings.MEDIA_URL)


def after_404(request, response):
    """May replace a 404 answer with a redirect, or count it. Whatever goes wrong here, the visitor still gets the 404 page.

    An address without its last slash also comes here first; CommonMiddleware adds the slash after this.
    """
    here = request.path
    if (request.method not in ("GET", "HEAD") or here.startswith(CLOSED) or any(ord(letter) < 32 for letter in here)
            or not here.endswith("/") and is_valid_path(here + "/", getattr(request, "urlconf", None))):
        return response
    row = _quietly(addresses.redirect_for, here)
    if row:
        _quietly(Redirect.objects.filter(pk=row.pk).update, hits=F("hits") + 1)
        answer = HttpResponsePermanentRedirect(row.destination)  # without the visitor's query (CON-10)
        answer.headers["Cache-Control"] = "no-cache"  # the owner may change it; browsers must not remember it for ever
        return answer
    if addresses.worth_recording(here):
        _quietly(addresses.note_missing, here)
    return response


def _quietly(action, *args, **kwargs):
    try:
        with transaction.atomic():
            return action(*args, **kwargs)
    except Exception as error:
        log.warning("404 helper: %s", type(error).__name__)


from . import admin_content  # noqa: E402,F401  registers the admin classes
