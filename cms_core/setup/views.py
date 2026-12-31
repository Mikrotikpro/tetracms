import hashlib
import os
import secrets
import socket
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import connection, transaction
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from cms_core.base.middleware import SITE
from cms_core.crypto import encrypt
from cms_core.models import Services, Text

from .forms import AdminForm, BackupForm, DomainForm, MessagesForm, SiteForm

WRONG_LIMIT = 10
STEPS = (("checks", "بررسی پیش‌نیازها", None), ("domain", "دامنه و HTTPS", DomainForm), ("site", "نام سایت", SiteForm),
         ("admin", "حساب مدیر کل", AdminForm), ("messages", "پیامک و تلگرام (اختیاری)", MessagesForm), ("backup", "بکاپ", BackupForm),
         ("summary", "خلاصه", None))
NAMES = [name for name, _, _ in STEPS]
LOCAL = ("localhost", "127.0.0.1", "[::1]")


def folder():
    return Path(settings.SETUP_DIR)


def closed():
    """For ever: once an administrator exists, or the wizard has finished."""
    return not settings.SETUP_CODE or (folder() / "done.env").exists() or get_user_model().objects.filter(is_superuser=True).exists()


class Guard:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host()
        host = host[:host.index("]") + 1] if host.startswith("[") else host.split(":")[0]
        if closed() and request.path != "/setup.css":  # the style alone stays, for the last page
            response = HttpResponse("The setup of this site is finished and closed.", status=404, content_type="text/plain")
        elif not request.is_secure() and (settings.SETUP_HTTPS or host not in LOCAL):
            # A password must never travel in the clear.
            response = HttpResponseForbidden("Open the setup over HTTPS, or through an SSH tunnel as http://localhost:PORT/",
                                             content_type="text/plain")
        else:
            response = self.get_response(request)
        response.headers["Content-Security-Policy"] = SITE
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "same-origin"  # "no-referrer" makes browsers send Origin: null, and every form fails
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


def digest():
    return hashlib.sha256(settings.SETUP_CODE.encode()).hexdigest()


def is_open(request):
    return request.session.get("code") == digest()


def write(name, text):
    with tempfile.NamedTemporaryFile("w", dir=folder(), delete=False, encoding="utf-8", newline="\n") as out:
        out.write(text)
    os.chmod(out.name, 0o644)  # read by install.sh, which runs as another user
    os.replace(out.name, folder() / name)


@require_http_methods(["GET", "POST"])
def unlock(request):
    if is_open(request):
        return redirect("setup_step", name=NAMES[0])
    claim, attempts = folder() / "claim", folder() / "attempts"
    wrong = int(attempts.read_text() or 0) if attempts.exists() else 0
    error = ""
    if wrong >= WRONG_LIMIT:
        error = "کد چند بار اشتباه وارد شد. دستور نصب را روی سرور دوباره اجرا کنید تا کد تازه بدهد."
    elif claim.exists() and claim.read_text() == digest():
        error = "این کد یک بار به کار رفته است. برای شروع دوباره، دستور نصب را روی سرور دوباره اجرا کنید."
    elif request.method == "POST":
        if secrets.compare_digest(request.POST.get("code", "").strip().lower().encode(), settings.SETUP_CODE.encode()):
            write("claim", digest())
            request.session.cycle_key()
            request.session["code"] = digest()
            return redirect("setup_step", name=NAMES[0])
        write("attempts", str(wrong + 1))
        error = "کد درست نیست."
    return render(request, "setup/unlock.html", {"error": error})


def checks():
    """[(state, text)]: ok, warn or fail."""
    found = []
    try:
        connection.ensure_connection()
        found.append(("ok", "پایگاه داده در دسترس است."))
    except Exception:
        found.append(("fail", "پایگاه داده جواب نمی‌دهد."))
    writable = os.access(folder(), os.W_OK)
    found.append(("ok" if writable else "fail", "پوشهٔ نصب قابل نوشتن است." if writable else "پوشهٔ نصب قابل نوشتن نیست."))
    host = folder() / "host.txt"  # what install.sh saw on the server
    if host.exists():
        for line in host.read_text(encoding="utf-8").splitlines():
            state, _, text = line.partition(" ")
            if state in ("ok", "warn", "fail") and text:
                found.append((state, text))
    return found


def summary(data):
    messages = data.get("messages", {})
    return [("دامنه", data["domain"]["domain"]), ("نام سایت", data["site"]["name"]),
            ("بخش فروش دوره", "بله" if data["site"]["courses"] else "خیر"), ("مدیر کل", data["admin"]["email"]),
            ("پیامک", "تنظیم می‌شود" if messages.get("kavenegar_key") else "بعداً"),
            ("تلگرام", "تنظیم می‌شود" if messages.get("telegram_token") else "بعداً"), ("منطقهٔ زمانی", data["backup"]["timezone"])]


@require_http_methods(["GET", "POST"])
def step(request, name):
    if not is_open(request):
        return redirect("setup_unlock")
    if name not in NAMES:
        raise Http404
    index = NAMES.index(name)
    _, title, form_class = STEPS[index]
    data = request.session.get("data", {})
    for before, _, needed in STEPS[:index]:  # no step is skipped
        if needed and before not in data:
            return redirect("setup_step", name=before)
    context = {"title": title, "number": index + 1, "total": len(STEPS), "name": name, "back": NAMES[index - 1] if index else ""}
    if name == "checks":
        context["checks"] = checks()
        context["blocked"] = any(state == "fail" for state, _ in context["checks"])
        if request.method == "POST" and not context["blocked"]:
            return redirect("setup_step", name=NAMES[1])
    elif name == "summary":
        context["rows"] = summary(data)
    else:
        initial = dict(data.get(name, {}))
        if name == "domain" and settings.SETUP_DOMAIN != "localhost":
            initial.setdefault("domain", settings.SETUP_DOMAIN)
        form = form_class(request.POST) if request.method == "POST" else form_class(initial=initial)
        if request.method == "POST" and form.is_valid():
            clean = dict(form.cleaned_data)
            if name == "admin":  # only the hash is kept
                clean = {"email": clean["email"].strip().lower(), "full_name": clean["full_name"], "password": make_password(clean["password"])}
            if name == "messages":
                for key in ("kavenegar_key", "telegram_token"):
                    clean[key] = encrypt(clean[key]) if clean[key] else ""
            request.session["data"] = {**data, name: clean}
            return redirect("setup_step", name=NAMES[index + 1])
        context["form"] = form
        if name == "domain":
            context["resolved"] = resolved(initial.get("domain", ""))
    return render(request, "setup/step.html", context)


def resolved(domain):
    """The address that the DNS gives for the domain, to compare with the server's by eye."""
    if not domain or domain == "localhost":
        return ""
    try:
        return socket.gethostbyname(domain)
    except OSError:
        return "هنوز پیدا نمی‌شود"


@require_POST
def finish(request):
    data = request.session.get("data", {})
    if not is_open(request):
        return redirect("setup_unlock")
    for name, _, needed in STEPS:
        if needed and name not in data:
            return redirect("setup_step", name=name)
    admin, site, messages = data["admin"], data["site"], data["messages"]
    with transaction.atomic():
        user_model = get_user_model()
        user_model.objects.create(email=admin["email"], full_name=admin["full_name"], password=admin["password"], is_staff=True,
                                  is_superuser=True)
        Text.objects.update_or_create(key="brand", defaults={"value": site["name"]})
        if messages["kavenegar_key"] or messages["telegram_token"]:
            row = Services.load()
            row.kavenegar_key, row.kavenegar_template = messages["kavenegar_key"], messages["kavenegar_template"]
            row.telegram_token, row.telegram_chat = messages["telegram_token"], messages["telegram_chat"]
            row.sms_enabled, row.telegram_enabled = bool(messages["kavenegar_key"]), bool(messages["telegram_token"])
            row.save()
        # Last, so that a failure above leaves the wizard open.
        write("done.env", f"DOMAIN={data['domain']['domain']}\nPARTS={'education sales' if site['courses'] else ''}\n"
                          f"TZ={data['backup']['timezone']}\n")
    request.session.flush()
    return render(request, "setup/done.html", {"address": f"https://{data['domain']['domain']}/{settings.ADMIN_PATH}/"})


@require_GET
def style(request):
    return HttpResponse((Path(__file__).parent / "setup.css").read_bytes(), content_type="text/css; charset=utf-8")
