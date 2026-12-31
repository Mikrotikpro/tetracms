"""The second step of the staff login: a six-digit number from an app on the phone (TOTP, RFC 6238) or a backup code.

It is optional for each person. The secret is stored encrypted; when SECRET_KEY has changed it cannot be read, and then the
panel stays closed for that person until `manage.py reset_2fa EMAIL`.
"""
import base64
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote, urlencode, urlsplit

import segno
from django.conf import settings
from django.contrib import admin, messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.crypto import salted_hmac
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from cms_core.base import browsers, throttle
from cms_core.base.text import to_ascii_digits

from . import security
from .crypto import decrypt, encrypt
from .models import StaffDevice

STEP = 30
SETUP_TIME = 15 * 60
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # without i, l, o, 0 and 1
WRONG = "این کد درست نیست یا وقتش گذشته. عدد تازهٔ برنامه را بنویسید و ببینید ساعت گوشی درست باشد."


# ---------- numbers and codes

def number(secret, step):
    digest = hmac.digest(base64.b32decode(secret), struct.pack(">Q", step), "sha1")
    start = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[start:start + 4])[0] & 0x7FFFFFFF) % 1_000_000:06}"


def matching_steps(secret, code):
    """The moments at which the app showed this number. One step early or late is fine: clocks differ."""
    now = int(time.time()) // STEP
    return [step for step in (now - 1, now, now + 1) if hmac.compare_digest(number(secret, step), code)]


def tidy(text):
    return re.sub(r"[^a-z0-9]", "", to_ascii_digits(text or "").lower())


def digest(user_id, code):
    return salted_hmac("cms.backup-code", f"{user_id}:{tidy(code)}", algorithm="sha256").hexdigest()


def new_backup_codes():
    """59 bits each. Only their digests are stored, so they can be shown only now."""
    letters = ("".join(secrets.choice(ALPHABET) for _ in range(12)) for _ in range(10))
    return [f"{code[:4]}-{code[4:8]}-{code[8:]}" for code in letters]


def use_number(device, code):
    secret = decrypt(device.secret)
    # The condition is part of the UPDATE: of two requests with the same number only one changes the row.
    return bool(secret) and any(
        StaffDevice.objects.filter(pk=device.pk, secret=device.secret, confirmed=True, last_step__lt=step).update(last_step=step)
        for step in matching_steps(secret, code))


def use_backup_code(device, code):
    wanted = digest(device.user_id, code)
    with transaction.atomic():
        row = StaffDevice.objects.select_for_update().filter(pk=device.pk, confirmed=True).first()
        if not row or not decrypt(row.secret) or wanted not in row.backup_codes:
            return False
        row.backup_codes = [other for other in row.backup_codes if other != wanted]
        row.save(update_fields=["backup_codes"])
    return True


def code_problem(request, device, text):
    """"" when the code is right, and then it is used up. Five wrong ones in 15 minutes lock it for this person everywhere."""
    key = ("second-step", str(device.user_id))
    if not throttle.take(5, *key):
        return security.Locked("کد اشتباه زیاد وارد شد. یک ربع دیگر دوباره امتحان کنید.")
    code = tidy(text)
    if not (use_number if len(code) == 6 else use_backup_code)(device, code):
        security.record_failure(request, request.user, "کد دوم درست نبود.")
        return security.Problem(WRONG)
    throttle.clear(*key)
    return ""


# ---------- the login

def ask(request, device):
    """The page between the password and the panel."""
    from cms_core.base.views import safe_next

    problem = ""
    if request.method == "POST":
        problem = code_problem(request, device, request.POST.get("code"))
        if not problem:
            request.session.cycle_key()
            request.session[security.MARK] = security.mark(request, device)
            device.refresh_from_db()
            is_backup = len(tidy(request.POST["code"])) != 6
            security.record(request, request.user, "با یک کد اضطراری وارد شد." if is_backup else "با کد گوشی وارد شد.")
            if is_backup:
                messages.warning(request, f"با یک کد اضطراری وارد شدید. {len(device.backup_codes)} کد مانده است.")
            answer = redirect(safe_next(request) or "admin:index")
            browsers.remember(request, answer, request.user)
            return answer
    answer = render(request, "panel/security_code.html", {
        **admin.site.each_context(request), "title": "کد دوم ورود", "problem": problem, "next": safe_next(request),
        "readable": bool(decrypt(device.secret)), "email": request.user.email,
    }, status=getattr(problem, "status", 200))
    add_never_cache_headers(answer)
    return answer


# ---------- my own second step

def address(user, secret):
    """What the QR picture says. The name of the site is its host: some apps show Persian names as question marks."""
    site = urlsplit(settings.SITE_URL).hostname
    return f"otpauth://totp/{quote(f'{site}:{user.email}')}?{urlencode({'secret': secret, 'issuer': site})}"


def waiting_secret(request):
    """A new secret waits in the session of the person who typed the password, so that a present device goes on working
    and another session of the same person cannot see it or finish the job."""
    setup = request.session.get(security.SETUP)
    return decrypt(setup["secret"]) if setup and time.time() - setup["at"] < SETUP_TIME else ""


def start(request, device):
    problem = security.password_problem(request, request.POST.get("password"))
    if not problem and device:  # a new phone in place of the old one
        problem = code_problem(request, device, request.POST.get("code"))
    if not problem:
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        request.session[security.SETUP] = {"secret": encrypt(secret), "at": time.time()}
    return problem


def confirm(request, device):
    """Returns the problem and the backup codes."""
    secret = waiting_secret(request)
    steps = matching_steps(secret, tidy(request.POST.get("code"))) if secret else []
    if not steps:
        return (security.Problem(WRONG) if secret else ""), None
    codes = new_backup_codes()
    device, _ = StaffDevice.objects.update_or_create(user=request.user, defaults={
        "secret": encrypt(secret), "confirmed": True, "last_step": steps[-1],
        "backup_codes": [digest(request.user.pk, code) for code in codes]})
    del request.session[security.SETUP]
    request.session[security.MARK] = security.mark(request, device)
    security.record(request, device, "ورود دومرحله‌ای را روشن کرد.")
    return "", codes


def renew(request, device):
    problem = security.password_problem(request, request.POST.get("password"))
    if problem:
        return problem, None
    codes = new_backup_codes()
    StaffDevice.objects.filter(pk=device.pk).update(backup_codes=[digest(request.user.pk, code) for code in codes])
    security.record(request, device, "کدهای اضطراری تازه گرفت.")
    return "", codes


def switch_off(request, device):
    if security.two_step_required(request.user):
        return security.Problem("برای نقش شما ورود دومرحله‌ای اجباری است و خاموش نمی‌شود.")
    problem = security.password_problem(request, request.POST.get("password")) \
        or code_problem(request, device, request.POST.get("code"))
    if not problem:
        security.record(request, device, "ورود دومرحله‌ای را خاموش کرد.")
        device.delete()
    return problem


@never_cache
@require_http_methods(["GET", "POST"])
def page(request):
    device, action = security.device_of(request.user), request.POST.get("action", "")
    problem, codes, here = "", None, reverse("admin:security_two_step")
    if request.method == "POST":
        if action == "start":
            problem = start(request, device)
        elif action == "confirm":
            problem, codes = confirm(request, device)
        elif action == "codes" and device:
            problem, codes = renew(request, device)
        elif action == "off" and device:
            problem = switch_off(request, device)
            if not problem:
                messages.success(request, "ورود دومرحله‌ای خاموش شد. از این به بعد فقط رمز لازم است.")
        elif action == "cancel":
            request.session.pop(security.SETUP, None)
        if not problem and not codes:
            return redirect(here)  # a reload must not repeat it
    secret = "" if codes else waiting_secret(request)
    return render(request, "panel/security_two_step.html", {
        **admin.site.each_context(request), "title": "ورود دومرحله‌ای", "device": security.device_of(request.user),
        "action": action, "problem": problem, "codes": codes, "file": codes and quote("\r\n".join(codes)),
        "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
        "qr": secret and mark_safe(segno.make(address(request.user, secret), error="m").svg_inline(
            svgclass="ui-qr", lineclass=None, omitsize=True, border=4)),
    }, status=getattr(problem, "status", 200))


def reset(user):
    """Switches it off for somebody who lost the phone and the codes, and logs them out everywhere."""
    device = StaffDevice.objects.filter(user_id=user.pk)
    found = device.exists()
    device.delete()
    throttle.clear("second-step", str(user.pk))
    return found, security.close_sessions(user)
