from django import forms
from django.contrib import admin
from django.db.models import Count
from django.contrib.auth import get_user_model
from django.utils.html import format_html

from cms_core.api import Article, apply, may, mine
from cms_core.api.panel import (
    GOOGLE, GOOGLE_HELP, ArticleTools, OwnInline, OwnRows, PersianNumbers, SeoAdmin, TextDate, extend_admin, fa, may_open, panel_address,
    staff_who_may, when_in_list,
)

from .access import COURSE, course_of, set_course
from .models import Course, Enrollment, Lesson, Section
from .uploads import LessonForm


class WithTrail:
    """The way back above the form: course, section, lesson."""

    change_form_template = "panel/upload_trail.html"

    def trail(self, obj):
        return []

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        trail = [
            (label, item, panel_address(item, "change", item.pk))
            for label, item in (self.trail(obj) if obj else [])
            if may_open(request, item)
        ]
        return super().render_change_form(request, {**context, "trail": trail}, add, change, form_url, obj)


class OwnChoices:
    """A section or a lesson can only be put where its owner may change things: never moved into a foreign course."""

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name in ("course", "section") and db_field.related_model in (Course, Section):
            path = "teacher" if db_field.related_model is Course else "course__teacher"
            rows = db_field.related_model.objects.all()
            if not may(request.user, "change", self.model):
                rows = rows.filter(**{path: request.user.pk})
            kwargs["queryset"] = rows.select_related("course") if db_field.related_model is Section else rows
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class TeacherVideos:
    """The path of a video is text. A teacher names only their own uploads, or files that their courses use already."""

    def get_form(self, request, obj=None, change=False, **kwargs):
        return limit_videos(request, super().get_form(request, obj, change, **kwargs))


def limit_videos(request, form):
    if may(request.user, "change", Lesson):
        return form
    return type(form.__name__, (form,), {"__module__": form.__module__, "teacher": request.user})


class SectionInline(OwnInline, PersianNumbers, admin.TabularInline):
    model = Section
    extra = 0
    fields = ("title", "summary", "order", "lessons_link")
    readonly_fields = ("lessons_link",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(lesson_total=Count("lessons"))

    @admin.display(description="درس‌ها")
    def lessons_link(self, obj):
        if not obj.pk:
            return "بعد از ذخیره"
        return format_html('<a class="ui-btn" href="{}">{} درس، باز کردن</a>', panel_address(Section, "change", obj.pk), fa(obj.lesson_total))


class LessonInline(OwnInline, PersianNumbers, admin.StackedInline):
    model = Lesson
    form = LessonForm
    extra = 0
    show_change_link = True
    fields = (("title", "order"), "video", ("minutes", "is_free"), "notes")

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        formset.form = limit_videos(request, formset.form)
        return formset


class CourseForm(forms.ModelForm):
    class Meta:
        labels = {"slug": "آدرس صفحه", "image": "عکس اصلی (اختیاری)", "is_published": "منتشر شود", **GOOGLE}
        help_texts = {
            "slug": "با حروف انگلیسی و خط تیره، مثل ⁦basic-course⁩. بعد از ذخیره دیگر عوض نمی‌شود.",
            "is_published": "تا این را نزنید، دوره پیش‌نویس می‌ماند و بازدیدکننده آن را نمی‌بیند.", **GOOGLE_HELP,
        }


@admin.register(Course)
class CourseAdmin(OwnRows, TextDate, ArticleTools, PersianNumbers, SeoAdmin):
    form = CourseForm
    publish_fields = ("price", "old_price", "is_published", "is_featured", "order")  # the shop, not the lessons
    owner_fields = ("teacher",)
    quiet = TextDate.quiet | {"price", "old_price", "is_featured"}
    quiet_inlines = False  # the sections are part of the page
    list_display = ("title", "price", "old_price", "is_published", "seo_ready", "order")
    list_editable = ("price", "old_price", "is_published", "order")
    inlines = [SectionInline]

    def get_form(self, request, obj=None, change=False, **kwargs):
        if obj:
            kwargs["help_texts"] = {**CourseForm.Meta.help_texts, "slug": "ثابت است، چون گوگل و لینک‌های قدیمی دوره را با همین آدرس می‌شناسند."}
        return super().get_form(request, obj, change, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        # The address is fixed, because links from Google and the old site point at it.
        return (*super().get_readonly_fields(request, obj), *(("slug",) if obj else ()))

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "teacher":
            kwargs["queryset"] = staff_who_may("education.teach_course", keep=getattr(request, "owners_now", {}).get("teacher"))
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "teacher":
            field.label_from_instance = lambda user: user.full_name or user.email
        return field

    fieldsets = (
        (None, {"fields": ("title", "slug", "summary", "description", "audience", "image")}),
        ("قیمت و مشخصات", {"fields": (("price", "old_price"), ("hours", "lesson_count"), ("is_published", "is_featured", "order"), "teacher")}),
        ("در گوگل", SeoAdmin.seo_fields[1]),
    )


@admin.register(Section)
class SectionAdmin(OwnRows, OwnChoices, WithTrail, PersianNumbers, admin.ModelAdmin):
    list_display = ("title", "course", "order")
    list_editable = ("order",)
    list_filter = (("course", admin.RelatedOnlyFieldListFilter),)
    inlines = [LessonInline]

    def trail(self, obj):
        return [("دوره", obj.course)]


@admin.register(Lesson)
class LessonAdmin(OwnRows, OwnChoices, TeacherVideos, WithTrail, PersianNumbers, admin.ModelAdmin):
    form = LessonForm
    fields = ("section", ("title", "order"), "video", ("minutes", "is_free"), "notes")
    list_display = ("title", "section", "minutes", "is_free", "has_video", "order")
    list_editable = ("order", "is_free")
    list_filter = (("section__course", admin.RelatedOnlyFieldListFilter), "is_free")
    list_select_related = ("section__course",)
    search_fields = ("title",)

    def trail(self, obj):
        return [("دوره", obj.section.course), ("فصل", obj.section)]

    @admin.display(description="ویدیو", boolean=True)
    def has_video(self, obj):
        return bool(obj.video_path)


# ---------- who has which course

class EnrollmentDisplay:
    """Dates in Persian, and no link to a course for somebody who may not open it."""

    readonly_fields = ("paid_with", "since", "course_name")

    def get_fields(self, request, obj=None):
        plain = not may_open(request, Course) and not may(request.user, "change", Enrollment)
        return (*self.first, "course_name" if plain else "course", "paid_with", "since")

    @admin.display(description="سفارش")
    def paid_with(self, obj):
        """Whoever sells courses knows it. Without an order the access was given by hand."""
        return apply("enrollment.paid_with", None, enrollment=obj) or "-"

    @admin.display(description="شروع دسترسی", ordering="created_at")
    def since(self, obj):
        return when_in_list(obj.created_at)

    @admin.display(description="دوره")
    def course_name(self, obj):
        return obj.course.title


class EnrollmentInline(EnrollmentDisplay, admin.TabularInline):
    model, first = Enrollment, ()
    extra = 0
    verbose_name_plural = "دوره‌های باز این کاربر"


@admin.register(Enrollment)
class EnrollmentAdmin(EnrollmentDisplay, admin.ModelAdmin):
    first = ("user",)
    list_display = ("user", "course", "since")
    list_filter = ("course",)
    search_fields = ("user__email", "user__full_name", "user__mobile")
    autocomplete_fields = ("user",)


class WithCourses:
    """The courses of a person, in the pages about people."""

    export_titles = ("نام", "ایمیل", "موبایل", "عضویت", "فعال", "دوره‌ها")

    def get_list_filter(self, request):
        return (*super().get_list_filter(request), "enrollments__course")

    def get_inlines(self, request, obj):
        return [*super().get_inlines(request, obj), *([EnrollmentInline] if obj else [])]

    def export_row(self, user):
        return *super().export_row(user), "، ".join(e.course.title for e in user.enrollments.select_related("course"))


extend_admin(get_user_model(), WithCourses)


# ---------- the course under an article

class LeadsToCourse:
    """A field in the form of the article, although the article itself knows nothing about courses."""

    def get_fieldsets(self, request, obj=None):
        return [(name, {**options, "fields": [*options["fields"], *(["course"] if "category" in options["fields"] else [])]})
                for name, options in super().get_fieldsets(request, obj)]

    def get_form(self, request, obj=None, change=False, **kwargs):
        if self.has_change_permission(request, obj) if obj else self.has_add_permission(request):
            field = self.formfield_for_dbfield(COURSE, request, label="دورهٔ مرتبط (اختیاری)", help_text="پایین مقاله معرفی می‌شود.", required=False)
            course = course_of(obj) if obj else None
            field.initial = course and course.pk
            kwargs["form"] = type(self.form.__name__, (self.form,), {"__module__": self.form.__module__, "course": field})
        return super().get_form(request, obj, change, **kwargs)

    @admin.display(description="دورهٔ مرتبط")
    def course(self, obj):
        """For those who may only look."""
        return course_of(obj) or "-"

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "course" in form.changed_data:
            set_course(obj, form.cleaned_data["course"])


extend_admin(Article, LeadsToCourse)
