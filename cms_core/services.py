"""SMS, Telegram and maintenance mode."""
import json
import logging
import re
import secrets
from functools import wraps
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.validators import RegexValidator
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, reverse
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_POST

from cms_core.base import seo, sms

from . import security, state
from .admin_base import ReadOnly, SingletonAdmin, SuperuserOnly
from .crypto import decrypt, encrypt
from .models import Services

log = logging.getLogger("cms")
TELEGRAM = "https://api.telegram.org"
RETRY_AFTER = 3600
TESTS = 5  # in ten minutes, both test buttons together
SEARCHES = 10

NOT_NOW = "چند دقیقهٔ دیگر دوباره امتحان کنید."
SMS_PROBLEMS = {
    401: "حساب کاوه‌نگار غیرفعال است. وارد پنل کاوه‌نگار شوید یا با پشتیبانی آن تماس بگیرید.",
    403: "کلید کاوه‌نگار درست نیست. کلید را از پنل کاوه‌نگار دوباره کپی و این‌جا ذخیره کنید.",
    407: "کاوه‌نگار به این سرور اجازه نمی‌دهد. در پنل کاوه‌نگار، تنظیمات امنیتی، محدودیت IP را بررسی کنید.",
    409: "کاوه‌نگار الان جواب نمی‌دهد. " + NOT_NOW,
    411: "کاوه‌نگار شمارهٔ موبایل شما را قبول نکرد. شماره را در «فهرست دانشجوها»، حساب خودتان، بررسی کنید.",
    418: "اعتبار حساب کاوه‌نگار تمام شده است. در پنل کاوه‌نگار حساب را شارژ کنید.",
    424: "کاوه‌نگار این الگو را پیدا نکرد. نام الگو را بررسی کنید؛ اگر درست است، هنوز تأیید نشده و باید صبر کنید.",
    426: "حساب کاوه‌نگار شما «سرویس پیشرفته» ندارد و بدون آن کد فرستاده نمی‌شود. از پشتیبانی کاوه‌نگار بخواهید آن را فعال کند.",
    429: "کاوه‌نگار سرور سایت را موقتاً محدود کرده است. یک ساعت دیگر دوباره امتحان کنید.",
    432: "در متن الگو جای کد خالی است. در پنل کاوه‌نگار، \u2066%token\u2069 را در متن الگو بگذارید.",
    501: "حساب کاوه‌نگار هنوز آزمایشی است و فقط به شمارهٔ صاحب حساب پیامک می‌دهد. ثبت‌نام را در پنل کاوه‌نگار کامل کنید.",
    "connect": "سرور سایت به کاوه‌نگار وصل نشد. " + NOT_NOW,
    "bad": "جواب کاوه‌نگار خوانده نشد. " + NOT_NOW,
}
SMS_PROBLEMS[416], SMS_PROBLEMS[451] = SMS_PROBLEMS[407], SMS_PROBLEMS[429]
TELEGRAM_PROBLEMS = {
    401: "توکن ربات درست نیست. توکن را از \u2066@BotFather\u2069 دوباره کپی و این‌جا ذخیره کنید.",
    403: "ربات اجازهٔ پیام دادن ندارد. در تلگرام ربات را باز کنید و «Start» را بزنید؛ اگر خبرها به گروه یا کانال می‌رود، ربات را دوباره عضو آن کنید.",
    409: "این ربات به برنامهٔ دیگری وصل است. در \u2066@BotFather\u2069 یک ربات تازه فقط برای این سایت بسازید.",
    429: "تلگرام می‌گوید پیام‌ها زیاد شده‌اند. " + NOT_NOW,
    "connect": "سرور سایت به تلگرام وصل نشد. تلگرام روی سرورهای داخل ایران معمولاً بسته است. از مسئول سرور بخواهید راه api.telegram.org را باز کند.",
    "bad": "جواب تلگرام خوانده نشد. " + NOT_NOW,
}
TELEGRAM_PROBLEMS[404] = TELEGRAM_PROBLEMS[401]

_TURNS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # signs that turn the text around and hide who it is
_background = sms.Background()  # apart from the SMS, so that a blocked Telegram never delays a recovery code


# Telegram

def _telegram(token, method, **data):
    """(problem in Persian or "", result). The text of Telegram itself goes nowhere."""
    status, answer = sms.call(f"{TELEGRAM}/bot{token}/{method}", urlencode(data).encode())
    if status == 200 and answer.get("ok") is True:
        return "", answer.get("result")
    log.error("telegram refused %s: %s", method, status)
    if status == 400:
        parameters = answer.get("parameters")
        if isinstance(parameters, dict) and "migrate_to_chat_id" in parameters:
            return "شناسهٔ این گروه در تلگرام عوض شده است. دوباره «پیدا کردن گفتگوی من» را بزنید و گروه را انتخاب کنید.", None
        return "تلگرام این گفتگو را پیدا نکرد. به ربات یک پیام بدهید، «پیدا کردن گفتگوی من» را بزنید و دوباره انتخاب کنید.", None
    return TELEGRAM_PROBLEMS.get(status, f"تلگرام پیام را نپذیرفت (کد {status}). {NOT_NOW}"), None


def _send(token, chat, text):
    # No parse_mode: names with < or _ arrive as they are.
    return _telegram(token, "sendMessage", chat_id=chat, text=text[:4000], link_preview_options=json.dumps({"is_disabled": True}))[0]


def notify_owner(text):
    """Plain text to the owner's Telegram, in the background. True when it is on its way; never raises.
    Call it after the commit, and put no personal data in the text."""
    try:
        services = state.current().services
        token = decrypt(services.telegram_token) if services.telegram_enabled and services.telegram_chat else ""
        return bool(token) and _background.run(_send, token, services.telegram_chat, text)
    except Exception as error:
        log.error("telegram message not sent: %s", type(error).__name__)
        return False


def _chats(updates):
    """[[id, name, kind]] of everybody who wrote to the bot or added it, newest first. The names come from strangers."""
    found, gone = {}, set()
    for update in reversed(updates if isinstance(updates, list) else []):
        for key in ("message", "channel_post", "my_chat_member"):
            event = update.get(key) if isinstance(update, dict) else None
            chat = event.get("chat") if isinstance(event, dict) else None
            if not isinstance(chat, dict) or type(chat.get("id")) is not int:
                continue
            number, member = str(chat["id"]), event.get("new_chat_member")
            if number in found or number in gone:
                continue
            if isinstance(member, dict) and member.get("status") in ("left", "kicked"):
                gone.add(number)
                continue
            name = chat.get("title") or " ".join(str(chat[k]) for k in ("first_name", "last_name") if chat.get(k)) or "بدون نام"
            if chat.get("username"):
                name = f"{name} (@{chat['username']})"
            kind = {"private": "شخص", "channel": "کانال"}.get(chat.get("type"), "گروه")
            found[number] = [number, _TURNS.sub("", str(name))[:120], kind]
    return list(found.values())[:20]


# Settings page

class _Form(forms.Form):
    """Each field points at the box with its help and its error, see panel/services_field.html."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.fields:
            self.fields[name].widget.attrs["aria-describedby"] = self[name].auto_id + "_text"


class SmsForm(_Form):
    enabled = forms.BooleanField(label="فرستادن کد بازیابی با پیامک", required=False)
    key = forms.CharField(
        label="کلید کاوه‌نگار", required=False, max_length=200, widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}),
        validators=[RegexValidator(r"^[A-Za-z0-9]+\Z", "کلید فقط حرف انگلیسی و عدد دارد، بدون فاصله. آن را کامل و بدون چیز اضافه کپی کنید.")])
    template = forms.CharField(
        label="نام الگو", required=False, max_length=60, widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off"}),
        validators=[RegexValidator(r"^[A-Za-z0-9_.-]+\Z", "نام الگو باید انگلیسی و بدون فاصله باشد، درست مثل پنل کاوه‌نگار.")])

    def __init__(self, *args, stored_key="", **kwargs):
        super().__init__(*args, prefix="sms", **kwargs)
        self.stored_key = stored_key

    def clean(self):
        data = super().clean()
        if data.get("enabled"):
            if not (data.get("key") or self.stored_key or "key" in self.errors):
                self.add_error("key", "برای روشن کردن پیامک، کلید کاوه‌نگار را وارد کنید.")
            if not (data.get("template") or "template" in self.errors):
                self.add_error("template", "برای روشن کردن پیامک، نام الگو را بنویسید.")
        return data


class TelegramForm(_Form):
    enabled = forms.BooleanField(label="فرستادن خبر رسید تازه به تلگرام", required=False)
    token = forms.CharField(
        label="توکن ربات", required=False, max_length=200, widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}),
        validators=[RegexValidator(r"^[0-9]+:[A-Za-z0-9_-]+\Z", "توکن با چند رقم و دونقطه شروع می‌شود و فاصله ندارد. پیام BotFather را ببینید و کامل کپی کنید.")])

    def __init__(self, *args, stored_token="", **kwargs):
        super().__init__(*args, prefix="telegram", **kwargs)
        self.stored_token = stored_token

    def clean(self):
        data = super().clean()
        if data.get("enabled") and not (data.get("token") or self.stored_token or "token" in self.errors):
            self.add_error("token", "برای روشن کردن خبرها، توکن ربات را وارد کنید.")
        return data


class MaintenanceForm(_Form):
    text = forms.CharField(label="متن برای بازدیدکننده‌ها (اختیاری)", required=False, max_length=300, widget=forms.Textarea(attrs={"rows": 3}))


def _store(**fields):
    """Only these columns, so that two cards saved at the same time do not undo each other."""
    return Services.objects.update_or_create(pk=1, defaults=fields)[0]


def _allowed(limit, *name):
    """At most `limit` times in any ten minutes."""
    return any(cache.add(":".join(["services", *map(str, name), str(n)]), 1, 600) for n in range(limit))


def _sms_state(services):
    """(colour, word) of the badge."""
    if services.kavenegar_key:
        if not decrypt(services.kavenegar_key):
            return "is-bad", "کلید خوانده نمی‌شود"
        return ("is-ok", "روشن") if sms.enabled() else ("", "خاموش")
    return ("is-ok", "روشن با تنظیمات سرور") if settings.SMS_BACKEND else ("", "خاموش")


def _telegram_state(services):
    if services.telegram_token and not decrypt(services.telegram_token):
        return "is-bad", "توکن خوانده نمی‌شود"
    if not services.telegram_enabled or not services.telegram_token:
        return "", "خاموش"
    return ("is-ok", "روشن") if services.telegram_chat else ("is-wait", "گیرنده انتخاب نشده")


def _found_chats(request, token):
    """What the last search found, as long as the bot is the same."""
    found = request.session.get("services_chats") or {}
    return found.get("chats", []) if token and found.get("bot") == token.split(":")[0] else []


def _page(request, sms_form=None, telegram_form=None, status=200):
    services = state.current().services
    key, token, server = decrypt(services.kavenegar_key), decrypt(services.telegram_token), not services.kavenegar_key and settings.SMS_BACKEND
    mobile = request.user.mobile or ""
    return render(request, "panel/services.html", {
        **admin.site.each_context(request), "title": "پیامک و تلگرام", "services": services, "brand": seo.brand(),
        "sms_form": sms_form or SmsForm(initial={"enabled": services.sms_enabled or server, "template": services.kavenegar_template}),
        "telegram_form": telegram_form or TelegramForm(initial={"enabled": services.telegram_enabled}),
        "sms_state": _sms_state(services), "telegram_state": _telegram_state(services),
        "has_key": bool(key), "has_token": bool(token), "server": server,
        "can_test": all(sms.account()), "chats": _found_chats(request, token), "mobile": mobile and _short(mobile),
        "account_url": reverse("admin:academy_user_change", args=[request.user.pk]),
    }, status=status)


def _short(mobile):
    return f"\u2066{mobile[:4]}…{mobile[-4:]}\u2069"  # kept from left to right


def _back(request, problem="", done=""):
    if problem:
        messages.error(request, problem)
    if done:
        messages.success(request, done)
    return HttpResponseRedirect(reverse("admin:services_settings"))


def _too_often(request):
    messages.error(request, "چند بار پشت هم امتحان کردید. ده دقیقهٔ دیگر دوباره بزنید.")
    return _page(request, status=429)


def settings_page(request):
    return _page(request)


def save_sms(request):
    services = state.current().services
    form = SmsForm(request.POST, stored_key=decrypt(services.kavenegar_key))
    if not form.is_valid():
        return _page(request, sms_form=form)
    data = form.cleaned_data
    fields = {"sms_enabled": data["enabled"], "kavenegar_template": data["template"]}
    if data["key"]:
        fields["kavenegar_key"] = encrypt(data["key"])
    services = _store(**fields)
    word = "روشن" if data["enabled"] else "خاموش"
    security.record(request, services, f"پیامک: {word}، الگو: {data['template'] or 'ندارد'}" + ("، کلید تازه ثبت شد" if data["key"] else ""))
    if services.kavenegar_key or data["enabled"]:
        done = f"تنظیمات پیامک ذخیره شد. پیامک {word} است."
        return _back(request, done=done + (" حالا یک پیامک آزمایشی بفرستید." if data["enabled"] else ""))
    return _back(request, done="تنظیمات پیامک ذخیره شد. تا کلید را ثبت نکنید، این‌جا چیزی را عوض نمی‌کند.")


def test_sms(request):
    key, template = sms.account()
    if not (key and template):
        return _back(request, "اول کلید و نام الگو را ذخیره کنید، بعد پیامک آزمایشی بفرستید.")
    mobile = request.user.mobile
    if not mobile:
        return _back(request, "در حساب شما شمارهٔ موبایل ثبت نشده است. اول شماره را در حساب خودتان بنویسید.")
    if not _allowed(TESTS, "test", request.user.pk):
        return _too_often(request)
    status = sms._kavenegar(mobile, f"{secrets.randbelow(1_000_000):06}", key, template)
    security.record(request, _store(), "پیامک آزمایشی فرستاده شد" if status == 200 else f"پیامک آزمایشی فرستاده نشد ({status})")
    if status != 200:
        return _back(request, "پیامک آزمایشی فرستاده نشد. " + SMS_PROBLEMS.get(
            status, f"کاوه‌نگار آن را نپذیرفت (کد {status}). این کد را به پشتیبانی کاوه‌نگار بگویید."))
    done = f"کاوه‌نگار پیامک آزمایشی را برای {_short(mobile)} فرستاد. کد داخل آن آزمایشی است و جایی به کار نمی‌آید."
    return _back(request, done=done + ("" if sms.enabled() else " پیامک هنوز خاموش است؛ آن را روشن و ذخیره کنید."))


def remove_sms(request):
    security.record(request, _store(kavenegar_key="", sms_enabled=False), "کلید کاوه‌نگار حذف شد")
    return _back(request, done="کلید کاوه‌نگار حذف شد. " + (
        "پیامک از این به بعد با تنظیمات سرور کار می‌کند." if settings.SMS_BACKEND else "پیامک خاموش است."))


def save_telegram(request):
    services = state.current().services
    old = decrypt(services.telegram_token)
    form = TelegramForm(request.POST, stored_token=old)
    if not form.is_valid():
        return _page(request, telegram_form=form)
    data = form.cleaned_data
    fields = {"telegram_enabled": data["enabled"]}
    if data["token"]:
        fields["telegram_token"] = encrypt(data["token"])
        if data["token"].split(":")[0] != old.split(":")[0]:  # another bot has to be told again where to write
            fields["telegram_chat"] = ""
    services = _store(**fields)
    word = "روشن" if data["enabled"] else "خاموش"
    security.record(request, services, f"خبرهای تلگرام: {word}" + ("، توکن تازه ثبت شد" if data["token"] else ""))
    done = f"تنظیمات تلگرام ذخیره شد. خبرها {word} است."
    if services.telegram_token and not services.telegram_chat:
        done = "تنظیمات تلگرام ذخیره شد. قدم بعد: گیرندهٔ خبر را انتخاب کنید."
    return _back(request, done=done)


def find_chat(request):
    token = decrypt(state.current().services.telegram_token)
    if not token:
        return _back(request, "اول توکن ربات را ذخیره کنید.")
    if not _allowed(SEARCHES, "search", request.user.pk):
        return _too_often(request)
    # The newest fifty: without the offset Telegram gives the oldest ones.
    problem, updates = _telegram(token, "getUpdates", offset=-50, limit=50, timeout=0,
                                 allowed_updates=json.dumps(["message", "channel_post", "my_chat_member"]))
    if problem:
        return _back(request, "گفتگو پیدا نشد. " + problem)
    chats = _chats(updates)
    request.session["services_chats"] = {"bot": token.split(":")[0], "chats": chats}
    if not chats:
        return _back(request, "هیچ گفتگویی پیدا نشد. در تلگرام ربات خودتان را باز کنید، «Start» را بزنید، یک پیام بدهید و دوباره امتحان کنید.")
    return _back(request, done="گفتگوها پیدا شد. در بخش تلگرام، گیرندهٔ خبر را انتخاب کنید.")


def choose_chat(request):
    chosen = request.POST.get("chat", "")
    found = {number: name for number, name, _ in _found_chats(request, decrypt(state.current().services.telegram_token))}
    if chosen not in found or not re.fullmatch(r"-?[0-9]+", chosen):
        return _back(request, "یکی از گفتگوهای پیدا شده را انتخاب کنید. اگر گفتگو در فهرست نیست، دوباره «پیدا کردن گفتگوی من» را بزنید.")
    services = _store(telegram_chat=chosen)
    security.record(request, services, f"گیرندهٔ خبرهای تلگرام انتخاب شد: {chosen}")
    del request.session["services_chats"]
    return _back(request, done="گیرندهٔ خبر ذخیره شد. " + (
        "حالا یک پیام آزمایشی بفرستید." if services.telegram_enabled else "حالا «خبر رسید تازه» را روشن و ذخیره کنید."))


def test_telegram(request):
    services = state.current().services
    token = decrypt(services.telegram_token)
    if not (token and services.telegram_chat):
        return _back(request, "اول توکن ربات را ذخیره و گیرندهٔ خبر را انتخاب کنید.")
    if not _allowed(TESTS, "test", request.user.pk):
        return _too_often(request)
    problem = _send(token, services.telegram_chat, f"پیام آزمایشی از پنل {seo.brand()}. خبر رسیدهای تازه همین‌جا می‌آید.")
    security.record(request, services, "پیام آزمایشی تلگرام فرستاده نشد" if problem else "پیام آزمایشی تلگرام فرستاده شد")
    if problem:
        return _back(request, "پیام آزمایشی فرستاده نشد. " + problem)
    return _back(request, done="پیام آزمایشی فرستاده شد. تلگرام را نگاه کنید." + (
        "" if services.telegram_enabled else " خبرها هنوز خاموش است؛ آن را روشن و ذخیره کنید."))


def remove_telegram(request):
    security.record(request, _store(telegram_token="", telegram_chat="", telegram_enabled=False), "توکن ربات تلگرام حذف شد")
    request.session.pop("services_chats", None)
    return _back(request, done="توکن ربات حذف شد. دیگر خبری به تلگرام فرستاده نمی‌شود.")


# Maintenance mode

def _maintenance_title(services):
    return "بستن موقت سایت (الان بسته است)" if services.maintenance else "بستن موقت سایت"


def maintenance_page(request, form=None):
    services = state.current().services
    return render(request, "panel/services_maintenance.html", {
        **admin.site.each_context(request), "title": _maintenance_title(services), "services": services,
        "form": form or MaintenanceForm(initial={"text": services.maintenance_text}),
    })


def save_maintenance(request):
    form = MaintenanceForm(request.POST)
    if not form.is_valid():
        return maintenance_page(request, form)
    fields, to = {"maintenance_text": form.cleaned_data["text"]}, request.POST.get("to")
    if to in ("close", "open"):
        fields["maintenance"] = to == "close"
    done = {"close": "سایت بسته شد. فقط شما و همکارها، بعد از ورود، آن را می‌بینید.", "open": "سایت باز شد."}.get(to, "متن ذخیره شد.")
    security.record(request, _store(**fields), done.split(".")[0])
    messages.success(request, done)
    return HttpResponseRedirect(reverse("admin:services_maintenance"))


def _stays_open(address):
    """Login, panel and files. /theme.css belongs to the look of the login page.
    A 503 for robots.txt would make Google stop reading the whole site, also after it is open again."""
    panel, login, logout = f"/{settings.ADMIN_PATH}/", reverse("login"), reverse("logout")
    # Without the last slash Django still has to answer with its redirect.
    return address + "/" in (panel, login) or address in (login, logout, "/theme.css", "/site-icon.png", "/favicon.ico", "/robots.txt") or address.startswith(
        (panel, "/captcha/", settings.STATIC_URL, settings.MEDIA_URL))


def maintenance_response(request):
    """The answer for a visitor while the site is closed, or None to go on as usual. Runs before every view."""
    if request.path_info.startswith(f"/{settings.ADMIN_PATH}/"):
        request.site_closed = state.current().services.maintenance  # for panel/services_closed.html
    # In this order: asking for the user makes every public page depend on the cookie.
    if _stays_open(request.path_info) or not state.current().services.maintenance or security.is_trusted_staff(request):
        return None
    response = render(request, "maintenance.html", {"text": state.current().services.maintenance_text, "brand": seo.brand()}, status=503)
    add_never_cache_headers(response)
    response["Retry-After"] = str(RETRY_AFTER)
    return response


# Hooks of the panel

def ready():
    pass


def _for_owner(view, post=True):
    """Superusers only; what changes something takes nothing but POST."""
    @wraps(view)
    def guarded(request):
        if not request.user.is_superuser:
            raise PermissionDenied
        return (require_POST(view) if post else view)(request)
    return guarded


def panel_urls(admin_site):
    pages = [("services/", "settings", settings_page), ("services/maintenance/", "maintenance", maintenance_page)]
    actions = [
        ("services/sms/", "sms", save_sms), ("services/sms/test/", "sms_test", test_sms), ("services/sms/remove/", "sms_remove", remove_sms),
        ("services/telegram/", "telegram", save_telegram), ("services/telegram/find/", "telegram_find", find_chat),
        ("services/telegram/chat/", "telegram_chat", choose_chat), ("services/telegram/test/", "telegram_test", test_telegram),
        ("services/telegram/remove/", "telegram_remove", remove_telegram),
        ("services/maintenance/save/", "maintenance_save", save_maintenance),
    ]
    return [path(address, admin_site.admin_view(_for_owner(view, post)), name="services_" + name)
            for items, post in ((pages, False), (actions, True)) for address, name, view in items]


def public_urls():
    return []


def tiles(request):
    services, boxes = state.current().services, []
    owner = request.user.is_superuser
    if services.maintenance:
        boxes.append({"title": "بسته", "text": "سایت برای بازدیدکننده‌ها بسته است", "hot": True,
                      "url": reverse("admin:services_maintenance") if owner else reverse("home")})
    if owner:
        for secret, name in ((services.kavenegar_key, "پیامک"), (services.telegram_token, "تلگرام")):
            if secret and not decrypt(secret):
                boxes.append({"title": name, "text": "خاموش شده؛ کلید را دوباره وارد کنید", "hot": True, "url": reverse("admin:services_settings")})
    return boxes


def menu(request):
    services, page, owner = state.current().services, reverse("admin:services_maintenance"), request.user.is_superuser
    items = [{"group": "تنظیمات", "title": _maintenance_title(services), "url": page}] if owner else []
    if services.maintenance:
        # The name of a group is seen on every page, its items only in the open one. With "#" the item is never "the page you are on".
        items.append({"group": "سایت الان بسته است", "title": "باز کردن سایت" if owner else "دیدن سایت", "url": (page if owner else reverse("home")) + "#closed"})
    return items


@admin.register(Services)
class ServicesAdmin(SuperuserOnly, ReadOnly, SingletonAdmin):
    """Only for the menu and the history. Everything is changed on the page above, which checks more."""

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse("admin:services_settings"))
