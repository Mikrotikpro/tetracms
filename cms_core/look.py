"""Menus, texts and the look of the site: the pages of the panel. What visitors get is in menus.py, texts.py and theme.py."""
import re
import secrets
from io import BytesIO

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Max, Q
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.text import Truncator
from django.views.decorators.http import require_POST
from PIL import Image

from cms_core.base import images, seo
from cms_core.base.models import Article, Category, Page, SiteSettings
from cms_core.base.templatetags.fa import fa

from . import landing, look_editor, menus, registry, security, state, texts, theme, theme_editor, theme_pages, themes
from .admin_base import ReadOnly
from .content_history import FIELDS
from .models import MenuItem, Text, Theme

Place = MenuItem.Place


def ready():
    pass


def panel_urls(admin_site):
    def page(address, view, name):
        return path("look/" + address, admin_site.admin_view(view), name="look_" + name)
    return [
        page("menus/", menus_page, "menus"),
        page("menus/act/", require_POST(menus_act), "menus_act"),
        page("texts/", texts_page, "texts"),
        page("theme/", theme_page, "theme"),
        page("theme/<slug:part>/", theme_page, "theme_part"),
        page("themes/", theme_pages.themes_page, "themes"),
        page("themes/use/", require_POST(theme_pages.use_theme), "themes_use"),
        page("themes/install/", require_POST(theme_pages.install_theme), "themes_install"),
        page("themes/delete/", require_POST(theme_pages.delete_theme), "themes_delete"),
        page("code/", theme_editor.list_page, "code"),
        page("code/<slug:base>/", theme_editor.edit_page, "code_edit"),
        page("visual/", look_editor.page, "visual"),
    ]


def public_urls():
    return [
        path("theme.css", theme.theme_css, name="theme_css"),
        path("site-icon.png", theme.site_icon, name="site_icon"),
        path("favicon.ico", theme.favicon_ico),
        path("themes/<slug:slug>/<str:version>/static/<path:path>", themes.theme_file, name="theme_file"),
        path("preview/theme-file/<slug:base>/<path:path>", theme_editor.draft_file, name="theme_draft_file"),
        path("preview/look/<str:version>/look.css", look_editor.preview_css, name="look_preview_css"),
        path("preview/theme/<str:key>/", themes.preview_page, name="theme_preview"),
        path("preview/theme/<str:key>/<path:path>", themes.preview_page, name="theme_preview_page"),
    ]


def tiles(request):
    broken = theme_pages.broken_tile(request)
    if not request.user.has_perm("cms.add_menuitem") or not request.user.has_perm("cms.view_menuitem"):
        return broken
    count = pages_without_link().count()
    return broken + ([{"title": count, "text": "صفحهٔ منتشرشده بیرون از منو", "url": tab_address(Place.FOOTER)}] if count else [])


def menu(request):
    if not request.user.has_perm("cms.view_theme"):
        return []
    found = [{"group": "ظاهر سایت", "title": "قالب‌ها", "url": reverse("admin:look_themes")},
             {"group": "ظاهر سایت", "title": "ویرایشگر بصری", "url": reverse("admin:look_visual")}]
    if request.user.is_superuser:
        found.append({"group": "ظاهر سایت", "title": "ویرایشگر کد", "url": reverse("admin:look_code")})
    return found


def show(request, template, title, **context):
    return render(request, f"panel/look_{template}.html", {**admin.site.each_context(request), "title": title, **context})


def need(request, *permissions):
    if not request.user.has_perms(permissions):
        raise PermissionDenied


# ---------- menus

def pages_without_link():
    """Published pages that no menu names. A hidden item counts as an answer: the owner did not want it."""
    named = MenuItem.objects.filter(page__isnull=False).values("page")
    pages = Page.objects.filter(is_published=True).exclude(pk__in=named)
    top = landing.list_page()
    if top and MenuItem.objects.filter(page=top.page_id).exists():  # that page leads to all of these
        pages = pages.exclude(layout__kind__in=[landing.Kind.SERVICE, landing.Kind.PRODUCT, landing.Kind.PROJECT])
    return pages.only("title", "slug")


def tab_places(place):
    return [Place.FOOTER] if place == Place.FOOTER else [Place.HEADER, Place.DESKTOP, Place.MOBILE]


def tab_address(place, focus=""):
    footer = "footer" if place == Place.FOOTER else "header"
    return f"{reverse('admin:look_menus')}?place={footer}" + (f"&focus={focus}" if focus else "")


class MenuForm(forms.ModelForm):
    """One choice, "where does it lead", instead of the columns kind and page. Used by the menus page and by the admin form."""

    target = forms.ChoiceField(label="به کجا برود؟", error_messages={"required": "انتخاب کنید که لینک به کجا برود."})
    title = forms.CharField(label="نام در منو (اختیاری)", max_length=60, required=False,
                            help_text="خالی یعنی نام خودش. بهتر است تا ۲۰ حرف باشد. برای آدرس دلخواه لازم است.")
    url = forms.CharField(label="آدرس (فقط برای «آدرس دلخواه»)", max_length=300, required=False,
                          widget=forms.TextInput(attrs={"dir": "ltr"}),
                          help_text="صفحه‌ای از همین سایت مثل /courses/ یا سایتی دیگر مثل https://example.com")
    place = forms.ChoiceField(label="کجا دیده شود؟", choices=[
        (Place.HEADER, "بالای سایت، موبایل و کامپیوتر"), (Place.MOBILE, "بالای سایت، فقط موبایل"),
        (Place.DESKTOP, "بالای سایت، فقط کامپیوتر"), (Place.FOOTER, "پایین سایت")], widget=forms.RadioSelect)
    field_order = ["target", "title", "url", "place"]

    class Meta:
        model = MenuItem
        fields = ["title", "url", "place"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Kind = MenuItem.Kind
        pages = [(f"page-{page.pk}", page.title + ("" if page.is_published else " (پیش‌نویس)")) for page in Page.objects.only("title", "is_published")]
        self.fields["target"].choices = [
            ("", "انتخاب کنید"),
            ("بخش‌های سایت", [(kind.name, kind.title) for kind in registry.kinds().values()]),
            ("صفحه‌ها", pages),
            ("شبکه‌ها", [(kind.value, kind.label) for kind in (Kind.SUPPORT, Kind.TELEGRAM, Kind.YOUTUBE, Kind.INSTAGRAM, Kind.APARAT)]),
            ("url", "آدرس دلخواه"),
        ]
        item = self.instance
        if item.pk:
            self.initial["target"] = f"page-{item.page_id}" if item.kind == Kind.PAGE else item.kind
        for name in ("url", "title"):
            self.fields[name].widget.attrs["class"] = "vTextField"

    def clean(self):
        data = super().clean()
        target, item = data.get("target"), self.instance
        if not target:
            return data
        kind, _, page = target.partition("-")
        page, address = Page.objects.filter(pk=page).first() if page else None, ""
        if kind == "url":
            if not data.get("url"):
                self.add_error("url", "آدرس را بنویسید.")
                return data
            try:
                kind, page, address = menus.tidy(data["url"])
            except ValidationError as error:
                self.add_error("url", error)
                return data
            if kind == "url" and not data.get("title"):
                self.add_error("title", "نام لینک را بنویسید.")
                return data
        item.kind, item.page, data["url"] = kind, page, address
        return data

    def _post_clean(self):
        # The model would complain about kind and page, which this form fills only when all is well.
        if not self.errors:
            super()._post_clean()

    def save(self, commit=True):
        item = self.instance
        if not item.pk or item.place not in tab_places(self.initial.get("place")):
            last = MenuItem.objects.filter(place__in=tab_places(item.place)).aggregate(last=Max("order"))["last"] or 0
            item.order = last + 10
        return super().save(commit)


def why_hidden(item, now, world):
    """The sentence under a hidden item and, when something can be done, (words, address) of the way there."""
    if not item.is_visible:
        return "خودتان پنهانش کرده‌اید.", None
    href, reason = menus.look_at(item, now, world)
    if href:
        return "", None
    if item.kind == "page" and item.page:
        return reason, ("رفتن به صفحه", reverse("admin:academy_page_change", args=[item.page_id]))
    own = registry.kinds().get(item.kind)
    if own and own.hidden and (why := own.hidden(now)):
        return why
    if item.kind in menus.SOCIAL:
        return reason, ("نوشتن آدرس", reverse("admin:academy_sitesettings_changelist"))
    return reason, None


def menus_page(request):
    need(request, "cms.view_menuitem")
    place = Place.FOOTER if request.GET.get("place") == "footer" else Place.HEADER
    form = MenuForm(request.POST or None, initial={"place": place})
    if request.method == "POST":
        need(request, "cms.add_menuitem")
        if form.is_valid():
            item = form.save()
            security.record(request, item, "به منو اضافه شد.")
            messages.success(request, f"«{item.label}» به منو اضافه شد.")
            return redirect(tab_address(item.place))
        place = Place.FOOTER if form.data.get("place") == "footer" else Place.HEADER
    now = state.current()
    world, places = menus.World(now), dict(form.fields["place"].choices)
    rows = list(MenuItem.objects.filter(place__in=tab_places(place)).select_related("page").order_by("order", "id"))
    for item in rows:
        item.reason, item.help = why_hidden(item, now, world)
        item.where = item.page.get_absolute_url() if item.page else item.url
        item.seen_on = places[item.place] if item.place in (Place.MOBILE, Place.DESKTOP) else ""
    focus = request.GET.get("focus", "")
    return show(request, "menus", "منوها", rows=rows, form=form, footer=place == Place.FOOTER, focus=focus,
                missing=[registry.kinds()[kind].title for kind in menus.choose()[1]], new_pages=pages_without_link(),
                may_change=request.user.has_perm("cms.change_menuitem"), may_add=request.user.has_perm("cms.add_menuitem"))


@transaction.atomic
def menus_act(request):
    """The buttons of the menus page. Each has the name of its action and the id as value."""
    if page := request.POST.get("add") or request.POST.get("skip"):
        need(request, "cms.add_menuitem")
        page = get_object_or_404(Page, pk=page if page.isdigit() else 0)
        last = MenuItem.objects.filter(place=Place.FOOTER).aggregate(last=Max("order"))["last"] or 0
        item = MenuItem.objects.create(place=Place.FOOTER, kind="page", page=page, order=last + 10, is_visible="add" in request.POST)
        done = f"«{page.title}» به پایین سایت اضافه شد." if item.is_visible else f"«{page.title}» در منو پنهان ماند. هر وقت خواستید از همین‌جا نشانش دهید."
        security.record(request, item, done)
        messages.success(request, done)
        return redirect(tab_address(Place.FOOTER))
    need(request, "cms.change_menuitem")
    action = next((name for name in ("up", "down", "hide", "show") if name in request.POST), None)
    pk = request.POST.get(action, "") if action else ""
    item = get_object_or_404(MenuItem.objects.select_related("page"), pk=pk if pk.isdigit() else 0)
    if action in ("hide", "show"):
        item.is_visible = action == "show"
        item.save(update_fields=["is_visible"])
        security.record(request, item, "در منو نشان داده شد." if item.is_visible else "از منو پنهان شد.")
        return redirect(tab_address(item.place, f"{'hide' if item.is_visible else 'show'}-{item.pk}"))
    rows = list(MenuItem.objects.select_for_update().filter(place__in=tab_places(item.place)).order_by("order", "id"))
    here = rows.index(item)
    there = here + (1 if action == "down" else -1)
    if 0 <= there < len(rows):
        rows[here], rows[there] = rows[there], rows[here]
        for number, row in enumerate(rows, 1):
            row.order = number * 10
        MenuItem.objects.bulk_update(rows, ["order"])
        security.record(request, item, "جای آن در منو عوض شد.")
    return redirect(tab_address(item.place, f"{action}-{item.pk}"))


def offer_menu(request, page):
    """After a page is published in the panel."""
    if page.is_published and request.user.has_perms(["cms.view_menuitem", "cms.add_menuitem"]) and pages_without_link().filter(pk=page.pk).exists():
        messages.info(request, format_html("«{}» در هیچ منویی نیست. <a href=\"{}\">افزودن به پایین سایت</a>", page.title, tab_address(Place.FOOTER)))


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    """Edit and delete one item. The list is the menus page."""

    form = MenuForm
    fields = ("target", "title", "url", "place")

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse("admin:look_menus"))


# ---------- texts

def longest(key):
    return texts.LONGEST.get(key) or min(500, max(60, 3 * len(texts.REGISTRY[key][2])))


class TextsForm(forms.Form):
    def __init__(self, keys, stored, data=None):
        super().__init__(data)
        now = texts.merged(stored)
        for key in keys:
            _, label, default = texts.REGISTRY[key]
            wide = len(default) > 70
            self.fields[key] = forms.CharField(
                label=label, required=False, initial=now[key],
                widget=forms.Textarea(attrs={"rows": 3}) if wide else forms.TextInput(
                    attrs={"dir": "ltr"} if not re.search(r"[\u0600-\u06ff]", default) else {}))
            self.fields[key].widget.attrs["placeholder"] = default

    def clean(self):
        data = self.cleaned_data
        for key in self.fields:
            value = data[key] = " ".join(data.get(key, "").split())
            if len(value) > longest(key):
                self.add_error(key, fa(f"این متن {len(value)} حرف است و جا نمی‌شود. تا {longest(key)} حرف کوتاهش کنید."))
            slots = texts.SLOT.findall(texts.REGISTRY[key][2])
            if value and texts.SLOT.findall(value) != slots:
                self.add_error(key, f"{slots[0]} را همان‌طور نگه دارید؛ سایت به جایش مقدار درست را می‌گذارد." if slots
                               else "علامت { و } در این متن کاربردی ندارد. پاکش کنید.")
        return data


def old_names(brands, teachers):
    """What the owner wrote that still holds one of these names: [(what, words, address in the panel)]. Bodies are not searched."""
    found = []
    names = [name for name in (*brands, *teachers) if name]
    # In a menu a person is called by the first name: the menu item about the person.
    short = [*names, *(name.split()[0] for name in teachers if name)]
    for item in MenuItem.objects.exclude(title="") if names else ():
        if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", item.title) for name in short):
            found.append(("گزینهٔ منو", item.title, reverse("admin:cms_menuitem_change", args=[item.pk])))
    site = SiteSettings.load()
    form = reverse("admin:academy_sitesettings_change", args=[site.pk])
    for field in SiteSettings._meta.fields:
        words = str(getattr(site, field.name) or "")
        if not field.name.startswith("card_") and any(old in words for old in names):
            found.append((field.verbose_name, Truncator(words).chars(120), f"{form}#id_{field.name}"))
    for model in (*(model for model in FIELDS if model not in (Article, Page)), Article, Page, Category):
        fields = [f for f in ("seo_title", "seo_description", "title", "name") if f in {field.name for field in model._meta.get_fields()}]
        match = Q()
        for field in fields:
            for old in names:
                match |= Q(**{field + "__contains": old})
        for item in model.objects.filter(match)[:100] if names else ():
            found.append((model._meta.verbose_name, str(item), reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_change", args=[item.pk])))
    return found


def texts_page(request):
    need(request, "cms.view_text")
    may_change, query = request.user.has_perm("cms.change_text"), " ".join(request.GET.get("q", "").split())
    group = request.GET.get("group") if request.GET.get("group") in texts.GROUPS else "names"
    stored = dict(Text.objects.values_list("key", "value"))
    now = texts.merged(stored)
    if query:
        def plain(value):
            return value.lower().replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
        keys = [key for key, words in texts.REGISTRY.items() if plain(query) in plain(" ".join((now[key], *words)))]
    else:
        keys = texts.GROUPS[group][1]
    form = TextsForm(keys, stored)
    if request.method == "POST":
        need(request, "cms.change_text")
        data = request.POST.copy()
        reset = data.get("reset")
        if reset in keys:
            data[reset] = texts.REGISTRY[reset][2]
        form = TextsForm(keys, stored, data)
        if form.is_valid():
            changed = [key for key in keys if key in data and save_text(key, form.cleaned_data[key], now[key], stored)]
            after = texts.merged(dict(Text.objects.values_list("key", "value")))
            here = f"{request.path}?" + (request.GET.urlencode() or "group=names")
            if changed:
                names = "، ".join(texts.REGISTRY[key][1] for key in changed)
                security.record(request, Text(key=changed[0]), f"متن‌های سایت عوض شد: {names}")
                messages.success(request, f"ذخیره شد: {names}.")
            else:
                messages.info(request, "چیزی عوض نشده بود.")
            old = {key: [now[key]] if after[key] != now[key] else [] for key in ("brand", "teacher")}
            if old_names(old["brand"], old["teacher"]):
                messages.warning(request, "نام قبلی هنوز در بعضی نوشته‌هایی که خودتان نوشته‌اید هست. فهرستشان پایین همین صفحه است.")
                here = f"{request.path}?{urlencode({'group': 'names', **{'old_' + key: names for key, names in old.items()}}, doseq=True)}"
            return redirect(here)
    rows = []
    for key in keys:
        name, _, default = texts.REGISTRY[key]
        rows.append({"field": form[key], "default": default, "changed": key in stored, "group": name, "slot": texts.SLOT.search(default),
                     "optional": key in texts.MAY_BE_EMPTY, "key": key})
    # The names that the site began with, and those that the last change replaced.
    replaced = [{texts.REGISTRY[key][2], *request.GET.getlist("old_" + key)} - {now[key]} for key in ("brand", "teacher")]
    return show(request, "texts", "متن‌های سایت", form=form, rows=rows, query=query, group=group, groups=[(name, title) for name, (title, _) in texts.GROUPS.items()], may_change=may_change,
                leftovers=old_names(*replaced) if group == "names" and not query else [])


def save_text(key, value, shown, stored):
    """Keeps only what differs from the default. True when something changed. The brand is saved before the name that depends on it."""
    default = texts.REGISTRY[key][2]
    if key in texts.MAY_BE_EMPTY:
        plain = value == default and "brand" not in stored
    else:
        plain, value = value in ("", default), value or default
    if value == shown:
        return False
    if plain:
        Text.objects.filter(key=key).delete()
        stored.pop(key, None)
    else:
        Text.objects.update_or_create(key=key, defaults={"value": value})
        stored[key] = value
    return True


@admin.register(Text)
class TextAdmin(ReadOnly, admin.ModelAdmin):
    """Only for the menu and the history of the panel; texts are changed on their own page, which checks them."""

    fields = ("key", "value")

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse("admin:look_texts"))


# ---------- theme

def icon_png(upload):
    """Like images.to_webp, but PNG, which every browser and phone takes as an icon."""
    if upload.size > images.MAX_BYTES:
        raise ValidationError("حجم عکس باید کمتر از ۵ مگابایت باشد.")
    try:
        source = Image.open(upload, formats=["JPEG", "PNG", "WEBP"])
        if source.width * source.height > images.MAX_PIXELS:
            raise ValidationError("ابعاد عکس خیلی بزرگ است.")
        width, height = source.size
        source.thumbnail((512, 512))
        picture = Image.new("RGBA", source.size)  # only pixels are copied: no text, colour profile or place of the photo
        picture.paste(source.convert("RGBA"))
        out = BytesIO()
        picture.save(out, "PNG", optimize=True)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("این فایل عکس سالمی نیست. JPG، PNG یا WebP بفرستید.")
    if width != height or width < 48:
        raise ValidationError(fa(f"آیکن باید مربع و دست‌کم ۴۸ در ۴۸ باشد. این عکس {width} در {height} است."))
    return ContentFile(out.getvalue(), secrets.token_hex(16) + ".png")


class ColourForm(forms.ModelForm):
    class Meta:
        model = Theme
        fields = ["ink", "paper", "ink2", "gold", "orange", "heading_font"]
        labels = {"ink": "نوشته و سربرگ", "paper": "زمینهٔ صفحه", "ink2": "بخش‌های تیره", "gold": "دکمه‌های صفحه و رنگ تیتر", "orange": "دکمهٔ بالای سایت، خط‌ها و نشانه‌ها",
                  "heading_font": "فونت تیترها"}
        widgets = {"heading_font": forms.RadioSelect, **{name: forms.TextInput(attrs={"dir": "ltr"}) for name in theme.COLOURS}}
        error_messages = {name: {"invalid": "رنگ را مثل #f0bd4f بنویسید."} for name in theme.COLOURS}

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        ink, paper = data["ink"].lower(), data["paper"].lower()
        ratio = theme.contrast(ink, paper)
        if theme.luminance(ink) > theme.luminance(paper):
            self.add_error("ink", "رنگ نوشته باید از رنگ زمینه تیره‌تر باشد.")
        elif ratio < theme.READABLE:
            self.add_error("ink", fa(f"روی زمینهٔ صفحه خوانا نیست ({ratio:.1f} از ۴٫۵). یکی را تیره‌تر یا روشن‌تر کنید.").replace(".", "٫", 1))
        if theme.contrast(data["ink2"].lower(), paper) < theme.READABLE:
            self.add_error("ink2", "نوشته‌های روشن روی این رنگ خوانا نیستند. تیره‌ترش کنید.")
        return data

    def warnings(self):
        data = self.cleaned_data
        for name, words in (("gold", "رنگ دکمه‌های صفحه"), ("orange", "رنگ دکمهٔ بالای سایت")):
            if theme.contrast(data[name], data["ink"]) < 3:
                yield f"{words} در سربرگ تیره سخت دیده می‌شود. ذخیره شد، ولی رنگ روشن‌تر بهتر است."


class PictureForm(forms.ModelForm):
    class Meta:
        model = Theme
        fields = ["logo", "favicon", "share_image"]
        labels = {"logo": "لوگو (اختیاری)", "favicon": "آیکن سایت (اختیاری)", "share_image": "عکس اشتراک‌گذاری (اختیاری)"}
        help_texts = {
            "logo": "اگر خالی باشد، نام سایت نوشته می‌شود. جایش زمینهٔ تیره دارد؛ بهتر است دور لوگو شفاف باشد.",
            "favicon": "مربع، بهتر است ۵۱۲ در ۵۱۲. کنار نام سایت در مرورگر و گوگل دیده می‌شود.",
            "share_image": "۱۲۰۰ در ۶۳۰. وقتی لینک سایت در تلگرام فرستاده می‌شود، این عکس دیده می‌شود.",
        }
        error_messages = {name: {"invalid_image": "این فایل عکس سالمی نیست. JPG، PNG یا WebP بفرستید."} for name in ("logo", "favicon", "share_image")}

    def converted(self, name, convert):
        value = self.cleaned_data[name]
        return convert(value) if isinstance(value, UploadedFile) else value

    def clean_logo(self):
        return self.converted("logo", lambda upload: ContentFile((made := images.to_webp(upload, 800))[1], made[0]))

    def clean_favicon(self):
        return self.converted("favicon", icon_png)

    def clean_share_image(self):
        def convert(upload):
            name, content, (width, height) = images.to_webp(upload, 1600)
            if width < 600 or height < 315:
                raise ValidationError(fa(f"این عکس {width} در {height} است و کوچک دیده می‌شود. دست‌کم ۶۰۰ در ۳۱۵، بهتر ۱۲۰۰ در ۶۳۰."))
            return ContentFile(content, name)
        return self.converted("share_image", convert)


def section_form(*args, **kwargs):
    """The switches of the home page, from the part of the site that shows it."""
    sections = registry.home().sections
    return forms.modelform_factory(Theme, fields=list(sections), labels={name: label for name, (label, _) in sections.items()},
                                   help_texts={name: words for name, (_, words) in sections.items()})(*args, **kwargs)


class CssForm(forms.ModelForm):
    class Meta:
        model = Theme
        fields = ["custom_css"]
        labels = {"custom_css": "کد (اختیاری)"}
        widgets = {"custom_css": forms.Textarea(attrs={"rows": 14, "dir": "ltr", "class": "ui-ltr", "spellcheck": "false"})}
        help_texts = {"custom_css": "برای کسی که CSS بلد است. اگر سایت به هم ریخت، این خانه را خالی و ذخیره کنید."}

    def clean_custom_css(self):
        css = self.cleaned_data["custom_css"].replace("\r\n", "\n")
        if len(css) > 50_000:
            raise ValidationError("این کد خیلی بلند است. تا ۵۰ هزار حرف جا می‌شود.")
        if problem := theme.css_problem(css):
            raise ValidationError(problem)
        return css


PARTS = {"colours": ("رنگ و فونت", ColourForm), "pictures": ("لوگو و عکس‌ها", PictureForm),
         "sections": ("بخش‌های صفحهٔ اول", section_form), "css": ("کد CSS", CssForm)}


def theme_page(request, part="colours"):
    need(request, "cms.view_theme")
    # Each part has its own form with its own fields, so no request can change a field of another part.
    allowed = {name: words for name, (words, _) in PARTS.items() if name != "css" or request.user.is_superuser}
    if not registry.home().sections:
        del allowed["sections"]
        if part == "sections":
            raise Http404
    if part not in allowed:
        raise PermissionDenied if part in PARTS else Http404
    words, form_class = PARTS[part]
    may_change = request.user.has_perm("cms.change_theme")
    here = reverse("admin:look_theme") if part == "colours" else reverse("admin:look_theme_part", args=[part])
    form = form_class(instance=Theme.load())
    if request.method == "POST":
        need(request, "cms.change_theme")
        if "reset" in request.POST:
            old = look_editor.snapshot()
            item = Theme.load()
            for name in form.fields:
                setattr(item, name, Theme._meta.get_field(name).get_default())
            item.save()
            look_editor.remember(old)
            security.record(request, item, f"{words}: برگشت به حالت اصلی")
            messages.success(request, f"{words} به حالت اصلی برگشت.")
            return redirect(here)
        old = look_editor.snapshot()  # before the form, which writes into its instance while it checks
        form = form_class(request.POST, request.FILES, instance=Theme.load())
        if form.is_valid():
            item = form.save()
            look_editor.remember(old)
            names = "، ".join(str(form.fields[name].label) for name in form.changed_data)
            if names:
                security.record(request, item, f"{words} عوض شد: {names}")
            messages.success(request, f"{words} ذخیره شد.")
            for warning in form.warnings() if part == "colours" else ():
                messages.warning(request, warning)
            return redirect(here)
        # A refused upload leaves its file in the form's object; the page must show what the site really has.
        form.instance = Theme.load()
    tabs = [(reverse("admin:look_theme") if name == "colours" else reverse("admin:look_theme_part", args=[name]), title, name == part)
            for name, title in allowed.items()]
    fields = [{"field": form[name], "default": Theme._meta.get_field(name).get_default(), "file": getattr(form.instance, name, None)}
              for name in form.fields]
    return show(request, "theme", "رنگ، لوگو و بخش‌ها", part=part, form=form, fields=fields, tabs=tabs, words=words, may_change=may_change, brand=seo.brand())


@admin.register(Theme)
class ThemeAdmin(ReadOnly, admin.ModelAdmin):
    """Only for the menu and the history of the panel; the look is changed on its own page, which checks it."""

    def has_delete_permission(self, request, obj=None):
        return False

    def get_exclude(self, request, obj=None):
        return () if request.user.is_superuser else ("custom_css",)

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse("admin:look_theme"))
