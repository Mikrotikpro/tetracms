"""Small pieces shared by the forms of articles, pages and courses."""
import re

from django import forms
from django.db import models

from ..text import to_ascii_digits

GOOGLE = {
    "seo_title": "عنوان در گوگل (اختیاری)", "seo_description": "توضیح در گوگل (اختیاری)", "focus_keyword": "کلمهٔ اصلی (اختیاری)",
    "noindex": "در گوگل نشان داده نشود",
}
GOOGLE_HELP = {
    "seo_title": "اگر خالی باشد، همان عنوان بالا نشان داده می‌شود.", "seo_description": "یکی دو جمله که خواننده را به کلیک برساند. اگر خالی باشد، از متن ساخته می‌شود.",
    "focus_keyword": "عبارتی که خواننده در گوگل می‌نویسد. فقط برای راهنمای پایین همین بخش است و در سایت دیده نمی‌شود.",
}


class NumberText(forms.TextInput):
    """A number typed with Persian or Latin digits, also as ۱۵٬۰۰۰. A browser refuses Persian digits in type=number without a word."""

    def __init__(self):
        super().__init__(attrs={"inputmode": "numeric", "dir": "ltr", "class": "vIntegerField"})

    def value_from_datadict(self, data, files, name):
        value = data.get(name)
        return re.sub(r"(?<=\d)[٬,،](?=\d{3})", "", to_ascii_digits(value)) if isinstance(value, str) else value


class PersianNumbers:
    """For admin classes and inlines."""

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if isinstance(db_field, (models.PositiveIntegerField, models.PositiveSmallIntegerField)):
            kwargs["widget"] = NumberText()
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class TextDate:
    """The date of the last change, which readers and Google see, follows the text. A change of only the `quiet` fields leaves it."""

    quiet = {"order", "focus_keyword", "take_address", "is_published"}
    quiet_inlines = True

    def save_model(self, request, obj, form, change):
        obj._date_before = type(obj).objects.filter(pk=obj.pk).values_list("updated_at", flat=True).first() if change else None
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj, start = form.instance, getattr(form.instance, "published_at", None)
        before = obj._date_before
        if not before or set(form.changed_data) - self.quiet or (start and before < start):
            return
        if self.quiet_inlines or not any(formset.has_changed() for formset in formsets):
            type(obj).objects.filter(pk=obj.pk).update(updated_at=before)
            obj.updated_at = before


class ArticleTools:
    """The buttons above the form («نسخه‌های قبلی»، «دیدن در سایت») and the private preview link."""

    change_form_template = "panel/content_form.html"

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        from cms_core import content_addresses as addresses
        from cms_core.admin_content import preview_address

        if obj:
            context["public"] = addresses.look(obj.get_absolute_url(), redirects=False)[0] == addresses.ALIVE
            context["preview"] = preview_address(request, obj)
        return super().render_change_form(request, context, add, change, form_url, obj)
