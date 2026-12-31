"""How the site is found and measured: codes of the search engines, statistics after consent, and the page of the panel for them.

Only names and codes are stored, and each is checked again before use: this page must never become a way to put a script into the site.
What search engines and assistants read, and IndexNow, is in assistants.py.
"""
import json
import re
from functools import wraps

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, re_path, reverse
from django.views.decorators.http import require_POST

from . import assistants, registry, security, services, state
from .admin_base import ReadOnly, SingletonAdmin, SuperuserOnly
from .models import Reach

# field -> (what it must look like, an example, name of the meta tag)
CODES = {
    "google_code": (r"[A-Za-z0-9_-]{10,100}", "abcDEF123…", "google-site-verification"),
    "bing_code": (r"[0-9A-Fa-f]{32}", "0123456789ABCDEF…", "msvalidate.01"),
    "yandex_code": (r"[0-9a-f]{16}", "0123456789abcdef", "yandex-verification"),
}
TOOLS = {"ga4_id": (r"G-[A-Z0-9]{4,16}", "G-ABC1234567"), "gtm_id": (r"GTM-[A-Z0-9]{4,12}", "GTM-ABC1234"), "clarity_id": (r"[a-z0-9]{6,16}", "abcd1234ef")}
FORMS = {name: rule[:2] for name, rule in {**CODES, **TOOLS}.items()}

# The only hosts that a page may use when a tool is on. No advertising host is among them.
GOOGLE = {"script": ["https://www.googletagmanager.com"],
          "image": ["https://www.googletagmanager.com", "https://*.google-analytics.com"],
          "connect": ["https://www.googletagmanager.com", "https://*.google-analytics.com", "https://analytics.google.com", "https://*.analytics.google.com"]}
CLARITY = {"script": ["https://www.clarity.ms", "https://scripts.clarity.ms"], "image": ["https://*.clarity.ms"], "connect": ["https://*.clarity.ms"]}


def code(name):
    """The stored value, or "" when it does not look as it must: a row can be written around the form."""
    value = getattr(state.current().reach, name)
    return value if re.fullmatch(FORMS[name][0], value) else ""


def site_codes(request):
    """[(name, code)] for the head of the home page, the only page that the search engines look at."""
    if request.path != reverse("home"):
        return []
    return [(meta, code(name)) for name, (_, _, meta) in CODES.items() if code(name)]


# ---------- statistics
#
# A script of these tools runs as if it were our own: it could open the panel or an order with the cookies of the person who looks. So it is
# loaded only for strangers who said yes, on a list of allowed pages; and only such an answer carries the wider policy. measure() decides both.

COOKIE = "measure"  # "yes" or "no", set by static/js/consent.js; it holds nothing about the person


def tools():
    """{"ga4", "gtm", "clarity"} that are set up. Analytics comes through Tag Manager when there is one, never twice."""
    gtm = code("gtm_id")
    return {"gtm": gtm, "ga4": "" if gtm else code("ga4_id"), "clarity": code("clarity_id")}


def is_open(request):
    """A stranger on one of the allowed pages. A new address of the site is not among them until its part says so."""
    match = request.resolver_match
    pages = registry.apply("measure.pages", {"home", "blog", "blog_category", "article"})
    return bool(match) and not match.namespace and match.url_name in pages and not getattr(request, "is_error", False) and not request.user.is_authenticated


def events():
    """[[name, regular expression]] for the script. It is tried on the path of an own address or on the whole address of another site."""
    support = getattr(state.current().site, "support_url", "")
    found = [["contact_click", "^(tel|mailto):" + (f"|^{re.escape(support)}" if support else "")]]
    return registry.apply("measure.events", found)


def measure(request):
    """What the template needs, or None: the question and, after a yes, the tools. Asked several times while a page is written."""
    if not hasattr(request, "_measure"):
        request._measure = _measure(request)
    return request._measure


def _measure(request):
    on = tools()
    if not any(on.values()) or not is_open(request):
        return None
    answer = request.COOKIES.get(COOKIE, "")
    if answer != "yes":
        return {"answer": "no" if answer == "no" else "", "privacy": registry.apply("privacy.address", "")}
    parts = [GOOGLE] * bool(on["gtm"] or on["ga4"]) + [CLARITY] * bool(on["clarity"])
    request.outside_hosts = {kind: [host for part in parts for host in part[kind]] for kind in ("script", "image", "connect")}
    return {**on, "answer": "yes", "events": json.dumps(events(), ensure_ascii=False), "privacy": registry.apply("privacy.address", "")}


def keep_address(request, response):
    """While a tool is on, a private page does not tell the next page its address, which may name an order: the tools read `document.referrer`.
    Not "no-referrer": with it browsers send forms without their origin, and Django refuses them. A stricter header of the page itself stays."""
    if any(tools().values()) and not is_open(request):
        response.headers.setdefault("Referrer-Policy", "strict-origin")
    return response


def told(address):
    """For the privacy page: which tools it has to name, or None. True for everybody who reads it, also for the people who are not measured."""
    on = tools()
    if not any(on.values()) or address != registry.apply("privacy.address", ""):
        return None
    return {"google": bool(on["gtm"] or on["ga4"]), "clarity": bool(on["clarity"])}


# ---------- the page of the panel

class ReachForm(forms.ModelForm):
    password = forms.CharField(label="رمز ورود شما", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "dir": "ltr"}))

    class Meta:
        model = Reach
        fields = [*CODES, *TOOLS, "training", "indexnow"]
        widgets = {"training": forms.RadioSelect}
        labels = {"indexnow": "خبر دادن خودکار"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs["aria-describedby"] = self[name].auto_id + "_text"
            if name in FORMS:
                field.widget.attrs |= {"dir": "ltr", "autocomplete": "off", "spellcheck": "false"}

    def clean(self):
        data = super().clean()
        for name, (pattern, example) in FORMS.items():
            value = data.get(name, "")
            if value and not re.fullmatch(pattern, value):
                self.add_error(name, f"فقط خود شناسه را بنویسید، چیزی شبیه \u2066{example}\u2069. تکه‌کد و تگ این‌جا پذیرفته نمی‌شود.")
        return data


def show(request, form, status=200):
    on = tools()
    return render(request, "panel/reach.html", {
        **admin.site.each_context(request), "title": "گوگل، آمار و هوش مصنوعی", "form": form, "on": any(on.values()), "both": bool(code("gtm_id") and code("ga4_id")),
        "warnings": registry.apply("measure.warnings", [] if registry.apply("privacy.address", "") else [
            "صفحهٔ حریم خصوصی منتشر نشده است. اول آن را منتشر کنید تا بازدیدکننده بداند چه چیزی ثبت می‌شود."]) if any(on.values()) else [],
        "site_url": settings.SITE_URL, "key_address": assistants.key_address(), "can_send": assistants.may_send(),
    }, status=status)


def page(request):
    if request.method != "POST":
        return show(request, ReachForm(instance=Reach.load()))
    before = Reach.load()
    form = ReachForm(request.POST, instance=Reach.load())
    if not form.is_valid():
        return show(request, form, 422)
    named = [name for name in FORMS if getattr(before, name) != form.cleaned_data[name]]
    problem = security.password_problem(request, form.cleaned_data["password"]) if named else ""
    if problem:
        form.add_error("password", problem)
        return show(request, form, problem.status)
    item = form.save(commit=False)
    if item.indexnow and not item.indexnow_key:
        item.indexnow_key = assistants.new_key()
    item.save()
    changed = [name for name in form.changed_data if name != "password"]
    names = "، ".join(f"{Reach._meta.get_field(name).verbose_name} از «{getattr(before, name) or 'خالی'}» به «{getattr(item, name) or 'خالی'}»" if name in FORMS
                      else str(Reach._meta.get_field(name).verbose_name) for name in changed)
    if names:
        security.record(request, item, f"عوض شد: {names}")
    if named:
        services.notify_owner("شناسه‌های گوگل و آمار در پنل عوض شد. اگر کار شما نبوده، گزارش کارها را ببینید و رمزتان را عوض کنید.")
    messages.success(request, "ذخیره شد." if names else "چیزی عوض نشده بود.")
    return HttpResponseRedirect(reverse("admin:reach_page"))


def send_all(request):
    problem, count = assistants.send_everything()
    if problem:
        messages.error(request, problem)
    else:
        security.record(request, Reach.load(), "آدرس همهٔ صفحه‌ها به موتورهای جست‌وجو فرستاده شد.")
        messages.success(request, f"آدرس {count} صفحه فرستاده شد. دیدن و نمایش صفحه‌ها با خود موتور جست‌وجوست.")
    return HttpResponseRedirect(reverse("admin:reach_page"))


def _for_owner(view):
    @wraps(view)
    def guarded(request):
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request)
    return guarded


# ---------- hooks of the area, see areas.py

def ready():
    assistants.watch()


def panel_urls(admin_site):
    return [path("reach/", admin_site.admin_view(_for_owner(page)), name="reach_page"),
            path("reach/send/", admin_site.admin_view(_for_owner(require_POST(send_all))), name="reach_send")]


def public_urls():
    return [path("llms.txt", assistants.llms, name="llms"), re_path(r"^(?P<key>[0-9a-f]{32})\.txt$", assistants.key_file, name="indexnow_key")]


def tiles(request):
    return []


def menu(request):
    return []  # own.py puts the page beside the other settings


@admin.register(Reach)
class ReachAdmin(SuperuserOnly, ReadOnly, SingletonAdmin):
    """Only for the menu and the history. Everything is changed on the page above, which checks more."""

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse("admin:reach_page"))
