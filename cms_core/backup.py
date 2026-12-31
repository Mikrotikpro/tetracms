"""The page about backups. The names of its addresses begin with "uploads" since stage 1."""
import re
from functools import wraps

from django.contrib import messages
from django.contrib.admin.models import LogEntry
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import backups, recovery, security
from .words import moment_text, size_text, when

DOWNLOADED = recovery.DOWNLOADED
REASONS = {
    "space": "جای خالی روی سرور کم است.",
    "check": "نسخهٔ ساخته‌شده در آزمایشِ برگرداندن سالم نبود.",
    "stopped": "سرور در میانهٔ کار دوباره روشن شد.",
}


def _superuser(view):
    """Backups hold the data of every buyer."""
    @wraps(view)
    def wrapped(request):
        if not (request.user.is_superuser and security.is_trusted_staff(request)):
            raise PermissionDenied
        return view(request)
    return never_cache(wrapped)


def _backup_page(request, error="", chosen="", status=200):
    log = LogEntry.objects.filter(change_message__startswith=DOWNLOADED).order_by("action_time")
    downloads = {entry.change_message.partition("\n")[0].removeprefix(DOWNLOADED): entry.action_time for entry in log}
    copies = [{**copy, "size_text": size_text(copy["size"]), "when": when(copy["made"]),
               "downloaded": when(downloads[copy["name"]]) if copy["name"] in downloads else ""} for copy in backups.copies()]
    last, state = max(downloads.values(), default=None), backups.status()
    days = (timezone.now() - last).days if last else None
    return render(request, "panel/backup.html", {
        **_context(request, "بکاپ"),
        "copies": copies, "newest": copies[0] if copies else None, "state": state, "state_when": when(state["made"]) if state["made"] else "",
        "reason": REASONS.get(state["reason"], ""), "waiting": backups.waiting(), "error": error, "chosen": chosen,
        "may_download": security.needs_code(request.user),
        "days": days, "remind": bool(copies) and (days is None or days >= 7),
    }, status=status)


@_superuser
def backup_page(request):
    return _backup_page(request)


@_superuser
def backup_new(request):
    if backups.waiting() or backups.status()["state"] == "running":
        messages.info(request, "یک بکاپ در راه است. چند دقیقهٔ دیگر همین‌جا دیده می‌شود.")
    elif backups.ask():
        security.record(request, request.user, "بکاپ تازه خواسته شد")
        messages.success(request, "بکاپ تازه تا یک دقیقهٔ دیگر شروع می‌شود. می‌توانید این صفحه را ببندید.")
    else:
        messages.warning(request, "هر ساعت یک بکاپ تازه می‌شود ساخت. بکاپ قبلی کمتر از یک ساعت پیش خواسته شده است.")
    return HttpResponseRedirect(reverse("admin:uploads_backup"))


@_superuser
def backup_download(request):
    """The answer to the right password is the file itself, so there is no address that could be passed on.

    A leaked password must not be enough. Who has the second step switched on has also done it: nobody else gets into the panel.
    """
    if not security.needs_code(request.user):
        return _backup_page(request, status=403)
    chosen = request.POST.get("name", "")
    copy = next((copy for copy in backups.copies() if copy["name"] == chosen), None)
    if not copy:
        raise Http404
    problem = security.password_problem(request, request.POST.get("password", ""))
    if problem:
        return _backup_page(request, problem, chosen, problem.status if problem.status >= 400 else 403)
    try:
        file = open(copy["path"], "rb")
    except OSError:
        raise Http404 from None
    security.record(request, request.user, DOWNLOADED + copy["name"])
    host = re.sub(r"[^a-z0-9.-]", "", request.get_host().split(":")[0].lower())
    return FileResponse(file, as_attachment=True, filename=f"{host}-{copy['name'].removeprefix('panel-')}",
                        content_type="application/gzip", headers={"Cache-Control": "private, no-store"})

# ---------- hooks of the panel

def _context(request, title):
    from django.contrib import admin

    return {**admin.site.each_context(request), "title": title}


def ready():
    pass


def panel_urls(admin_site):
    def page(address, view, name, only=require_GET):
        return path(address, admin_site.admin_view(only(view)), name=name)

    return [
        page("backup/", backup_page, "uploads_backup"),
        page("backup/new/", backup_new, "uploads_backup_new", require_POST),
        page("backup/download/", backup_download, "uploads_backup_download", require_POST),
        *recovery.urls(admin_site),
    ]


def public_urls():
    return []


def tiles(request):
    if not request.user.is_superuser:
        return []
    copies, failed = backups.copies(), backups.status()["state"] == "failed"
    day = moment_text(copies[0]["made"])[0] if copies else "هنوز نه"
    return [{"title": "ناموفق" if failed else day, "text": "آخرین بکاپ", "url": reverse("admin:uploads_backup"), "hot": failed},
            *recovery.tiles()]


def menu(request):
    if not request.user.is_superuser:
        return []
    pages = [("بکاپ", "admin:uploads_backup")] + ([("بازیابی", "admin:recovery_home")] if recovery.available() else [])
    return [{"group": "تنظیمات", "title": title, "url": reverse(name)} for title, name in pages]
