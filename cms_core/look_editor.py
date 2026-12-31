"""The visual editor: colours, font, logo, sections of the home page and the words of the header, tried in a preview before the
site shows them, and one button back to what was there before the last publish.

It changes the built-in look. Sections are switched on and off; their order is fixed, because the home page is one film with
scenes. Menus of header and foot have their own page.
"""
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from cms_core.base.middleware import policy

from . import registry, security, state, texts, theme
from .models import LookDraft, Text, Theme

PREVIEW = "look"  # the preview key of this editor
HEADER = ("header_menu", "header_login", "header_account", "header_cta")
ALWAYS = (*theme.COLOURS, "heading_font", "logo")


def fields():
    """What this editor may change in the row of the look; never the CSS of the owner and never the theme package."""
    return [*ALWAYS, *registry.home().sections]


def snapshot():
    """The look as it is: {"theme": {field: value}, "texts": {key: stored value or None}}."""
    now = Theme.load()
    stored = dict(Text.objects.filter(key__in=HEADER).values_list("key", "value"))
    values = {name: getattr(now, name) for name in fields()}
    values["logo"] = now.logo.name or ""
    return {"theme": values, "texts": {key: stored.get(key) for key in HEADER}}


def put_on(item, values):
    """Sets the values of a snapshot or draft on a row of the look, without saving it."""
    for name, value in values.items():
        if name in fields():
            setattr(item, name, value)
    picture = Theme._meta.get_field("logo")
    if item.logo and picture.storage.exists(item.logo.name):
        picture.update_dimension_fields(item, force=True)
    else:
        item.logo, item.logo_width, item.logo_height = "", None, None


def apply(found):
    item = Theme.load()
    put_on(item, found.get("theme", {}))
    if item.pk and Theme.objects.filter(pk=item.pk).exists():
        item.save(update_fields=[*fields(), "logo_width", "logo_height", "updated_at"])
    else:
        item.save()
    for key, value in found.get("texts", {}).items():
        if key not in HEADER:
            continue
        if value is None:
            Text.objects.filter(key=key).delete()
        else:
            Text.objects.update_or_create(key=key, defaults={"value": value})
    return item


def row():
    return LookDraft.objects.get_or_create(pk=1)[0]


def remember(old):
    """After a change of the look: `old` is the snapshot from before it, and what "back" returns to. A change of nothing that
    this editor shows (the same values, the CSS, the icon) keeps the earlier one."""
    if snapshot() != old:
        item = row()
        item.before = old
        item.save()


def apply_words(found, request):
    """Without the right to change texts, the words of the header stay as they are."""
    return found if request.user.has_perm("cms.change_text") else {**found, "texts": {}}


def wear():
    """Gives this request the draft instead of what is stored. Nothing is written."""
    now = state.current()
    now.once("look_preview", lambda: True)
    draft = LookDraft.objects.filter(pk=1).values_list("draft", flat=True).first() or {}
    item = Theme.load()
    put_on(item, draft.get("theme", {}))
    item.package = ""  # this editor shows the built-in look, whatever theme is on
    now.theme = item
    words = dict(Text.objects.values_list("key", "value"))
    for key, value in draft.get("texts", {}).items():
        if key in HEADER and value is None:
            words.pop(key, None)
        elif key in HEADER:
            words[key] = value
    now.texts = texts.merged(words)


@require_safe
def preview_css(request, version):
    if not (security.is_trusted_staff(request) and request.user.has_perm("cms.change_theme")):
        raise Http404
    wear()
    answer = HttpResponse(theme.sheet()[0], content_type="text/css; charset=utf-8")
    answer["Cache-Control"] = "private, no-store"
    return answer


# ---------- the page of the panel

def forms_for(data=None, files=None):
    from .look import ColourForm, PictureForm, TextsForm, section_form

    draft = (LookDraft.objects.filter(pk=1).values_list("draft", flat=True).first() or {}) if data is None else {}
    item = Theme.load()
    put_on(item, draft.get("theme", {}))
    stored = dict(Text.objects.values_list("key", "value"))
    stored.update({key: value for key, value in draft.get("texts", {}).items() if value is not None})
    colours = ColourForm(data, instance=item)
    sections = section_form(data, instance=Theme.load() if data is not None else item) if registry.home().sections else None
    logo = PictureForm(data, files, instance=Theme.load())
    for name in ("favicon", "share_image"):
        del logo.fields[name]
    words = TextsForm([key for key in HEADER if key in texts.REGISTRY], stored, data)
    return colours, sections, logo, words, item


def wanted(colours, sections, logo, words, item, data):
    """The draft that the forms describe."""
    values = {name: colours.cleaned_data[name] for name in (*theme.COLOURS, "heading_font")}
    for name in sections.fields if sections else ():
        values[name] = sections.cleaned_data[name]
    upload = logo.cleaned_data.get("logo")
    draft = LookDraft.objects.filter(pk=1).values_list("draft", flat=True).first() or {}
    if isinstance(upload, UploadedFile) or getattr(upload, "file", None) is not None and not getattr(upload, "url", None):
        field = Theme._meta.get_field("logo")
        values["logo"] = field.storage.save(field.generate_filename(None, upload.name), upload)
    elif "logo-clear" in data:
        values["logo"] = ""
    else:
        values["logo"] = draft.get("theme", {}).get("logo", Theme.load().logo.name or "")
    stored = dict(Text.objects.values_list("key", "value"))
    header = {}
    for key in words.fields if words else ():
        value, default = words.cleaned_data[key], texts.REGISTRY[key][2]
        header[key] = None if value in ("", default) and key not in texts.MAY_BE_EMPTY or value == default else value
        if key not in data:
            header[key] = stored.get(key)
    return {"theme": values, "texts": header}


def page(request):
    from .theme_editor import sample_addresses

    if not request.user.has_perm("cms.view_theme"):
        raise PermissionDenied
    may_change = request.user.has_perm("cms.change_theme")
    here = reverse("admin:look_visual")
    action = request.POST.get("do") if request.method == "POST" else None
    if request.method == "POST" and not may_change:
        raise PermissionDenied
    if action == "back":
        with transaction.atomic():
            item = row()
            if item.before:
                current = snapshot()
                changed = apply(apply_words(item.before, request))
                item.before, item.draft = current, {}
                item.save()
                security.record(request, changed, "ظاهر سایت به قبل از آخرین انتشار برگشت.")
                messages.success(request, "ظاهر قبلی برگشت. دوباره بزنید تا برگشتتان برگردد.")
        return redirect(here)
    if action == "discard":
        LookDraft.objects.filter(pk=1).update(draft={})
        messages.success(request, "پیش‌نویس کنار گذاشته شد.")
        return redirect(here)
    if action in ("draft", "publish"):
        colours, sections, logo, words, item = forms_for(request.POST, request.FILES)
        if not request.user.has_perm("cms.change_text"):
            words = None
        checked = [form.is_valid() for form in (colours, sections, logo, words) if form is not None]
        if all(checked):
            found = wanted(colours, sections, logo, words, item, request.POST)
            with transaction.atomic():
                found = apply_words(found, request)
                stored = row()
                if action == "draft":
                    stored.draft = found
                    messages.success(request, "پیش‌نویس ذخیره شد و در پیش‌نمایش دیده می‌شود. سایت هنوز عوض نشده است.")
                else:
                    old = snapshot()
                    security.record(request, apply(found), "ظاهر سایت از ویرایشگر بصری منتشر شد.")
                    if snapshot() != old:
                        stored.before = old
                    stored.draft = {}
                    messages.success(request, "منتشر شد. سایت حالا این ظاهر را دارد.")
                    for warning in colours.warnings():
                        messages.warning(request, warning)
                stored.save()
            return redirect(f"{here}?w={'desktop' if request.GET.get('w') == 'desktop' else 'phone'}")
        messages.error(request, "ذخیره نشد. خطاها را زیر هر خانه ببینید.")
    else:
        colours, sections, logo, words, item = forms_for()
    stored = LookDraft.objects.filter(pk=1).first()
    addresses = sample_addresses()
    shown = request.GET.get("page")
    if shown not in [address for _, address in addresses]:
        shown = addresses[0][1]
    preview = reverse("theme_preview", args=[PREVIEW]) if shown == "/" else reverse("theme_preview_page", args=[PREVIEW, shown.lstrip("/")])
    response = render(request, "panel/look_visual.html", {
        **admin.site.each_context(request), "title": "ویرایشگر بصری", "colours": colours, "sections": sections, "logo": logo["logo"],
        "words": words if request.user.has_perm("cms.change_text") else None, "picture": item.logo, "may_change": may_change, "has_draft": bool(stored and stored.draft),
        "has_before": bool(stored and stored.before), "other_theme": Theme.load().package, "addresses": addresses, "shown": shown,
        "phone": request.GET.get("w") != "desktop", "preview": preview})
    response["Content-Security-Policy"] = policy("'self' 'unsafe-inline'", "'self' data: blob:", "'self' blob:", frames="'self'")
    return response
