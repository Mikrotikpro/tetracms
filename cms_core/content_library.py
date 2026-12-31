"""The picture library: adding pictures and finding out where a picture is used."""
import re
from urllib.parse import unquote

from django.conf import settings
from django.core.files.base import ContentFile

from cms_core.base.images import to_webp
from cms_core.base.models import SiteSettings

from . import content_history as history
from .models import LibraryImage, PageLayout, Revision, Text, Theme


def converted(upload):
    """Every picture is decoded and saved again before it is stored."""
    name, content, _ = to_webp(upload, 1600)
    return ContentFile(content, name)


def add(upload, title="", owner=None):
    return LibraryImage.objects.create(image=converted(upload), title=" ".join(title.split())[:150], owner=owner)


def files_in(text):
    return {unquote(name) for name in re.findall(re.escape(settings.MEDIA_URL) + r"""([^"'\s<>()?#\\]+)""", text or "")}


def places():
    """{file name: [(words, item or None)]} for every picture that the site shows, or that something in the recycle bin needs."""
    found = {}

    def note(names, words, item=None):
        for name in names:
            if name and (words, item) not in found.setdefault(str(name), []):
                found[str(name)].append((words, item))

    for model, fields in history.FIELDS.items():
        shown = [model.html_field, *(["image"] if "image" in fields else [])]
        for item in model.objects.only("title", *shown):
            names = files_in(getattr(item, model.html_field))
            if "image" in shown:
                names.add(item.image.name)
            note(names, f"{history.OF[model]} «{item}»", item)
    for layout in PageLayout.objects.exclude(image="").select_related("page"):
        note({layout.image.name}, f"{history.OF[type(layout.page)]} «{layout.page}»", layout.page)
    for theme in Theme.objects.all():
        note({theme.logo.name, theme.favicon.name, theme.share_image.name} | files_in(theme.custom_css), "ظاهر سایت")
    for site in SiteSettings.objects.all():
        note({site.about_image.name}, "معرفی در صفحهٔ اول")
    for value in Text.objects.values_list("value", flat=True):
        note(files_in(value), "متن‌های سایت")
    for row in Revision.objects.filter(deleted=True):
        fields = history.fields_of(row)
        names = {name for value in fields.values() if isinstance(value, str) for name in files_in(value)}
        layout = fields.get("layout")
        note(names | {fields.get("image"), layout.get("image") if isinstance(layout, dict) else None}, f"«{row}» در سطل بازیافت")
    return found
