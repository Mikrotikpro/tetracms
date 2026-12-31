"""The page of the panel with the themes: choose one, go back, and, for the superuser, install or remove."""
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from . import security, themes
from .packages import gate
from .models import Theme
from .theming import package
from .theming.engine import ThemeError


def need(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


@require_safe
def themes_page(request):
    need(request, "cms.view_theme")
    now, found, broken = Theme.load(), [], ""
    for row in themes.available():
        key = row["key"]
        preview = reverse("theme_preview", args=[key or "builtin"])
        found.append({**row, "chosen": key == now.package, "preview": preview,
                      "installed": bool(row.get("row")), "label": f"{row['name']} {row['version']}".strip()})
    before = next((row["label"] for row in found if row["key"] == now.package_before), themes.BUILTIN_NAME)
    return render(request, "panel/themes.html", {
        **admin.site.each_context(request), "title": "قالب‌ها", "themes": found, "current": now, "before": before,
        "has_before": now.package != now.package_before, "may_change": request.user.has_perm("cms.change_theme"),
        "superuser": request.user.is_superuser, "may_install": settings.THEME_DEV_MODE or gate.has_keys(), "unsigned_open": settings.THEME_DEV_MODE, "max_mb": package.MAX_ZIP // (1024 * 1024)})


def broken_tile(request):
    if not request.user.has_perm("cms.change_theme"):
        return []
    if not Theme.load().package_error:
        return []
    return [{"title": "!", "text": "قالب سایت خطا دارد؛ ظاهر اصلی نشان داده می‌شود", "url": reverse("admin:look_themes"), "hot": True}]


def use_theme(request):
    need(request, "cms.change_theme")
    key = request.POST.get("key", "")
    try:
        if "back" in request.POST:
            key = themes.way_back()
        else:
            themes.use(key)
    except ThemeError as error:
        messages.error(request, f"قالب فعال نشد. {error}")
    else:
        security.record(request, Theme.load(), f"قالب سایت: {key or themes.BUILTIN_NAME}")
        messages.success(request, "قالب سایت عوض شد. محتوا، منوها و آدرس‌ها همان‌ها هستند.")
    return redirect("admin:look_themes")


def confirmed(request):
    """Installing and removing: superusers, with the password typed again."""
    if not request.user.is_superuser:
        raise PermissionDenied
    problem = security.password_problem(request, request.POST.get("password", ""))
    if problem:
        messages.error(request, str(problem))
    return not problem


def install_theme(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if not (settings.THEME_DEV_MODE or gate.has_keys()):
        messages.error(request, "نصب قالب بسته است: این سایت هنوز کلید امضا ندارد.")
        return redirect("admin:look_themes")
    upload = request.FILES.get("package")
    if not upload:
        messages.error(request, "فایل بستهٔ قالب را انتخاب کنید.")
    elif confirmed(request):
        try:
            if upload.size > package.MAX_ZIP:
                raise ThemeError("فایل باید کمتر از ۵ مگابایت باشد.")
            row = themes.install(upload.read())
        except ThemeError as error:
            messages.error(request, f"قالب نصب نشد. {error}")
        else:
            security.record(request, row, f"قالب نصب شد: {row}")
            messages.success(request, f"«{row}» نصب شد. اول پیش‌نمایشش را ببینید.")
    return redirect("admin:look_themes")


def delete_theme(request):
    if confirmed(request):
        key = request.POST.get("key", "")
        try:
            themes.remove(key)
        except ThemeError as error:
            messages.error(request, str(error))
        else:
            security.record(request, Theme.load(), f"قالب حذف شد: {key}")
            messages.success(request, "قالب حذف شد.")
    return redirect("admin:look_themes")
