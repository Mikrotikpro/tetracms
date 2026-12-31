"""The ready-made parts in the form of a fixed page."""
from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from cms_core.base.admin.fields import PersianNumbers
from cms_core.base.images import to_webp

from . import landing, rights
from .models import PageLayout, menu_address

ROWS = {"facts": 4, "summary": 4, "problems": 5, "deliverables": 7, "steps": 6, "questions": 10, "closing": 4}


class LayoutForm(forms.ModelForm):
    related = forms.MultipleChoiceField(label="مقاله‌ها و دورهٔ مرتبط", required=False, widget=forms.CheckboxSelectMultiple,
                                        help_text="پایین صفحه دیده می‌شوند. از دوره‌ها فقط یکی نشان داده می‌شود.")

    art = forms.ChoiceField(label="شکل", required=False, help_text="کنار عنوان و در فهرست خدمات.")

    class Meta:
        model = PageLayout
        fields = "__all__"
        labels = {
            "summary": "معرفی در یکی دو جمله", "image": "عکس (اختیاری)", "image_alt": "توضیح عکس برای نابیناها و گوگل",
            "teaser": "جمله در فهرست خدمات (اختیاری)", "problems_title": "تیتر مشکل‌ها (اختیاری)",
            "deliverables_title": "تیتر کارها (اختیاری)", "facts": "مشخصات پروژه (اختیاری)", "questions": "سؤال و جواب", "closing": "متن کنار دکمهٔ آخر (اختیاری)", "button_label": "نوشتهٔ دکمه (اختیاری)",
            "button_url": "آدرس دکمه (اختیاری)",
        }
        help_texts = {
            "kind": "«فهرست خدمات» همهٔ خدمت‌های منتشرشده را خودش نشان می‌دهد. یک صفحه کافی است.",
            "short_title": "در فهرست خدمات و صفحهٔ اول. تا ۳۰ حرف بهتر است.", "summary": "زیر عنوان صفحه.",
            "teaser": "در فهرست خدمات و صفحهٔ اول. خالی یعنی همان معرفی.",
            "image": "اگر باشد، به جای شکل دیده می‌شود. JPG، PNG یا WebP، تا ۵ مگابایت.", "image_alt": "در یک جمله بگویید در عکس چه دیده می‌شود.",
            "problems_title": "خالی یعنی تیتر همیشگی، که در «متن‌های سایت» است.",
            "problems": "هر خط یک مورد. خالی یعنی این بخش دیده نمی‌شود.",
            "deliverables_title": "خالی یعنی تیتر همیشگی.",
            "deliverables": "هر خط یک مورد، مثل «نقشهٔ شبکه: چه دستگاهی کجاست». اگر لینک دارد، آخر خط بعد از | آدرسش را بنویسید.",
            "facts": "فقط برای «صفحهٔ یک پروژه». هر خط یک مورد، مثل «کارفرما: یک مجتمع اداری» یا «سال: ۱۴۰۵».",
            "steps": "هر خط یک مرحله، مثل «امتحان: سرعت را اندازه می‌گیریم».",
            "questions": "خط اول سؤال، خط بعد جواب. بین سؤال‌ها یک خط خالی بگذارید. لینک را این‌طور بنویسید: [نوشته](/contact/)",
            "closing": "مثلاً اینکه در پیامش چه بنویسد. لینک مثل سؤال و جواب.",
            "button_label": "خالی یعنی متن همیشگی، که در «متن‌های سایت» است.",
            "button_url": "خالی یعنی پشتیبانی تلگرام. وگرنه مثل ⁦https://example.com⁩ یا ⁦/contact/⁩",
            "order": "جای این خدمت در فهرست؛ عدد کوچک‌تر جلوتر می‌آید.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, rows in ROWS.items():
            if name in self.fields:
                self.fields[name].widget.attrs["rows"] = rows
        if "button_url" in self.fields:
            self.fields["button_url"].widget.attrs["dir"] = "ltr"
        if "art" in self.fields:
            self.fields["art"].choices = [("", "بدون شکل"), *((name, title) for name, (title, _) in landing.arts().items())]
        if "related" in self.fields:
            groups = landing.choices()
            known = {key for _, items in groups for key, _ in items}
            # What is a draft now stays chosen: nobody loses a choice by saving another field.
            kept = [key for key in self.instance.related or [] if key not in known]
            self.fields["related"].choices = [*groups, *([("الان منتشر نیست", [(key, key) for key in kept])] if kept else [])]

    def points(self, name):
        text = self.cleaned_data[name]
        for point in getattr(PageLayout(**{name: text}), name[:-1] + "_list"):
            if point["url"]:
                try:
                    menu_address(point["url"])
                except ValidationError:
                    raise ValidationError(f"آدرس «{point['title']}» درست نیست. باید با https:// یا / شروع شود.")
        return text

    def clean_problems(self):
        return self.points("problems")

    def clean_deliverables(self):
        return self.points("deliverables")

    def clean_facts(self):
        return self.points("facts")

    def clean_questions(self):
        text = self.cleaned_data["questions"]
        if text.strip() and not PageLayout(questions=text).faq:
            raise ValidationError("زیر هر سؤال، در خط بعد، جوابش را بنویسید.")
        return text

    def clean_image(self):
        """Every picture is stored as WebP, like all others of the panel."""
        upload = self.cleaned_data.get("image")
        if not upload or "image" not in self.changed_data:
            return upload
        name, content, _ = to_webp(upload, 1600)
        return ContentFile(content, name)


class LayoutInline(PersianNumbers, admin.StackedInline):
    model = PageLayout
    form = LayoutForm
    extra, max_num = 0, 1
    fieldsets = (
        (None, {"fields": (("kind", "order"), "short_title", "summary", "teaser")}),
        ("بخش‌های صفحه", {"fields": ("problems_title", "problems", "deliverables_title", "deliverables", "steps", "facts", "questions", "closing")}),
        ("دکمه", {"fields": (("button_label", "button_url"),)}),
        ("شکل و عکس", {"fields": ("art", "image", "image_alt")}),
        ("بیشتر بخوان", {"fields": ("related",)}),
    )

    # The parts have no rights of their own. Roles that exist already do not get new ones, and whoever may write the page may write all of it.
    # obj is the page, or None for a new one. A writer's own page counts like the right for every page.
    def has_view_permission(self, request, obj=None):
        return any(rights.may_row(request.user, verb, obj or self.parent_model) for verb in ("view", "change"))

    def has_change_permission(self, request, obj=None):
        return rights.may_row(request.user, "change", obj or self.parent_model)

    def has_add_permission(self, request, obj=None):
        return self.has_change_permission(request, obj) or rights.may_row(request.user, "add", self.parent_model)

    def has_delete_permission(self, request, obj=None):
        return self.has_change_permission(request, obj)
