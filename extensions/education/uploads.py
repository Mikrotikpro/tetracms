"""Sending videos from the form of a lesson, and the list of the video files."""
import re
from datetime import datetime
from functools import wraps

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from cms_core.api import may
from cms_core.api.panel import CHUNK, GB, Refused, Store, page_name, page_of_panel, record, size_text, when

from . import videos
from .models import Lesson

MAX_SIZE = 4 * GB
KEEP_FREE = 10 * GB  # the disk is shared with other sites
EXTENSIONS = ("mp4", "m4v", "webm")
TEXTS = {
    "type": "این نوع فایل پذیرفته نمی‌شود. ویدیو را به MP4 تبدیل کنید و دوباره انتخاب کنید.",
    "size": "بیشترین اندازه ۴ گیگابایت است. با کیفیت 1080p خروجی بگیرید یا درس را دو قسمت کنید.",
    "yours": "دو ویدیوی نیمه‌تمام دارید. اول یکی از آن‌ها را تمام یا پاک کنید.",
    "all": "الان چهار ویدیوی دیگر در راه است. کمی بعد دوباره امتحان کنید.",
    "space": "روی سرور جای کافی نیست. باید دست‌کم ۱۰ گیگابایت آزاد بماند. ویدیوهای بی‌استفاده را پاک کنید.",
    "unknown": "این فرستادن دیگر روی سرور نیست. ویدیو را دوباره انتخاب کنید.",
    "offset": "بخشی از فایل جا افتاده است و از همان‌جا دوباره فرستاده می‌شود.",
    "chunk": "تکهٔ فرستاده‌شده بزرگ‌تر از حد است.",
    "length": "این تکه با اندازهٔ فایل جور نیست.",
    "broken": "فایل رسیده یک ویدیوی سالم نیست. خود فایل را یک بار پخش کنید و ببینید درست است.",
    "finished": "این ویدیو کامل رسیده است. از «فایل‌های ویدیو» می‌توانید پاکش کنید.",
    "form": "درخواست درست نبود. صفحه را تازه کنید و دوباره امتحان کنید.",
    "right": "نقش شما اجازهٔ گذاشتن ویدیو را ندارد. از مدیر کل بخواهید.",
}


def store():
    return Store(settings.PRIVATE_MEDIA_ROOT / "uploads", EXTENSIONS, MAX_SIZE, KEEP_FREE)


def is_video(head, extension):
    if extension == "webm":
        return head.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in head
    return head[4:8] == b"ftyp"


def may_upload(request):
    """Every colleague who works on lessons, a teacher included: an upload belongs to whoever sends it."""
    return may(request.user, "change", Lesson) or may(request.user, "add", Lesson) or may(request.user, "education.teach_course")


def may_browse(request):
    """All video files, with the lessons that show them. Not for a teacher."""
    return may(request.user, "change", Lesson) or may(request.user, "add", Lesson) or may(request.user, "view", Lesson)


# ---------- the video field of the lesson form

class VideoInput(forms.TextInput):
    """A plain text field with a path; upload.js puts the upload box in front of it."""
    template_name = "panel/upload_field.html"
    browse = True  # the list of all video files; not for a teacher

    class Media:
        js = ["panel/upload.js"]
        css = {"all": ["panel/upload.css"]}

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        file = value and _inside(value)
        info = file and file.is_file() and store().info(file.stem)
        context["upload"] = {
            "unfinished": reverse("admin:uploads_unfinished"), "start": reverse("admin:uploads_start"),
            # The page puts the id of the upload in the place of the zeros.
            "step": reverse("admin:uploads_state", args=["0" * 32]).removesuffix("state/"),
            "list": reverse("admin:uploads_list") if self.browse else "", "chunk": CHUNK, "max": MAX_SIZE, "extensions": " ".join(EXTENSIONS),
            "label": (info and info["name"]) or (value or "").rpartition("/")[2],
            "size": size_text(file.stat().st_size) if file and file.is_file() else "",
        }
        return context


def _inside(name):
    """The path in the video folder, or None when it leads out of it."""
    root = settings.PRIVATE_MEDIA_ROOT.resolve()
    try:
        file = (root / name).resolve()
    except (OSError, ValueError):
        return None
    return file if file.is_relative_to(root) else None


class LessonForm(forms.ModelForm):
    class Meta:
        model = Lesson
        fields = "__all__"
        widgets = {"video": VideoInput}
        help_texts = {
            "video": "نشانی فایل داخل پوشهٔ ویدیوها، مثل jame/01.mp4. برای فایلی که با SFTP روی سرور گذاشته‌اید.",
            "minutes": "با گذاشتن ویدیو خودش پر می‌شود.",
        }

    teacher = None  # set by the panel for somebody who may only touch their own courses, see admin.TeacherVideos

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.teacher and "video" in self.fields:
            self.fields["video"].widget.browse = False

    def clean_video(self):
        name = self.cleaned_data["video"].strip()
        if name and "video" in self.changed_data:
            file = _inside(name)
            if file and (videos.is_hidden(file) or file.suffix.lower() not in videos.TYPES):
                raise ValidationError("این فایل ویدیو نیست. فقط MP4، M4V، WebM یا MOV.")
            if self.teacher and not _of_teacher(self.teacher, name):
                raise ValidationError("فقط ویدیویی را بگذارید که خودتان فرستاده‌اید یا در دورهٔ خودتان استفاده شده است.")
        return name


def _of_teacher(user, name):
    """Somebody else's video, named in a lesson of one's own course, would open it: the path alone decides what is played."""
    file = _inside(name)
    if not file:
        return False
    relative = file.relative_to(settings.PRIVATE_MEDIA_ROOT.resolve()).as_posix()
    uploads = store()
    if relative.startswith("uploads/") and uploads.file(relative.removeprefix("uploads/")):
        if (uploads.info(file.stem) or {}).get("person") == str(user.pk):
            return True
    return any(_inside(video) == file for video in
               Lesson.objects.filter(section__course__teacher=user.pk).exclude(video="").values_list("video", flat=True))


# ---------- upload steps, called by upload.js

def _problem(code, status, **more):
    return JsonResponse({"code": code, "error": TEXTS[code], **more}, status=status)


def _step(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        # Before anything of the body is read.
        if not may_upload(request):
            return _problem("right", 403)
        try:
            return JsonResponse(view(request, *args, **kwargs))
        except Refused as refused:
            return _problem(refused.code, refused.status, **({} if refused.offset is None else {"offset": refused.offset}))
    return never_cache(wrapped)


def _person(request):
    return str(request.user.pk)


def _public(info):
    return {name: info[name] for name in ("key", "name", "size", "offset", "place", "sample") if name in info}


@_step
def unfinished(request):
    """Also a fresh CSRF token: after logging in again in another tab the one in the open page is worth nothing."""
    found = store().running(_person(request))
    return {"token": get_token(request), "uploads": [{**_public(info), "when": when(_moment(info["touched"]))} for info in found]}


@_step
def start(request):
    size, place = request.POST.get("size", ""), request.POST.get("place", "")
    if not re.fullmatch(r"[0-9]{1,15}", size) or not re.fullmatch(r"[0-9]{0,19}", place):
        raise Refused("form", 400)
    # The name is only a label for people; it never becomes a part of a path.
    name = "".join(c for c in request.POST.get("name", "") if c.isprintable())
    return _public(store().start(_person(request), name, int(size), place=place))


@_step
def state(request, key):
    return _public(store().state(key, _person(request)))


@_step
def chunk(request, key):
    if request.content_type != "application/octet-stream":
        raise Refused("form", 415)
    offset = request.GET.get("offset", "")
    if not re.fullmatch(r"[0-9]{1,15}", offset):
        raise Refused("form", 400)
    data = request.read(CHUNK + 1)
    if len(data) <= CHUNK and str(len(data)) != request.META.get("CONTENT_LENGTH"):
        raise Refused("length", 400)  # cut off on the way
    return {"offset": store().add(key, _person(request), int(offset), data)}


@_step
def finish(request, key):
    file = store().finish(key, _person(request), is_video)
    return {"video": file.relative_to(settings.PRIVATE_MEDIA_ROOT).as_posix(), "size": size_text(file.stat().st_size)}


@_step
def cancel(request, key):
    store().cancel(key, _person(request))
    return {}


# ---------- the list of files

def _moment(seconds):
    return datetime.fromtimestamp(seconds, timezone.get_default_timezone())


def _lessons_by_file():
    used = {}
    for lesson in Lesson.objects.exclude(video="").select_related("section__course"):
        file = _inside(lesson.video)
        if file:
            used.setdefault(file, []).append(lesson)
    return used


def _files():
    root, uploads, used = settings.PRIVATE_MEDIA_ROOT.resolve(), store(), _lessons_by_file()
    found = []
    for file in root.rglob("*"):
        if file.suffix.lower() not in videos.TYPES or videos.is_hidden(file) or not file.is_file():
            continue
        name, state = file.relative_to(root).as_posix(), file.stat()
        own = name.startswith("uploads/") and uploads.file(name.removeprefix("uploads/"))
        info = own and uploads.info(file.stem)
        found.append({
            "path": name, "name": info["name"] if info else name, "size": state.st_size, "size_text": size_text(state.st_size),
            "time": state.st_mtime, "when": when(_moment(state.st_mtime)), "lessons": used.get(file.resolve(), []), "own": bool(own),
        })
    return sorted(found, key=lambda item: -item["time"])


def video_list(request):
    if not may_browse(request):
        raise PermissionDenied
    query, files = request.GET.get("q", "").strip(), _files()
    shown = [item for item in files if query.lower() in " ".join([item["name"], item["path"], *map(str, item["lessons"])]).lower()]
    if request.GET.get("unused"):
        shown = [item for item in shown if not item["lessons"]]
    return render(request, "panel/upload_list.html", {
        **page_of_panel(request, "فایل‌های ویدیو"), "lesson_page": page_name(Lesson, "change"), "lessons_page": page_name(Lesson, "changelist"),
        "page": Paginator(shown, 50).get_page(request.GET.get("p")), "query": query, "unused": bool(request.GET.get("unused")),
        "count": len(files), "total": size_text(sum(item["size"] for item in files)), "free": size_text(store().free()),
        "low": store().free() < 2 * KEEP_FREE, "may_delete": may(request.user, "delete", Lesson),
        "unfinished": [{**info, "percent": info["offset"] * 100 // info["size"], "size_text": size_text(info["size"]),
                        "when": when(_moment(info["touched"]))} for info in store().running(_person(request))],
    })


def video_delete(request):
    if not may(request.user, "delete", Lesson):
        raise PermissionDenied
    name = request.POST.get("path", "")
    file = store().file(name.removeprefix("uploads/")) if name.startswith("uploads/") else None
    if not file:
        raise Http404
    info = store().info(file.stem)
    label = info["name"] if info else name
    if file.resolve() in _lessons_by_file():
        messages.error(request, f"«{label}» حذف نشد، چون در یک درس استفاده شده است.")
    else:
        store().delete(file)
        record(request, Lesson(title=label), f"فایل ویدیو حذف شد: {name}")
        messages.success(request, f"ویدیوی «{label}» حذف شد.")
    return HttpResponseRedirect(reverse("admin:uploads_list"))


def unfinished_delete(request, key):
    """The same as cancel, as a button that works without a script."""
    if not may_upload(request):
        raise PermissionDenied
    try:
        store().cancel(key, _person(request))
    except Refused as refused:
        if refused.status == 404:
            raise Http404 from None
        messages.error(request, TEXTS[refused.code])
    else:
        messages.success(request, "ویدیوی نیمه‌تمام پاک شد.")
    return HttpResponseRedirect(reverse("admin:uploads_list" if may_browse(request) else "admin:index"))


# ---------- hooks of the panel

def panel_urls(admin_site):
    def page(address, view, name, only=require_GET):
        return path(address, admin_site.admin_view(only(view)), name=name)

    return [
        page("videos/", video_list, "uploads_list"),
        page("videos/delete/", video_delete, "uploads_delete", require_POST),
        page("videos/upload/", start, "uploads_start", require_POST),
        page("videos/upload/unfinished/", unfinished, "uploads_unfinished"),
        page("videos/upload/<str:key>/state/", state, "uploads_state"),
        page("videos/upload/<str:key>/chunk/", chunk, "uploads_chunk", require_POST),
        page("videos/upload/<str:key>/finish/", finish, "uploads_finish", require_POST),
        page("videos/upload/<str:key>/cancel/", cancel, "uploads_cancel", require_POST),
        page("videos/upload/<str:key>/delete/", unfinished_delete, "uploads_unfinished_delete", require_POST),
    ]


def tiles(request):
    if not (may_upload(request) and may_browse(request)):
        return []
    free = store().free()
    return [{"title": size_text(free), "text": "جای آزاد روی سرور", "url": reverse("admin:uploads_list"), "hot": free < KEEP_FREE}]


def panel_items(request):
    allowed = may_browse(request)
    return [{"group": "دوره‌ها", "title": "فایل‌های ویدیو", "url": reverse("admin:uploads_list")}] if allowed else []
