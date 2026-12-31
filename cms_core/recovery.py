"""The page of backup and restore. It only asks the operator: writes a request file, reads what the operator says (docs/arch/03).

Nothing here makes, opens or deletes a backup. Passwords are sealed for the operator at once and never stored. The one thing this
page hands out itself is the copy for download that the operator made, after the right is checked again for every piece of it.
"""
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.models import LogEntry
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import path, reverse
from django.utils import timezone as django_timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from . import backups, security
from .backup_file import container, seal
from .chunks import CHUNK, Refused, Store
from .words import moment_text, size_text, when

ID = re.compile(r"[a-z0-9-]{1,64}")
JOB = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
KEEP_FREE = 10 * 1024 ** 3
REPORT = 32 * 1024 ** 2  # the largest report: 500 long rows of every compared table
PASSWORD_LENGTH = 12
SILENT = 120  # seconds without a sign of life before the page says so
DOWNLOADED = "دانلود بکاپ "  # the start of the line in the log, for both pages of backups
REMIND_DAYS = 7
KINDS = {"backup.create": "ساختن بکاپ", "backup.check": "بررسی فایل", "backup.stop": "توقف", "backup.prepare": "آماده کردن دانلود",
         "backup.delete": "پاک کردن بکاپ", "backup.restore": "بازیابی", "backup.back": "بازگشت به حالت پیش از بازیابی"}
MADE_BY = {"night": "خودکار", "asked": "به درخواست شما"}
STATES = {"queued": ("در صف", "is-info"), "waiting": ("منتظر زمان اجرا", "is-wait"), "confirm": ("منتظر تأیید روی سرور", "is-wait"),
          "running": ("در حال انجام", "is-info"), "done": ("انجام شد", "is-ok"), "failed": ("انجام نشد", "is-bad"), "refused": ("پذیرفته نشد", "is-bad")}
FINISHED = ("done", "failed", "refused")
DIFFERENCES = {"card_and_contact": "کارت بانکی و راه‌های تماس", "custom_css": "کد CSS قالب", "menu_links": "پیوندهای منو",
               "redirects": "تغییر مسیرها", "tracking_codes": "کدهای آمار و تأیید مالکیت", "telegram_and_sms": "تلگرام و پیامک"}
ROWS = {"academy_user": "کاربران", "academy_order": "سفارش‌ها", "academy_article": "مقاله‌ها", "academy_page": "صفحه‌ها",
        "education_course": "دوره‌ها", "education_enrollment": "دسترسی‌های دوره"}
UPLOAD_PROBLEMS = {
    "type": "فقط فایل بکاپ با پسوند cmsbackup پذیرفته می‌شود.", "size": "اندازهٔ این فایل پذیرفته نیست.",
    "yours": "دو فرستادن نیمه‌تمام دارید. اول یکی را تمام یا پاک کنید.", "all": "الان چند فرستادن دیگر در راه است. کمی بعد دوباره امتحان کنید.",
    "space": "جای خالی روی سرور کافی نیست.", "unknown": "این فرستادن دیگر روی سرور نیست. فایل را دوباره انتخاب کنید.",
    "offset": "بخشی از فایل جا افتاده است و از همان‌جا دوباره فرستاده می‌شود.", "chunk": "تکهٔ فرستاده‌شده بزرگ‌تر از حد است.",
    "length": "این تکه با اندازهٔ فایل جور نیست.", "form": "درخواست درست نبود. صفحه را تازه کنید و دوباره امتحان کنید.",
    "off": "بازیابی روی این نصب روشن نیست.",
}


# ---------- what the operator says

def state_folder():
    return Path(settings.STATE_ROOT) if settings.STATE_ROOT else None


def _read(name, default):
    """A file of the operator. Never fails, whatever it holds."""
    folder = state_folder()
    if not folder:
        return default
    try:
        with open(folder / name, "rb") as file:
            found = json.loads(file.read(REPORT))
    except (OSError, ValueError, RecursionError):
        return default
    return found if isinstance(found, type(default)) or default is None else default


def available():
    folder = state_folder()
    return bool(folder) and (folder / "operator.pub").is_file()


def _moment(seconds):
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _when(seconds):
    moment = _moment(seconds)
    return when(moment) if moment else ""


def alive():
    """(seconds since the operator looked for requests, or None)"""
    try:
        seen = int((state_folder() / "alive").read_text()[:20])
    except (OSError, ValueError, TypeError):
        return None
    return max(0, int(time.time()) - seen)


def kept():
    """The backups that the operator keeps, newest first."""
    found = []
    for entry in _read("backups.json", []):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and ID.fullmatch(entry["id"]):
            size = entry.get("size") if isinstance(entry.get("size"), int) else 0
            found.append({**entry, "size_text": size_text(size), "when": _when(entry.get("made")),
                          "by": MADE_BY.get(entry.get("kind"), ""), "ready": download_path(entry["id"]).is_file()})
    return found


def _status(job):
    found = _read(f"status/{job}.json", {}) if JOB.fullmatch(job) else {}
    return found if found.get("state") in STATES else {}


def job_of(request, job):
    """What is known about one job: the word of the operator, else that it is still on its way. None when nothing is."""
    if not JOB.fullmatch(job):
        return None
    found = _status(job)
    mine = request.session.get("recovery", {}).get(job, {})
    if not found:
        waiting = os.path.lexists(backups.request_folder() / f"{job}.json")
        if not waiting and not (mine and time.time() - mine["at"] < 600):
            return None
        found = {"kind": mine.get("kind", ""), "state": "queued", "text": "", "result": {}, "updated": mine.get("at", 0)}
    badge, look = STATES[found["state"]]
    result = found.get("result") if isinstance(found.get("result"), dict) else {}
    return {"id": job, "kind": found.get("kind", ""), "title": KINDS.get(found.get("kind"), "کار"), "state": found["state"],
            "badge": badge, "look": look, "text": str(found.get("text", "")), "result": result, "when": _when(found.get("updated")),
            "finished": found["state"] in FINISHED, "mine": mine}


def stop_of(request, job):
    """The state and the answer of the last "stop" that this person pressed for a job, or None."""
    pressed = [key for key, value in request.session.get("recovery", {}).items()  # in the order in which they were pressed
               if value["kind"] == "backup.stop" and value["target"] == job]
    if not pressed:
        return None
    found = _status(pressed[-1])
    return {"state": found.get("state", "queued"), "text": str(found.get("text", ""))}


def recent(request, most=8):
    folder = state_folder()
    names = []
    try:
        names = [entry.name[:-5] for entry in os.scandir(folder / "status") if entry.name.endswith(".json")]
    except (OSError, TypeError):
        pass
    found = [(_status(name).get("updated", 0), name) for name in names if _status(name).get("kind") != "backup.stop"]
    return [job_of(request, name) for _, name in sorted(found, reverse=True)[:most]]


def last_download():
    entry = LogEntry.objects.filter(change_message__startswith=DOWNLOADED).order_by("-action_time").first()
    return entry.action_time if entry else None


def trouble(copies):
    """What went wrong with the backup that makes itself, or ""."""
    folder = state_folder()
    if folder and (folder / "night_failed").is_file():
        return "بکاپ دیشب ساخته نشد."
    tried = next((copy for copy in copies if copy.get("trial")), None)
    return "آخرین بکاپ شبانه در آزمایشِ برگرداندن سالم نبود." if tried and tried["trial"] == "failed" else ""


def tiles():
    """The box of the dashboard."""
    if not available():
        return []
    copies = kept()
    moment = _moment(copies[0].get("made")) if copies else None
    bad = trouble(copies)
    return [{"title": "مشکل" if bad else moment_text(moment)[0] if moment else "هنوز نه", "text": "بکاپ رمزدار",
             "url": reverse("admin:recovery_home"), "hot": bool(bad)}]


# ---------- asking

def _now():
    """The time of a request. The operator takes only fresh ones."""
    return datetime.now(timezone.utc)


@sensitive_variables("file_password", "proof", "public", "data")
def submit(request, kind, target="", options=None, file_password=None, proof=None):
    """Writes one request, whole or not at all, and returns its id. Secrets are sealed to exactly this request."""
    job = str(uuid.uuid4())
    public = (state_folder() / "operator.pub").read_bytes()
    options = dict(options or {})
    if file_password is not None:
        options["password"] = seal.seal(public, file_password, job, kind, target, "password")
    data = {"v": 1, "id": job, "kind": kind, "target": target, "options": options, "user": request.user.pk,
            "created": _now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "proof": seal.seal(public, proof, job, kind, target) if proof is not None else ""}
    folder = backups.request_folder()
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{job}.tmp"
    with open(part, "xb") as file:
        file.write(json.dumps(data).encode())
        file.flush()
        os.fsync(file.fileno())
    os.replace(part, folder / f"{job}.json")
    jobs = {key: value for key, value in request.session.get("recovery", {}).items() if time.time() - value["at"] < 24 * 3600}
    jobs[job] = {"at": int(time.time()), "kind": kind, "target": target}
    request.session["recovery"] = jobs
    security.record(request, request.user, f"{KINDS[kind]} خواسته شد" + (f": {target}" if target else ""))
    return job


@sensitive_variables("proof")
def _proof(request):
    """Password, code and site name, as typed. Only the operator judges them: a code used here would be refused there."""
    proof = {"password": request.POST.get("password", ""), "code": request.POST.get("code", "").strip(),
             "site": request.POST.get("site", "").strip()}
    return proof


def _home(request, text="", level=messages.ERROR):
    if text:
        messages.add_message(request, level, text)
    return HttpResponseRedirect(reverse("admin:recovery_home"))


def _job(job):
    return HttpResponseRedirect(reverse("admin:recovery_job", args=[job]))


def _superuser(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not (request.user.is_superuser and security.is_trusted_staff(request)):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return never_cache(wrapped)


def _switched_on(view):
    """Without the operator there is nobody to ask."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not available():
            return _home(request, UPLOAD_PROBLEMS["off"])
        return view(request, *args, **kwargs)
    return wrapped


def _context(request, title, **more):
    from django.contrib import admin

    return {**admin.site.each_context(request), "title": title, "needs_code": security.needs_code(request.user),
            "site_name": _site_name(), "password_length": PASSWORD_LENGTH, **more}


def _site_name():
    from urllib.parse import urlsplit

    return urlsplit(settings.SITE_URL).hostname or ""


# ---------- pages

@_superuser
def home(request):
    if not available():
        return render(request, "panel/recovery.html", _context(request, "بازیابی", off=True))
    info = _read("info.json", {})
    back = _read("current.json", {}).get("back")
    if isinstance(back, dict) and isinstance(back.get("job"), str) and isinstance(back.get("mark"), str):
        back = {"target": back["mark"], "when": _when(back.get("time"))}
    else:
        back = None
    seconds, jobs = alive(), recent(request)
    silent = (seconds is None or seconds > SILENT) and not any(job["state"] == "running" for job in jobs)
    copies, taken = kept(), last_download()
    days = (django_timezone.now() - taken).days if taken else None
    return render(request, "panel/recovery.html", _context(
        request, "بازیابی", copies=copies, jobs=jobs, back=back, silent=silent, seen=_when(time.time() - seconds) if seconds else "",
        warned=info.get("notice") is True, terminal_all=info.get("confirm_all") is True, trouble=trouble(copies), days=days,
        downloaded=when(taken) if taken else "", remind=bool(copies) and (days is None or days >= REMIND_DAYS), uploads=_uploads(request),
        arrived=Incoming().arrived(str(request.user.pk)), chunk=CHUNK, max_size=container.LIMITS.total))


@_superuser
def backup_page(request, name):
    entry = next((entry for entry in kept() if entry["id"] == name), None) if available() else None
    if not entry:
        return _home(request, "این بکاپ پیدا نشد.")
    return render(request, "panel/recovery_backup.html", _context(request, "بکاپ " + entry["when"], copy=entry))


@_superuser
@require_POST
@_switched_on
def new(request):
    scope = "content" if request.POST.get("scope") == "content" else "full"
    job = submit(request, "backup.create", options={"scope": scope, "videos": request.POST.get("videos") == "on"})
    return _job(job)


@_superuser
@require_POST
@sensitive_post_parameters("file_password")
@_switched_on
def check(request):
    target = request.POST.get("target", "")
    if not ID.fullmatch(target):
        return _home(request, "این فایل پیدا نشد.")
    own = any(entry["id"] == target for entry in kept())
    if not own and not request.POST.get("file_password"):
        return _home(request, "رمز فایل را بنویسید.")
    return _job(submit(request, "backup.check", target, file_password=None if own else request.POST["file_password"]))


@_superuser
def job_page(request, job):
    found = job_of(request, job) if available() else None
    if not found:
        return _home(request, "این کار پیدا نشد. گزارش کارهای قدیمی پاک می‌شود.", messages.INFO)
    stop = stop_of(request, job)
    return render(request, "panel/recovery_job.html", _context(
        request, found["title"], job=found, stop=stop, watch=_watch(found, stop), **_of_job(found)))


def _watch(job, stop):
    """What the page compares to know that it has to load again."""
    return job["state"] + ("/" + stop["state"] if stop else "")


def _of_job(job):
    """What the page of a job shows besides its state."""
    result, more = job["result"], {}
    report = result.get("report") if isinstance(result.get("report"), dict) else None
    if report:
        more["report"] = _report(report)
    if job["state"] == "waiting" and isinstance(result.get("due"), (int, float)):
        more["seconds"] = max(0, int(result["due"] - time.time()))
    if job["kind"] == "backup.check" and job["finished"]:
        target = job["mine"].get("target", "")
        if target and ID.fullmatch(target):
            own = any(entry["id"] == target for entry in kept())
            if job["state"] == "done":
                more.update(target=target, own=own, sha256=str(result.get("sha256", ""))[:12],
                            terminal=not own or _read("info.json", {}).get("confirm_all") is True)
            elif not own and Incoming().whole(target):
                more["retry"] = target  # most likely a mistyped password: the file need not be sent again
    if job["kind"] == "backup.prepare" and job["state"] == "done":
        name = str(result.get("file", "")).removesuffix("-download.cmsbackup")
        if ID.fullmatch(name) and download_path(name).is_file():
            more["download"] = reverse("admin:recovery_download", args=[name])
    return more


def _count(value):
    return value if isinstance(value, int) and value >= 0 else 0


def _report(report):
    """The report of a file is what that file says: only texts and numbers of the known shape go on."""
    counts = [{"name": ROWS.get(table, table), "known": table in ROWS, "inside": _count(row[0]), "now": _count(row[1])}
              for table, row in (report.get("counts") or {}).items() if isinstance(row, list) and len(row) == 2]
    counts.sort(key=lambda row: (not row["known"], row["name"]))
    lost = report.get("lost") if isinstance(report.get("lost"), dict) else {}
    more = report.get("more") if isinstance(report.get("more"), dict) else {}
    differences = [{"name": DIFFERENCES.get(word, word), "danger": word == "card_and_contact",
                    "rows": ["، ".join(f"{key}: {value}" for key, value in row.items()) for row in rows if isinstance(row, dict)],
                    "more": _count(more.get(word))}
                   for word, rows in (report.get("differences") or {}).items() if isinstance(rows, list)]
    staff = [row for row in report.get("staff") or [] if isinstance(row, dict)]
    created = str(report.get("created", ""))
    try:
        created = when(datetime.fromisoformat(created.replace("Z", "+00:00")))
    except (ValueError, OverflowError):
        pass
    return {"created": created, "content_only": report.get("scope") == "content", "videos": bool(report.get("videos")),
            "foreign": bool(report.get("foreign")), "lost_users": _count(lost.get("users")), "lost_orders": _count(lost.get("orders")),
            "counts": counts, "staff": staff, "staff_more": _count(report.get("staff_more")), "differences": differences,
            "absent": [str(app) for app in report.get("apps_not_installed") or []],
            "themes_removed": [str(key)[:80] for key in report.get("themes_removed") or []],
            "extensions_off": [str(key)[:80] for key in report.get("extensions_off") or []]}


@_superuser
def job_state(request, job):
    """Asked by the page while it waits."""
    found = job_of(request, job) if available() else None
    if not found:
        return JsonResponse({"state": "gone", "watch": "gone"})
    return JsonResponse({"state": found["state"], "watch": _watch(found, stop_of(request, job))})


@_superuser
@require_POST
@sensitive_post_parameters("password", "code", "file_password")
@_switched_on
def restore(request):
    target = request.POST.get("target", "")
    if not ID.fullmatch(target):
        return _home(request, "این فایل پیدا نشد.")
    own = any(entry["id"] == target for entry in kept())
    if not own and not request.POST.get("file_password"):
        return _home(request, "رمز فایل را بنویسید.")
    return _job(submit(request, "backup.restore", target, proof=_proof(request),
                       file_password=None if own else request.POST["file_password"]))


@_superuser
@require_POST
@_switched_on
def stop(request):
    target = request.POST.get("target", "")
    if not JOB.fullmatch(target):
        return _home(request, "این کار پیدا نشد.")
    submit(request, "backup.stop", target)
    messages.info(request, "درخواست توقف فرستاده شد. تا چند ثانیهٔ دیگر وضعیت کار عوض می‌شود.")
    return _job(target)


@_superuser
@require_POST
@sensitive_post_parameters("password", "code")
@_switched_on
def back(request):
    current = _read("current.json", {}).get("back")
    target = request.POST.get("target", "")
    if not (isinstance(current, dict) and target == current.get("mark") and ID.fullmatch(target)):
        return _home(request, "حالت پیشینی برای برگشتن نیست.")
    return _job(submit(request, "backup.back", target, proof=_proof(request)))


@_superuser
@require_POST
@sensitive_post_parameters("password", "code")
@_switched_on
def delete(request):
    target = request.POST.get("target", "")
    if not any(entry["id"] == target for entry in kept()):
        return _home(request, "این بکاپ پیدا نشد.")
    return _job(submit(request, "backup.delete", target, proof=_proof(request)))


@_superuser
@require_POST
@sensitive_post_parameters("password", "code", "file_password", "file_password_again")
@_switched_on
def prepare(request):
    """A backup holds the data of every buyer: whoever takes it out has done the second step (SEC, docs/CMS-DESIGN.md)."""
    target = request.POST.get("target", "")
    if not any(entry["id"] == target for entry in kept()):
        return _home(request, "این بکاپ پیدا نشد.")
    if not security.needs_code(request.user):
        return _home(request, "برای دانلود، اول ورود دومرحله‌ای را روشن کنید.")
    chosen = request.POST.get("file_password", "")
    if len(chosen) < PASSWORD_LENGTH or chosen != request.POST.get("file_password_again"):
        messages.error(request, "رمز فایل دست‌کم ۱۲ نویسه است و دو خانه باید یکی باشند.")
        return HttpResponseRedirect(reverse("admin:recovery_backup", args=[target]))
    return _job(submit(request, "backup.prepare", target, file_password=chosen, proof=_proof(request)))


# ---------- the download

def download_path(name):
    return Path(settings.BACKUP_ROOT) / f"{name}-download.cmsbackup"


RANGE = re.compile(r"bytes=(\d{0,15})-(\d{0,15})")


def _range(header, size):
    """(first, last) for one range, None for the whole file, False when it cannot be given."""
    match = RANGE.fullmatch(header or "")
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first == "":
        first, last = max(size - int(last), 0), size - 1
        return (first, last) if int(match[2]) else False
    first, last = int(first), min(int(last) if last else size - 1, size - 1)
    if first >= size or first > last:
        return False
    return first, last


def _pieces(file, length):
    with file:
        while length > 0 and (piece := file.read(min(length, 1024 * 1024))):
            length -= len(piece)
            yield piece


@_superuser
def download(request, name):
    """The copy that the operator locked with the chosen password. Every piece asks for the right again (BAK-4)."""
    if not security.needs_code(request.user):
        return _home(request, "برای دانلود، اول ورود دومرحله‌ای را روشن کنید.")
    try:
        if not (ID.fullmatch(name) and any(entry["id"] == name for entry in kept())):
            raise OSError
        file = open(download_path(name), "rb")
    except OSError:
        return _home(request, "فایل دانلود پیدا نشد. یک بار دیگر آماده‌اش کنید.")
    state = os.fstat(file.fileno())
    etag = f'"{state.st_mtime_ns:x}-{state.st_size:x}"'
    wanted = request.headers.get("Range")
    if request.headers.get("If-Range") not in (None, etag):
        wanted = None  # prepared again since: the pieces would not fit together
    found = _range(wanted, state.st_size)
    if found is False:
        file.close()
        return HttpResponse(status=416, headers={"Content-Range": f"bytes */{state.st_size}"})
    first, last = found or (0, state.st_size - 1)
    # Every start is written down: leaving out the first byte must not leave out the line.
    security.record(request, request.user, DOWNLOADED + name + (f" (از بایت {first})" if first else ""))
    file.seek(first)
    host = re.sub(r"[^a-z0-9.-]", "", _site_name().lower())
    response = StreamingHttpResponse(_pieces(file, last - first + 1), status=206 if found else 200, content_type="application/octet-stream")
    response["Content-Length"] = last - first + 1
    response["Accept-Ranges"] = "bytes"
    response["ETag"] = etag
    response["Cache-Control"] = "private, no-store"
    response["X-Accel-Buffering"] = "no"
    response["Content-Disposition"] = f'attachment; filename="{host}-{name}.cmsbackup"'
    if found:
        response["Content-Range"] = f"bytes {first}-{last}/{state.st_size}"
    return response


# ---------- the upload of a file from outside

class Incoming(Store):
    """Pieces wait in .parts; only a whole file gets the name under which the operator reads it."""

    def __init__(self):
        super().__init__(backups.request_folder() / "incoming", ("cmsbackup",), container.LIMITS.total, KEEP_FREE)

    def _final(self, info):
        return self.root / f"{info['key']}.part"

    def whole(self, key):
        info = self.info(key)
        return bool(info) and self._final(info).is_file()

    def arrived(self, person):
        """The files of this person that are here as a whole, newest first. The operator removes them after two days."""
        found = []
        for note in self.parts.glob("*.json") if self.parts.is_dir() else ():
            info = self.info(note.stem)
            if info and info["person"] == person and self.whole(note.stem):
                found.append((self._final(info).stat().st_mtime, {"key": info["key"], "name": info["name"], "whole": size_text(info["size"])}))
        return [info for _, info in sorted(found, key=lambda row: -row[0])]

    def cancel(self, key, person):
        """A whole file may be removed too: it is only a copy that waits."""
        info = self._own(key, person)
        with self._lock(key):
            self._part(key).unlink(missing_ok=True)
            self._final(info).unlink(missing_ok=True)
        self._forget(key)

    def done(self, key, person):
        info = self._own(key, person)
        final = self._final(info)
        if final.exists():
            return
        with self._lock(key):
            here = self._offset(key)
            if here != info["size"]:
                raise Refused("offset", 409, here)
            os.replace(self._part(key), final)


def _uploads(request):
    store, found = Incoming(), []
    for info in store.running(str(request.user.pk)):
        found.append({"key": info["key"], "name": info["name"], "size": info["size"], "offset": info["offset"],
                      "percent": info["offset"] * 100 // info["size"], "sent": size_text(info["offset"]), "whole": size_text(info["size"])})
    return found


def _problem(code, status, **more):
    return JsonResponse({"code": code, "error": UPLOAD_PROBLEMS[code], **more}, status=status)


def _step(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not (request.user.is_superuser and security.is_trusted_staff(request)):
            raise PermissionDenied
        if not available() and view.__name__ != "upload_unfinished":  # to ask what waits is no error: nothing does
            return _problem("off", 409)
        try:
            return JsonResponse(view(request, Incoming(), str(request.user.pk), *args, **kwargs))
        except Refused as refused:
            return _problem(refused.code, refused.status, **({} if refused.offset is None else {"offset": refused.offset}))
    return never_cache(wrapped)


def _public(info):
    return {name: info[name] for name in ("key", "name", "size", "offset", "sample") if name in info}


@_step
def upload_unfinished(request, store, person):
    """Also a fresh CSRF token: after logging in again in another tab the one in the open page is worth nothing."""
    return {"token": get_token(request), "uploads": [_public(info) for info in store.running(person)]}


@_step
def upload_start(request, store, person):
    size = request.POST.get("size", "")
    if not re.fullmatch(r"[0-9]{1,15}", size):
        raise Refused("form", 400)
    name = "".join(c for c in request.POST.get("name", "") if c.isprintable())
    return _public(store.start(person, name, int(size)))


@_step
def upload_state(request, store, person, key):
    return _public(store.state(key, person))


@_step
def upload_chunk(request, store, person, key):
    offset = request.GET.get("offset", "")
    if request.content_type != "application/octet-stream" or not re.fullmatch(r"[0-9]{1,15}", offset):
        raise Refused("form", 400)
    data = request.read(CHUNK + 1)
    if len(data) <= CHUNK and str(len(data)) != request.META.get("CONTENT_LENGTH"):
        raise Refused("form", 400)
    return {"offset": store.add(key, person, int(offset), data)}


@_step
def upload_finish(request, store, person, key):
    store.done(key, person)
    return {"key": key}


@_step
def upload_cancel(request, store, person, key):
    store.cancel(key, person)
    return {}


def urls(admin_site):
    def page(address, view, name, only=require_GET):
        return path("recovery/" + address, admin_site.admin_view(only(view)), name="recovery_" + name)

    def step(address, view, name, only=require_POST):
        return page("upload/" + address, view, "upload_" + name, only)

    return [
        page("", home, "home"),
        page("new/", new, "new", require_POST),
        page("check/", check, "check", require_POST),
        page("restore/", restore, "restore", require_POST),
        page("stop/", stop, "stop", require_POST),
        page("back/", back, "back", require_POST),
        page("delete/", delete, "delete", require_POST),
        page("prepare/", prepare, "prepare", require_POST),
        page("backup/<slug:name>/", backup_page, "backup"),
        page("file/<slug:name>/", download, "download"),
        page("job/<uuid:job>/", lambda request, job: job_page(request, str(job)), "job"),
        page("job/<uuid:job>/state/", lambda request, job: job_state(request, str(job)), "job_state"),
        step("unfinished/", upload_unfinished, "unfinished", require_GET),
        step("start/", upload_start, "start"),
        step("<slug:key>/state/", upload_state, "state", require_GET),
        step("<slug:key>/chunk/", upload_chunk, "chunk"),
        step("<slug:key>/finish/", upload_finish, "finish"),
        step("<slug:key>/cancel/", upload_cancel, "cancel"),
    ]
