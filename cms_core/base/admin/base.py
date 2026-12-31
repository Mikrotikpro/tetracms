from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.urls import reverse

from .. import seo
from ..images import to_webp


class EditorWidget(forms.Textarea):
    class Media:
        js = ["vendor/tinymce/tinymce.min.js", "panel/editor.js"]

    def __init__(self):
        super().__init__(attrs={"class": "rich-editor", "rows": 22})

    def build_attrs(self, base_attrs, extra_attrs=None):
        return {**super().build_attrs(base_attrs, extra_attrs), "data-upload": reverse("admin:upload_image")}


class PictureMixin:
    """Every ImageField is re-encoded to WebP before it is stored."""

    def save_model(self, request, obj, form, change):
        for name in form.changed_data:
            upload = form.cleaned_data.get(name)
            if isinstance(form.fields.get(name), forms.ImageField) and upload:
                try:
                    filename, content, _ = to_webp(upload, 1600)
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                    setattr(obj, name, form.initial.get(name) or "")
                else:
                    setattr(obj, name, ContentFile(content, filename))
        super().save_model(request, obj, form, change)


class SeoAdmin(PictureMixin, admin.ModelAdmin):
    """Rich editor plus the live SEO box (static/panel/seo.js)."""

    seo_fields = ("سئو", {"fields": ("focus_keyword", "seo_title", "seo_description", "noindex"), "classes": ("seo-box",)})
    prepopulated_fields = {"slug": ("title",)}

    class Media:
        js = ["panel/seo.js"]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == self.model.html_field:
            kwargs["widget"] = EditorWidget()
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == "seo_title":
            field.widget.attrs["data-brand"] = seo.brand()  # for the preview in seo.js
        return field

    def response_add(self, request, obj, post_url_continue=None):
        self.offer_menu(request, obj)
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        self.offer_menu(request, obj)
        return super().response_change(request, obj)

    def offer_menu(self, request, obj):
        from cms_core.look import offer_menu

        if self.opts.model_name == "page":
            offer_menu(request, obj)

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else self.prepopulated_fields

    @admin.display(description="سئو", boolean=True)
    def seo_ready(self, obj):
        return bool(obj.seo_title and obj.seo_description and not obj.noindex)
