from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import models
from django.http import HttpResponseRedirect
from django.urls import reverse

from cms_core import registry

from ..models import SiteSettings
from ..text import to_ascii_digits
from .base import PictureMixin


class SettingsForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = "__all__"

    def clean_service_phone(self):
        """Typed with Persian digits, spaces or dashes too; stored as plain digits."""
        return "".join(to_ascii_digits(self.cleaned_data["service_phone"]).replace("-", " ").split())


@admin.register(SiteSettings)
class SiteSettingsAdmin(PictureMixin, admin.ModelAdmin):
    """Ways of contact and the texts of the home page. The card has a page of its own, see sales/card.py."""

    change_form_template = "panel/look_settings.html"
    form = SettingsForm
    formfield_overrides = {models.URLField: {"widget": forms.URLInput(attrs={"class": "vURLField", "dir": "ltr"})}}
    fieldsets = (
        ("راه‌های تماس", {"fields": ("support_url", "support_text", "telegram_url", "youtube_url", "instagram_url", "aparat_url"),
                         "description": "لینک‌های خالی در سایت دیده نمی‌شوند."}),
        ("سفارش خدمات", {"fields": ("service_telegram_url", "service_phone"), "description": "روی صفحه‌های خدمات دیده می‌شوند."}),
        ("صفحهٔ اول، از بالا: شروع", {"fields": ("home_title", "home_subtitle", "home_story")}),
        ("بخش دوره‌ها و سرفصل‌ها", {"fields": ("courses_title", "path_title", "path_subtitle")}),
        ("بخش آموزش رایگان", {"fields": ("free_title",)}),
        ("بخش معرفی شما و پرسش‌ها", {"fields": ("about_title", "about_text", "about_image", "faq_title")}),
        ("آخر صفحهٔ اول", {"fields": ("final_title", "final_text")}),
        ("در گوگل: صفحهٔ اول", {"fields": ("home_seo_title", "home_seo_description"),
                               "description": "این عنوان‌ها همان‌طور که می‌نویسید دیده می‌شوند؛ نام سایت خودکار به آن‌ها اضافه نمی‌شود."}),
        ("در گوگل: صفحهٔ دوره‌ها", {"fields": ("courses_seo_title", "courses_seo_description")}),
        ("در گوگل: صفحهٔ آموزش‌ها", {"fields": ("blog_seo_title", "blog_seo_description")}),
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        site = SiteSettings.load()
        if not site.pk:  # a new site; the form needs a row
            if not self.has_change_permission(request):
                raise PermissionDenied
            site.save()
        return HttpResponseRedirect(reverse("admin:academy_sitesettings_change", args=[site.pk]))

    def render_change_form(self, request, context, *args, **kwargs):
        return super().render_change_form(request, {**context, "notes": registry.apply("settings.notes", [], request=request)}, *args, **kwargs)
