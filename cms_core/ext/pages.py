"""The page of the panel: what is installed, and a switch for the superuser. Code cannot be added from here."""
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.views.decorators.http import require_POST, require_safe

from cms_core import features, security
from cms_core.models import Extension

from . import runtime


def superuser(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@require_safe
def extensions_page(request):
    superuser(request)
    rows = {row.ident: row for row in Extension.objects.all()}
    found = [{"id": ident, "version": entry["version"], "allowed": entry["enabled"] and ident not in runtime.BROKEN,
              "on": entry["enabled"] and ident in rows and rows[ident].on, "error": rows[ident].last_error if ident in rows else ""}
             for ident, entry in runtime.LOADED.items()]
    builtin = [{"id": ident, "title": title, "help": text, "on": ident in rows and rows[ident].on}
               for ident, (title, text) in features.FEATURES.items()]
    return render(request, "panel/extensions.html", {
        "builtin": builtin,
        **admin.site.each_context(request), "title": "افزونه‌ها", "extensions": found, "broken": runtime.BROKEN,
        "safe": runtime.SAFE, "dev": settings.EXTENSION_DEV_MODE})


@require_POST
def switch(request):
    superuser(request)
    ident, on = request.POST.get("id", ""), request.POST.get("on") == "1"
    if ident in features.FEATURES:  # part of the program: no new code runs, so no password
        title = features.FEATURES[ident][0]
        Extension.objects.update_or_create(ident=ident, defaults={"on": on, "last_error": ""})
        security.record(request, Extension, f"{title} {'روشن' if on else 'خاموش'} شد")
        messages.success(request, "انجام شد.")
        return redirect("admin:extensions")
    entry = runtime.LOADED.get(ident)
    # Switching on runs code, so it asks for the password, like the install of a theme. Switching off only closes.
    problem = on and security.password_problem(request, request.POST.get("password", ""))
    if problem:
        messages.error(request, str(problem))
    elif not entry or (on and not entry["enabled"]):
        messages.error(request, "این افزونه را فقط از ترمینال سرور می‌شود روشن کرد.")
    else:
        Extension.objects.update_or_create(ident=ident, defaults={"on": on, "last_error": ""})
        security.record(request, Extension, f"افزونهٔ {ident} {'روشن' if on else 'خاموش'} شد")
        messages.success(request, "انجام شد. داده‌های افزونه پاک نمی‌شود.")
    return redirect("admin:extensions")


def panel_urls(admin_site):
    return [path("extensions/", admin_site.admin_view(extensions_page), name="extensions"),
            path("extensions/switch/", admin_site.admin_view(switch), name="extensions_switch")]


def panel_items(request):
    if not request.user.is_superuser:
        return []
    return [{"group": "تنظیمات", "title": "افزونه‌ها", "url": reverse("admin:extensions")}]
