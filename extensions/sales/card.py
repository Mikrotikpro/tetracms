"""The card that buyers send the money to. A page for superusers: whoever changes it decides where the money goes."""
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, reverse

from cms_core.api import SiteSettings, settings
from cms_core.api.panel import fa, page_of_panel, password_problem, record

from .signals import card_changed

CARD = ["card_number", "card_owner", "card_bank", "card_note"]


class CardForm(forms.ModelForm):
    password = forms.CharField(label="رمز ورود شما", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "dir": "ltr"}),
                               help_text="برای عوض کردن کارت، رمز خودتان را دوباره بنویسید.")

    class Meta:
        model = SiteSettings
        fields = CARD
        help_texts = {"card_number": "۱۶ رقم. تا وقتی خالی است، خرید بسته می‌ماند.", "card_note": "مثل «فقط کارت‌به‌کارت، نه پایا». زیر مبلغ واریز دیده می‌شود."}
        widgets = {"card_number": forms.TextInput(attrs={"dir": "ltr", "inputmode": "numeric", "autocomplete": "off"})}


def card_page(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    status, before = 200, SiteSettings.load()
    form = CardForm(request.POST or None, instance=SiteSettings.load())
    if request.method == "POST" and form.is_valid():
        item = form.instance
        changed = [name for name in CARD if getattr(item, name) != getattr(before, name)]
        problem = password_problem(request, form.cleaned_data["password"]) if changed else ""
        if not problem:
            if changed:
                store_card(request, item, changed)
            messages.success(request, "کارت ذخیره شد." if changed else "چیزی عوض نشده بود.")
            return HttpResponseRedirect(reverse("admin:site_card"))
        form.add_error("password", problem)
        # The other answer of password_problem is that this person has to wait.
        status = 200 if problem == "رمز درست نیست." else 429
    return render(request, "panel/look_card.html", {
        **page_of_panel(request, "کارت بانکی"), "form": form, "is_set": bool(before.card_number)}, status=status)


def store_card(request, item, changed):
    with transaction.atomic():
        item.save(update_fields=CARD)
        names = "، ".join(str(SiteSettings._meta.get_field(name).verbose_name) for name in changed)
        last = f"چهار رقم آخر: {fa(item.card_number[-4:])}" if item.card_number else "شماره خالی است"
        record(request, item, f"کارت بانکی عوض شد ({names}). {last}")
        transaction.on_commit(lambda: card_changed.send_robust(SiteSettings, settings=item, staff=request.user))


def panel_urls(admin_site):
    # It has stood under the settings since stage 1.
    return [path("academy/sitesettings/card/", admin_site.admin_view(card_page), name="site_card")]


def panel_items(request):
    return [{"group": "تنظیمات", "title": "کارت بانکی", "url": reverse("admin:site_card")}] if request.user.is_superuser else []


def notices(request):
    """On top of the dashboard."""
    if settings().card_number or not request.user.is_superuser:
        return []
    return [{"text": "شمارهٔ کارت هنوز ثبت نشده و خرید بسته است.", "url": reverse("admin:site_card"), "button": "ثبت شمارهٔ کارت"}]
