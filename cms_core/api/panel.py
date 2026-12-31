"""For pages and admin classes of the panel. Import it only from admin.py and from views of the panel."""
from django.contrib import admin
from django.urls import reverse

from cms_core.admin_base import OwnInline, OwnRows, staff_who_may
from cms_core.base.admin.base import EditorWidget, PictureMixin, SeoAdmin
from cms_core.base.admin.fields import GOOGLE, GOOGLE_HELP, ArticleTools, PersianNumbers, TextDate
from cms_core.base.templatetags.fa import fa, jalali, toman
from cms_core.chunks import CHUNK, Refused, Store
from cms_core.exports import Exportable, moment
from cms_core.logbook import when as when_in_list
from cms_core.rights import may
from cms_core.security import password_problem, record
from cms_core.services import notify_owner
from cms_core.words import GB, size_text, when


def page_name(model, page):
    """(Article, "change") gives "admin:academy_article_change"."""
    return f"admin:{model._meta.app_label}_{model._meta.model_name}_{page}"


def panel_address(model, page, *args):
    return reverse(page_name(model, page), args=args)


def may_open(request, model):
    """May this person open the page of such a row in the panel? A model or one of its rows."""
    return may(request.user, "view", model) or may(request.user, "change", model)


def page_of_panel(request, title):
    """The context that every page of the panel needs."""
    return {**admin.site.each_context(request), "title": title}


def extend_admin(model, extension):
    """Puts a mixin before the admin class of a model of another part. Call it in admin.py: Django reads these files in the order of INSTALLED_APPS."""
    before = type(admin.site._registry[model])
    admin.site.unregister(model)
    admin.site.register(model, type(before.__name__, (extension, before), {"__module__": before.__module__}))


__all__ = [
    "CHUNK", "GB", "GOOGLE", "GOOGLE_HELP", "ArticleTools", "EditorWidget", "Exportable", "OwnInline", "OwnRows", "PersianNumbers", "PictureMixin", "Refused",
    "SeoAdmin", "Store", "TextDate", "staff_who_may", "extend_admin", "fa", "jalali", "may_open", "moment", "notify_owner", "page_name", "page_of_panel", "panel_address", "password_problem",
    "record", "size_text", "toman", "when", "when_in_list",
]
