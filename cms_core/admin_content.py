"""Panel pages of the area «content». The forms of articles and pages are in base/admin/content.py."""
from types import SimpleNamespace
from urllib.parse import unquote, urlencode, urlsplit

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.text import Truncator
from django.views.decorators.http import require_GET, require_POST

from cms_core.base.html import first_text
from cms_core.base.middleware import SITE
from cms_core.base.models import Article, Category, Page
from cms_core.base.templatetags.fa import fa, jalali

from . import content_addresses as addresses
from . import content_history as history
from . import content_library as library
from . import rights
from .admin_base import OwnRows, ReadOnly, staff_who_may
from .models import LibraryImage, Missing, Redirect, Revision
from .security import record

BIN = (Article, Page)  # what the recycle bin holds


def may(request, what, model):
    """About every row of a model, unless a row is given; then the right of its owner counts too."""
    return rights.may(request.user, what, model)


def kept_item(row):
    """The row that a stored version is a version of, or its model when that row is gone."""
    model = history.KINDS[row.model]
    return model.objects.filter(pk=row.object_id).first() or model


def may_see(request, row):
    """The right for the thing itself decides; a right for the table of versions opens nothing."""
    model = history.KINDS.get(row.model)
    if model is None or not str(row.object_id).isdecimal():
        return False
    if row.deleted:  # the bin is for those who may add any row: a new one has no owner yet
        return rights.full(request.user, "add", model)
    item = kept_item(row)
    if isinstance(item, type):
        return rights.full(request.user, "view", model) or rights.full(request.user, "change", model)
    return may(request, "view", item) or may(request, "change", item)


def may_restore(request, row):
    model = history.KINDS.get(row.model)
    if not model or not may_see(request, row):
        return False
    return rights.full(request.user, "add", model) if row.deleted else may(request, "change", kept_item(row))


def address(name, *args):
    return reverse("admin:" + name, args=args)


def model_address(model, page, *args):
    return address(f"{model._meta.app_label}_{model._meta.model_name}_{page}", *args)


def page(request, template, title, **context):
    site = admin.site
    return TemplateResponse(request, f"panel/{template}.html", {**site.each_context(request), "title": title, **context})


def version_or_404(pk):
    return get_object_or_404(Revision.objects.select_related("user"), pk=pk)


def who(row):
    if row.user:
        return row.user.full_name or row.user.email
    return "کاربر حذف‌شده" if row.user_id else "نامعلوم"


# ---------- versions

def versions(request, model, pk):
    if not (may(request, "view", model) or may(request, "change", model) or rights.narrow(request.user, model)):
        raise PermissionDenied
    item = get_object_or_404(model, pk=pk)
    if not (may(request, "view", item) or may(request, "change", item)):
        raise PermissionDenied
    rows = list(history.versions(model, pk).select_related("user"))
    data, extra = history.snapshot(item)
    for i, row in enumerate(rows):
        row.who = who(row)
        row.what = history.changes(row, rows[i + 1]) if i + 1 < len(rows) else "نخستین نسخهٔ نگه‌داری‌شده"
        row.now = i == 0 and history.same(row.data, data)
    return page(request, "content_history", "نسخه‌های قبلی", item=item, rows=rows, limit=history.LIMIT,
                edit=model_address(model, "change", pk),
                preview=preview_address(request, item))


def preview_address(request, item):
    """A private link for something that visitors cannot open yet, or ""."""
    if addresses.look(item.get_absolute_url(), redirects=False)[0] == addresses.ALIVE or not may(request, "change", item):
        return ""
    return request.build_absolute_uri(reverse("content_preview", args=[history.make_token(item)]))


class RestoreForm(forms.Form):
    """Asks only for what cannot come back as it was."""

    slug = forms.SlugField(label="آدرس تازه", max_length=120, widget=forms.TextInput(attrs={"dir": "ltr"}))
    category = forms.ModelChoiceField(Category.objects.all(), label="دسته")

    def __init__(self, data=None, ask=()):
        super().__init__(data)
        for name in set(self.fields) - set(ask):
            del self.fields[name]


@require_POST
def restore(request, pk):
    row = version_or_404(pk)
    if not may_restore(request, row):
        raise PermissionDenied
    ask = [name for name in ("slug", "category") if name in request.POST]
    form = RestoreForm(request.POST, ask)
    if form.is_valid():
        before = None if row.deleted else history.KINDS[row.model].objects.filter(pk=row.object_id).first()
        kept = history.snapshot(before)[0] if before else None
        try:
            with transaction.atomic():
                item, notes = history.restore(row, form.cleaned_data.get("slug", ""), getattr(form.cleaned_data.get("category"), "pk", None))
                record(request, item, "از سطل بازیافت برگشت." if row.deleted else f"نسخهٔ {when(row)} برگردانده شد. {history.released(item)}".strip())
        except IntegrityError:  # somebody else was a moment faster
            return version(request, row, ValidationError(
                "این مورد همین حالا برگشته است." if row.deleted else "همین حالا کس دیگری چیزی را عوض کرد. دوباره بزنید."))
        except ValidationError as error:
            return version(request, row, error)
        if row.deleted:
            text = "«{}» برگشت و الان پیش‌نویس است. برای دیده شدن در سایت، آن را منتشر کنید."
        elif history.snapshot(item)[0] == kept:
            text = "«{}» همین حالا هم مثل آن نسخه بود؛ چیزی عوض نشد."
        else:
            text = "نسخهٔ قبلی «{}» برگشت. نسخهٔ پیش از آن هم در «نسخه‌های قبلی» مانده است."
        messages.success(request, text.format(item))
        for note in notes:
            messages.warning(request, note)
        return HttpResponseRedirect(model_address(item, "change", item.pk))
    return version(request, row, form=form)


def when(row):
    from django.utils.timezone import localtime

    return f"{jalali(row.created_at)}، ساعت {fa(localtime(row.created_at).strftime('%H:%M:%S'))}"


def version(request, row, error=None, form=None):
    """One stored version: what is in it, how it differs from today, and the button that brings it back."""
    model, fields = history.KINDS[row.model], history.fields_of(row)
    item = None if row.deleted else model.objects.filter(pk=row.object_id).first()
    problems = []
    if error is not None:
        known = error.message_dict if hasattr(error, "error_dict") else {"": error.messages}
        ask = [name for name in ("slug", "category") if name in known]
        first = {"slug": fields.get("slug", ""), "category": item.category_id if item and hasattr(item, "category_id") else None}
        form = RestoreForm({name: first[name] if name not in request.POST else request.POST[name] for name in ask}, ask) if ask else None
        if form:
            form.is_valid()
            for name in ask:
                form.errors.pop(name, None)
                for text in known[name]:
                    form.add_error(name, text)
        problems = [f"{history.LABELS.get(name, '')}: {text}".lstrip(": ") for name, texts in known.items() if name not in ask for text in texts]
    different = ""
    if item:
        data, extra = history.snapshot(item)
        different = history.changes(SimpleNamespace(data=data, extra=extra), row)
    response = page(
        request, "content_version", f"نسخهٔ {when(row)}" if not row.deleted else row.title,
        row=row, who=who(row), fields=fields, item=item, kind=history.NAMES[model], stays=history.STAYS[model], different=different, form=form, problems=problems,
        address=unquote(row_address(model, fields)), sample=first_text(str(fields.get(model.html_field) or ""), 700),
        category=row.extra.get("category", ""), may_restore=may_restore(request, row) and bool(fields),
        may_purge=row.deleted and may(request, "delete", model),
        older=history.versions(model, row.object_id).count() if row.deleted else 0,
        back=address("cms_revision_changelist") if row.deleted else model_address(model, "history", row.object_id) if item else "")
    if error is not None or problems:
        response.status_code = 422
    return response


def row_address(model, fields):
    try:
        return model(slug=str(fields.get("slug") or "")).get_absolute_url()
    except Exception:  # a damaged row may hold anything
        return ""


@require_GET
def look(request, pk):
    """A stored version inside the normal page of the site, under the strict rules of the site and not those of the panel."""
    row = version_or_404(pk)
    if not may_see(request, row):
        raise PermissionDenied
    if not history.fields_of(row):
        raise Http404
    try:
        item = history.from_version(row)
    except ValidationError:
        raise Http404
    response = history.show(request, item, "این پیش‌نمایش یک نسخهٔ قدیمی است.")
    response.headers["Content-Security-Policy"] = SITE
    return response


# ---------- recycle bin

def in_bin(request, what="add"):
    """Rows of the recycle bin that this person may see, or may also delete."""
    kinds = [m._meta.label_lower for m in BIN
             if rights.full(request.user, "add", m) and (what == "add" or rights.full(request.user, what, m))]
    return Revision.objects.filter(deleted=True, model__in=kinds)


@require_POST
def purge(request, pk):
    row = version_or_404(pk)
    if not (row.deleted and may_see(request, row) and may(request, "delete", history.KINDS[row.model])):
        raise PermissionDenied
    record(request, row, "برای همیشه از سطل بازیافت پاک شد.")
    history.purge(row)
    messages.success(request, f"«{row}» برای همیشه پاک شد.")
    return HttpResponseRedirect(address("cms_revision_changelist"))


@require_POST
def empty(request):
    if not any(may(request, "add", model) and may(request, "delete", model) for model in BIN):
        raise PermissionDenied
    rows = list(in_bin(request, "delete"))
    for row in rows:
        record(request, row, "برای همیشه از سطل بازیافت پاک شد.")
        history.purge(row)
    messages.success(request, f"{fa(len(rows))} مورد برای همیشه پاک شد." if rows else "چیزی برای پاک کردن نبود.")
    return HttpResponseRedirect(address("cms_revision_changelist"))


@admin.register(Revision)
class RevisionAdmin(ReadOnly, admin.ModelAdmin):
    """The list is the recycle bin; the page of one row shows one stored version."""

    def has_view_permission(self, request, obj=None):
        return may_see(request, obj) if obj else any(may(request, "add", model) for model in BIN)

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        rows = Paginator(in_bin(request).select_related("user"), 50).get_page(request.GET.get("page"))
        counts = {}
        for model, pk in Revision.objects.filter(deleted=False, object_id__in=[row.object_id for row in rows]).values_list("model", "object_id"):
            counts[model, pk] = counts.get((model, pk), 0) + 1
        for row in rows:
            model = history.KINDS[row.model]
            row.kind, row.who, row.may_purge = history.NAMES[model], who(row), may(request, "delete", model)
            row.versions, row.old, row.menu = counts.get((row.model, row.object_id), 0), row.extra.get("old", []), len(row.extra.get("menu", []))
        return page(request, "content_bin", "سطل بازیافت", rows=rows, may_empty=in_bin(request, "delete").count())

    def change_view(self, request, object_id, form_url="", extra_context=None):
        row = version_or_404(object_id) if str(object_id).isdigit() else None
        if row is None:
            raise Http404
        if request.method != "GET" or not may_see(request, row):
            raise PermissionDenied
        return version(request, row)

    def history_view(self, request, object_id, extra_context=None):
        raise Http404


# ---------- picture library

class PictureForm(forms.ModelForm):
    class Meta:
        model = LibraryImage
        fields = ("image", "title", "owner")
        labels = {"image": "عکس", "title": "توضیح عکس برای نابیناها و گوگل", "owner": "عکسِ چه کسی (اختیاری)"}
        help_texts = {"title": "در یک جمله بگویید در عکس چه دیده می‌شود، مثل «پنجرهٔ Firewall در وین‌باکس». با همین هم جست‌وجو می‌شود.",
                      "image": "JPG، PNG یا WebP، تا ۵ مگابایت"}

    def clean_image(self):
        image = self.cleaned_data.get("image")
        return library.converted(image) if "image" in self.changed_data and image else image


def name_of(picture):
    return picture.title or f"عکس {fa(picture.pk)}، بدون توضیح"


def places_of(request):
    if not hasattr(request, "_picture_places"):
        request._picture_places = library.places()
    return request._picture_places


@admin.register(LibraryImage)
class LibraryImageAdmin(OwnRows, admin.ModelAdmin):
    owner_field = "owner"
    owner_fields = ("owner",)
    form = PictureForm
    actions = None
    change_form_template = "panel/content_picture.html"
    delete_confirmation_template = "panel/content_picture_delete.html"

    class Media:
        css = {"all": ["panel/content.css"]}
        js = ["panel/content.js"]

    def get_fields(self, request, obj=None):
        # Another file would get another address, and the texts that show this one would lose it.
        if not obj:
            return ("image", "title")
        return ("title", "owner") if rights.full(request.user, "change", LibraryImage) else ("title",)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "owner":
            kwargs["queryset"] = staff_who_may("cms.own_libraryimage", "cms.add_libraryimage", "cms.change_libraryimage",
                                               keep=getattr(request, "owners_now", {}).get("owner"))
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "owner":
            field.label_from_instance = lambda user: user.full_name or user.email
        return field

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and not (obj and places_of(request).get(obj.image.name))

    def changelist_view(self, request, extra_context=None):
        if not (self.has_view_permission(request) or self.has_change_permission(request)):
            raise PermissionDenied
        if added := request.session.pop("content_added", 0):
            messages.success(request, f"{fa(added)} عکس اضافه شد.")
        query, places = request.GET.get("q", "").strip()[:100], places_of(request)
        rows = self.get_queryset(request)
        rows = rows.filter(title__icontains=query) if query else rows
        rows = Paginator(rows, 48).get_page(request.GET.get("page"))
        for row in rows:
            row.name = name_of(row)
            row.places = len(places.get(row.image.name, []))
        return page(request, "content_library", "کتابخانهٔ عکس", rows=rows, query=query, media=self.media,
                    more=f"{urlencode({'q': query})}&" if query else "", may_add=self.has_add_permission(request))

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        if obj:
            context["places"] = [
                {"words": words if not item or may(request, "view", item) else f"یک {history.NAMES[type(item)]}",
                 "url": model_address(item, "change", item.pk) if item and may(request, "view", item) else ""}
                for words, item in places_of(request).get(obj.image.name, [])]
        return super().render_change_form(request, context, add, change, form_url, obj)

    def delete_view(self, request, object_id, extra_context=None):
        row = self.get_queryset(request).filter(pk=object_id).first() if str(object_id).isdigit() else None
        in_versions = history.mentions(row.image.name, Revision.objects.filter(deleted=False)).count() if row else 0
        return super().delete_view(request, object_id, {**(extra_context or {}), "in_versions": in_versions})

    def delete_model(self, request, obj):
        name, storage = obj.image.name, obj.image.storage
        obj.delete()
        transaction.on_commit(lambda: storage.delete(name))


@require_POST
def upload(request):
    """Several pictures at once. The script sends them one by one, because one request may not be larger than 6 MB."""
    if not rights.may_row(request.user, "add", LibraryImage):
        raise PermissionDenied
    files, titles = request.FILES.getlist("images")[:30], request.POST.getlist("titles")
    added, errors = 0, []
    for i, file in enumerate(files):
        try:
            library.add(file, titles[i] if i < len(titles) else "", request.user)
            added += 1
        except ValidationError as error:
            errors.append({"name": Truncator(file.name).chars(80), "text": " ".join(error.messages)})
    if "application/json" in request.headers.get("Accept", ""):
        if added:  # the script sends them one by one; the list says once how many there were
            request.session["content_added"] = request.session.get("content_added", 0) + added
        return JsonResponse({"added": added, "errors": errors}, status=200 if files else 400)
    if added:
        messages.success(request, f"{fa(added)} عکس اضافه شد.")
    if not files:
        messages.error(request, "هنوز عکسی انتخاب نکرده‌اید.")
    for error in errors:
        messages.error(request, f"{error['name']}: {error['text']}")
    return HttpResponseRedirect(address("cms_libraryimage_changelist"))


@require_GET
def choose(request):
    """The pictures for the box inside the editor."""
    if not (may(request, "view", LibraryImage) or may(request, "change", LibraryImage) or rights.narrow(request.user, LibraryImage)):
        raise PermissionDenied
    query = request.GET.get("q", "").strip()[:100]
    rows = rights.mine(request.user, LibraryImage.objects.all())
    rows = rows.filter(title__icontains=query) if query else rows
    rows = Paginator(rows, 24).get_page(request.GET.get("page"))
    response = JsonResponse({
        "items": [{"url": row.image.url, "title": row.title, "name": name_of(row), "width": row.width, "height": row.height} for row in rows],
        "next": rows.next_page_number() if rows.has_next() else None,
    })
    response.headers["Cache-Control"] = "private, no-store"
    return response


# ---------- redirects, missing addresses, broken links

def tabs(request, here):
    may_see_links = any(may(request, "view", model) for model in history.FIELDS)
    found = [
        ("missing", f"پیدانشده ({fa(Missing.objects.count())})", "cms_missing_changelist", may(request, "view", Missing)),
        ("moved", f"آدرس‌های قدیمی ({fa(Redirect.objects.count())})", "cms_redirect_changelist", may(request, "view", Redirect)),
        ("links", "لینک‌های خراب", "content_links", may_see_links),
    ]
    return [{"title": title, "url": address(name), "here": key == here} for key, title, name, allowed in found if allowed]


class RedirectForm(forms.ModelForm):
    class Meta:
        model = Redirect
        fields = ("path", "target", "is_active")
        labels = {"path": "آدرس قدیمی", "target": "برود به", "is_active": "روشن"}
        help_texts = {"path": "آدرسی که دیگر صفحه‌ای ندارد، مثل ⁦/old-page/⁩",
                      "target": "صفحه‌ای که واقعاً جای آن را گرفته، مثل ⁦/blog/⁩ یا آدرس کاملی که با ⁦https://⁩ شروع می‌شود"}
        widgets = {"path": forms.TextInput(attrs={"dir": "ltr", "class": "vTextField"}),
                   "target": forms.TextInput(attrs={"dir": "ltr", "class": "vTextField"})}

    def clean_path(self):
        from .content import CLOSED

        inside = addresses.own(self.cleaned_data["path"].strip())
        if inside is None:
            raise ValidationError("این آدرس مال سایت دیگری است. فقط آدرس‌های قدیمی همین سایت را می‌شود فرستاد.")
        found = "/" + unquote(urlsplit(inside).path).lstrip("/")
        if found.startswith(CLOSED):
            raise ValidationError("این آدرس را خود سایت لازم دارد.")
        state, where = addresses.look(found, redirects=False)
        if state == addresses.ALIVE:
            raise ValidationError("در این آدرس الان یک صفحهٔ باز هست. فقط آدرسی را بنویسید که دیگر صفحه‌ای ندارد.")
        if state == addresses.HIDDEN and found != self.instance.path:
            raise ValidationError("این آدرس مال یک پیش‌نویس است و با انتشار آن باز می‌شود.")
        if state == addresses.MOVED:
            raise ValidationError(f"خود سایت این آدرس را به {addresses.readable(where)} می‌فرستد و لازم نیست این‌جا بنویسیدش.")
        return found

    def clean(self):
        data = super().clean()
        found, target = data.get("path"), (data.get("target") or "").strip()
        if not found or not target:
            return data
        inside = addresses.own(target)
        if inside is None:  # another site; the model accepts https only
            if target.startswith("https://") and not addresses.destination(target):
                self.add_error("target", "این آدرس درست نیست. آن را از نوار بالای مرورگر کپی کنید.")
            return data
        inside = addresses.readable(inside if inside.startswith(("/", "?", "#")) else "/" + inside)
        same = lambda text: urlsplit(text).path.rstrip("/") == found.rstrip("/")
        if same(inside):
            self.add_error("target", "این همان آدرس قدیمی است و بازدیدکننده دور خودش می‌چرخد. آدرس دیگری بنویسید.")
            return data
        # Straight to the last address, never through another redirect.
        seen = {urlsplit(inside).path}
        while row := Redirect.objects.filter(path=urlsplit(inside).path, is_active=True).exclude(pk=self.instance.pk).first():
            inside = addresses.own(row.target)
            if inside is None:
                data["target"] = row.target
                return data
            if same(inside) or urlsplit(inside).path in seen:
                self.add_error("target", "این آدرس خودش به آدرس قدیمی برمی‌گردد و بازدیدکننده دور خودش می‌چرخد. آدرس دیگری بنویسید.")
                return data
            seen.add(urlsplit(inside).path)
        parts = urlsplit(inside)
        state, where = addresses.look(unquote(parts.path), parts.query, redirects=False)
        if state == addresses.GONE:
            self.add_error("target", "چنین صفحه‌ای در سایت نیست. آدرس را از نوار بالای مرورگر کپی کنید.")
        self.waits = state == addresses.HIDDEN
        data["target"] = addresses.readable(where) if state == addresses.MOVED else inside
        return data


@admin.register(Redirect)
class RedirectAdmin(admin.ModelAdmin):
    form = RedirectForm
    list_display = ("old_address", "goes_to", "state", "used", "is_active")
    list_editable = ("is_active",)
    search_fields = ("path", "target")
    list_per_page = 50
    change_list_template = "panel/content_redirects.html"

    @admin.display(description="آدرس قدیمی", ordering="path")
    def old_address(self, obj):
        return format_html('<span class="ui-ltr">{}</span>', obj.path)

    @admin.display(description="می‌رود به", ordering="target")
    def goes_to(self, obj):
        return format_html('<span class="ui-ltr">{}</span>', addresses.readable(obj.target))

    @admin.display(description="وضعیت")
    def state(self, obj):
        if not obj.is_active:
            return format_html('<span class="ui-badge">{}</span>', "خاموش")
        if not addresses.destination(obj.target):
            return format_html('<span class="ui-badge is-bad">{}</span>', "مقصد باز نیست")
        return format_html('<span class="ui-badge is-ok">{}</span>', "کار می‌کند")

    @admin.display(description="بازدید", ordering="hits")
    def used(self, obj):
        return fa(obj.hits)

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), "tabs": tabs(request, "moved")})

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.is_active:
            addresses.point(Redirect, "target", obj.path, obj.target)  # others that led here go straight on
        Missing.objects.filter(path__in=[obj.path, obj.path.rstrip("/"), obj.path.rstrip("/") + "/"]).delete()
        if getattr(form, "waits", False):
            messages.warning(request, "صفحهٔ مقصد هنوز منتشر نشده. تا وقتی منتشر نشود، بازدیدکننده «پیدا نشد» می‌بیند.")


@admin.register(Missing)
class MissingAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ("wanted", "times", "last")

    class Media:
        css = {"all": ["panel/content.css"]}

    list_display_links = None
    list_per_page = 50
    search_fields = ("path",)
    actions = None
    ordering = ("-hits", "-last_seen")
    change_list_template = "panel/content_missing.html"

    def get_list_display(self, request):
        # The buttons depend on the rights of this person, so the column is made for each request.
        def todo(obj):
            parts = []
            if may(request, "add", Redirect):
                parts.append(format_html('<a class="ui-btn" href="{}?{}">فرستادن به صفحهٔ دیگر</a>', address("cms_redirect_add"),
                                         urlencode({"path": obj.path})))
            if may(request, "delete", Missing):
                parts.append(format_html('<button class="ui-btn is-quiet" formaction="{}">نادیده گرفتن</button>', address("content_ignore", obj.pk)))
            return format_html('<div class="ui-acts">{}{}</div>', *(parts + ["", ""])[:2])
        todo.short_description = "کارها"
        return [*self.list_display, todo]

    @admin.display(description="آدرس", ordering="path")
    def wanted(self, obj):
        return format_html('<span class="ui-ltr">{}</span>', Truncator(obj.path).chars(200))

    @admin.display(description="بازدید", ordering="hits")
    def times(self, obj):
        return fa(obj.hits)

    @admin.display(description="آخرین بار", ordering="last_seen")
    def last(self, obj):
        return jalali(obj.last_seen)

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {
            **(extra_context or {}), "tabs": tabs(request, "missing"), "may_clear": may(request, "delete", Missing) and Missing.objects.exists()})


@require_POST
def ignore(request, pk):
    if not may(request, "delete", Missing):
        raise PermissionDenied
    Missing.objects.filter(pk=pk).delete()
    return HttpResponseRedirect(address("cms_missing_changelist"))


@require_POST
def clear(request):
    if not may(request, "delete", Missing):
        raise PermissionDenied
    Missing.objects.all().delete()
    messages.success(request, "فهرست صفحه‌های پیدانشده خالی شد.")
    return HttpResponseRedirect(address("cms_missing_changelist"))


@require_GET
def links(request):
    allowed = [model for model in history.FIELDS if may(request, "view", model)]
    if not allowed:
        raise PermissionDenied
    words = {addresses.GONE: ("is-bad", "صفحه‌ای نیست"), addresses.HIDDEN: ("is-wait", "منتشر نشده"), addresses.MOVED: ("is-info", "از آدرس قدیمی می‌گذرد")}
    rows = [{**row, "badge": words[row["state"]][0], "words": words[row["state"]][1], "kind": history.NAMES[type(row["item"])],
             "where": addresses.readable(row["address"]), "edit": model_address(row["item"], "change", row["item"].pk)}
            for row in addresses.broken_links() if type(row["item"]) in allowed]
    return page(request, "content_links", "لینک‌های خراب سایت", rows=rows, tabs=tabs(request, "links"))


def urls(admin_site):
    wrap = admin_site.admin_view

    def of(model):
        return require_GET(lambda request, pk: versions(request, model, pk))

    return [
        # The button «تاریخچه» of the forms leads here, also in forms that belong to other areas.
        *(path(f"{model._meta.app_label}/{model._meta.model_name}/<int:pk>/history/", wrap(of(model)), name=f"content_history_{model._meta.model_name}")
          for model in history.FIELDS),
        path("cms/revision/empty/", wrap(empty), name="content_empty"),
        path("cms/revision/<int:pk>/look/", wrap(look), name="content_look"),
        path("cms/revision/<int:pk>/restore/", wrap(restore), name="content_restore"),
        path("cms/revision/<int:pk>/purge/", wrap(purge), name="content_purge"),
        path("cms/libraryimage/upload/", wrap(upload), name="content_upload"),
        path("cms/libraryimage/choose/", wrap(choose), name="content_choose"),
        path("cms/missing/clear/", wrap(clear), name="content_clear"),
        path("cms/missing/<int:pk>/ignore/", wrap(ignore), name="content_ignore"),
        path("cms/redirect/links/", wrap(links), name="content_links"),
    ]
