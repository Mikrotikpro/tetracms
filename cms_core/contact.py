"""The ready-made contact form: /contact-form/ and the list of what came in. Off until the owner turns it on."""
import ipaddress
import re

from django import forms
from django.contrib import admin, messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache

from cms_core.base import throttle
from cms_core.base.captcha import CaptchaField
from cms_core.base.views import article

from . import services, themes
from .admin_base import SingletonAdmin
from .models import ContactForm, Message

PER_ADDRESS = 3  # messages an hour from one address
IN_ALL = 300  # and from everybody together: a lid on the database, high enough that few senders cannot close the form
TOO_MANY = "تعداد پیام‌ها زیاد شد. یک ساعت دیگر دوباره امتحان کن."
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def clean_text(value):
    """Plain text without the characters that could turn a line around or hide what is in it."""
    return _CONTROL.sub("", value.replace("\r\n", "\n")).strip()


def sender(request):
    """Who the limit counts. One subscriber of IPv6 has a whole /64 of addresses, so that is one sender."""
    ip = throttle.client_ip(request)
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if address.version == 6 else ip


class Form(forms.Form):
    name = forms.CharField(label="نام", max_length=80)
    contact = forms.CharField(label="موبایل یا ایمیل", max_length=120, help_text="برای جواب دادن.")
    subject = forms.CharField(label="موضوع", max_length=120)
    body = forms.CharField(label="متن پیام", max_length=3000, widget=forms.Textarea(attrs={"rows": 7}))
    captcha = CaptchaField()
    # Nobody sees this field; a robot that fills every field gives itself away.
    website = forms.CharField(required=False, label="", widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def clean(self):
        data = super().clean()
        for name in ("name", "contact", "subject", "body"):
            if name in data:
                data[name] = clean_text(data[name])
                if not data[name]:
                    self.add_error(name, "این خانه خالی است.")
        for name in ("name", "contact", "subject"):
            if name in data:
                data[name] = " ".join(data[name].split())
        return data


@never_cache
def page(request):
    settings_row = ContactForm.load()
    if not settings_row.enabled:
        return article(request, "contact-form")  # as if there were no form: an article or page may live here
    form = Form(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"]:
            return _thanks(request)  # says the same to a robot, and keeps nothing
        if not throttle.take(PER_ADDRESS, "contact", sender(request), window=3600) or not throttle.take(IN_ALL, "contact-all", window=3600):
            form.add_error(None, TOO_MANY)
        else:
            row = Message.objects.create(**{name: form.cleaned_data[name] for name in ("name", "contact", "subject", "body")})
            transaction.on_commit(lambda: _tell(request, row))
            return _thanks(request)
    return themes.render(request, None, "academy/contact.html", {"form": form, "intro": settings_row.intro})


def _thanks(request):
    messages.success(request, "پیامت رسید. به‌زودی جواب می‌دهیم.")
    return redirect("contact_form")


def _tell(request, row):
    link = request.build_absolute_uri(reverse("admin:cms_message_change", args=[row.pk]))
    services.notify_owner(f"پیام تازه در فرم تماس\n{link}")  # no name, no number, no text


def address(state):
    return reverse("contact_form") if ContactForm.load().enabled else ""


def look():
    return True if ContactForm.load().enabled else False


@admin.register(ContactForm)
class ContactFormAdmin(SingletonAdmin):
    fields = ("enabled", "intro")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    """What visitors wrote can be read, marked and deleted; nobody changes their words."""

    list_display = ("created_at", "name", "subject", "status")
    list_filter = ("status",)
    search_fields = ("name", "contact", "subject", "body")
    fields = ("created_at", "name", "contact", "subject", "body", "status", "note")
    readonly_fields = ("created_at", "name", "contact", "subject", "body")
    list_per_page = 50

    def has_add_permission(self, request):
        return False


def waiting(request):
    return Message.objects.filter(status=Message.Status.NEW).count() if request.user.has_perm("cms.view_message") else 0


def tiles(request):
    count = waiting(request)
    return [{"title": count, "text": "پیام تازه", "url": reverse("admin:cms_message_changelist") + "?status__exact=new", "hot": True}] if count else []
