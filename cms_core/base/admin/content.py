import json
import re

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db.models import Count
from django.http import HttpResponseRedirect, JsonResponse
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.text import Truncator
from django.views.decorators.http import require_POST

from cms_core import content_addresses as addresses
from cms_core import blocks, seo_panel, tags
from cms_core import content_history as history
from cms_core import registry, rights
from cms_core.admin_base import OwnRows, staff_who_may
from cms_core.admin_landing import LayoutInline
from cms_core.models import LibraryImage, Tag
from cms_core.rights import may
from cms_core.security import record

from ..images import to_webp
from ..models import Article, Category, OldAddress, Page
from ..templatetags.fa import fa, jalali
from .base import SeoAdmin
from .fields import GOOGLE, GOOGLE_HELP, ArticleTools, PersianNumbers, TextDate

WARNING = "این صفحه در گوگل با آدرس قبلی شناخته می‌شود. فقط اگر لازم است عوضش کنید؛ آدرس قبلی خودش به آدرس تازه می‌رود."


class AddressForm(forms.ModelForm):
    """Warns before a known address changes, and asks before an address is taken from an old link."""

    take_address = forms.BooleanField(label="این آدرس را برای این صفحه بردار", required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "slug" in self.fields:
            self.fields["slug"].widget.attrs["dir"] = "ltr"
            if self.instance.pk:
                self.fields["slug"].help_text = WARNING

    def clean(self):
        data = super().clean()
        slug, model = data.get("slug"), self._meta.model
        if slug and "slug" in self.changed_data:
            if problem := addresses.occupied(model, slug, self.instance.pk):
                self.add_error("slug", problem)
            elif (question := addresses.claimed(model, slug, self.instance.pk)) and "take_address" not in self.fields:
                self.add_error("slug", question + " آدرس دیگری بنویسید.")
            elif question and data.get("take_address"):
                self.instance._taken = question
            elif question:
                self.fields["take_address"].widget = forms.CheckboxInput()
                self.add_error("slug", question + " اگر می‌خواهید از این به بعد مال این صفحه باشد، گزینهٔ زیر را بزنید و دوباره ذخیره کنید؛ وگرنه آدرس دیگری بنویسید.")
        return data


class BlockForm(AddressForm):
    """The blocks travel in a hidden field. Empty = the classic editor, whose text field then counts."""

    blocks_json = forms.CharField(required=False, strip=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        stored = getattr(self.instance, "blocks", None)
        if "blocks_json" in self.fields:
            self.initial["blocks_json"] = "" if stored is None else json.dumps(stored, ensure_ascii=False)
            if self.data.get(self.add_prefix("blocks_json")) and "body" in self.fields:
                self.fields["body"].required = False  # made from the blocks

    def clean(self):
        data = super().clean()
        if "blocks_json" not in self.fields or "blocks_json" in self.errors:
            return data
        self.instance.blocks = None
        if text := data.get("blocks_json"):
            try:
                self.instance.blocks = blocks.parse(text)
            except ValidationError as error:
                self.add_error(None, error)
                return data
            data["body"] = blocks.render(self.instance.blocks)
            if not data["body"]:
                self.add_error(None, "متن خالی است. دست‌کم یک بلوک پر کنید.")
        return data


class ArticleForm(BlockForm):
    tags = forms.ModelMultipleChoiceField(Tag.objects.all(), label="برچسب‌ها (اختیاری)", required=False,
                                          widget=forms.CheckboxSelectMultiple)
    new_tags = forms.CharField(label="برچسب تازه (اختیاری)", required=False, max_length=200, help_text="چند برچسب را با ویرگول جدا کنید.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "tags" in self.fields and self.instance.pk:
            self.initial["tags"] = list(Tag.objects.filter(links__article=self.instance.pk))
        if "summary" in self.fields:
            self.fields["summary"].widget.attrs["rows"] = 3

    class Meta:
        labels = {
            "title": "عنوان", "summary": "خلاصه (اختیاری)", "body": "متن مقاله", "image": "عکس اصلی (اختیاری)",
            "image_alt": "توضیح عکس برای نابیناها و گوگل", "video_url": "ویدیوی آپارات (اختیاری)", "category": "دسته",
            "slug": "آدرس صفحه", "is_published": "منتشر شود", "published_at": "زمان انتشار (اختیاری)", "author": "نویسنده (اختیاری)", **GOOGLE,
        }
        help_texts = {
            "summary": "یکی دو جمله که زیر عنوان و در فهرست مقاله‌ها دیده می‌شود.",
            "image": "بالای مقاله و هنگام فرستادن لینک در تلگرام دیده می‌شود. JPG، PNG یا WebP، تا ۵ مگابایت.",
            "image_alt": "در یک جمله بگویید در عکس چه دیده می‌شود.",
            "video_url": "مثل ⁦https://www.aparat.com/v/abc12⁩. به جای عکس اصلی بالای مقاله پخش می‌شود.",
            "slug": "با حروف انگلیسی و خط تیره، مثل ⁦first-article⁩",
            "is_published": "تا این را نزنید، مقاله پیش‌نویس می‌ماند و بازدیدکننده آن را نمی‌بیند.",
            "published_at": "خالی یعنی همان لحظهٔ انتشار. اگر تاریخ آینده بگذارید، مقاله خودش سر وقت باز می‌شود.", **GOOGLE_HELP,
        }


class PageForm(BlockForm):
    class Meta:
        labels = {"title": "عنوان", "body": "متن صفحه", "slug": "آدرس صفحه", "is_published": "منتشر شود", "order": "ترتیب در پایین سایت",
                  "author": "نویسنده (اختیاری)", **GOOGLE}
        help_texts = {
            "slug": "با حروف انگلیسی و خط تیره، مثل ⁦about-us⁩",
            "is_published": "تا این را نزنید، صفحه پیش‌نویس می‌ماند و بازدیدکننده آن را نمی‌بیند.",
            "order": "صفحه‌ای که عدد کوچک‌تری دارد، جلوتر می‌آید.", **GOOGLE_HELP,
        }


class CategoryForm(AddressForm):
    class Meta:
        labels = {"name": "نام دسته", "slug": "آدرس صفحه", "order": "ترتیب", "seo_title": GOOGLE["seo_title"], "seo_description": GOOGLE["seo_description"]}
        help_texts = {"slug": "با حروف انگلیسی و خط تیره، مثل ⁦network⁩", "order": "دسته‌ای که عدد کوچک‌تری دارد، جلوتر می‌آید."}


class AddressAdmin:
    """Puts the question of AddressForm under the address field, for those who may change it."""

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        if not rights.full(request.user, "change" if obj else "add", self.model):
            form.base_fields.pop("take_address", None)  # a declared field is in the form even when no fieldset shows it
        return form

    def get_fieldsets(self, request, obj=None):
        sets = super().get_fieldsets(request, obj)
        # Taking an address away from a redirect or another article is not a matter of one's own row.
        allowed = rights.full(request.user, "change" if obj else "add", self.model)
        found = []
        for name, options in sets:
            fields = [field for field in options["fields"] if field not in ("take_address", "blocks_json")]
            if allowed and "slug" in fields:
                fields.insert(fields.index("slug") + 1, "take_address")
            editing = self.has_change_permission(request, obj) if obj else self.has_add_permission(request)
            if editing and "body" in fields and "blocks_json" in getattr(self.form, "declared_fields", {}):
                fields.insert(fields.index("body") + 1, "blocks_json")
            found.append((name, {**options, "fields": fields}))
        return found

    # An address taken from a redirect or from another article is written in the log, with the place it led to.
    def log_addition(self, request, obj, message):
        entry = super().log_addition(request, obj, message)
        self.log_address(request, obj)
        return entry

    def log_change(self, request, obj, message):
        entry = super().log_change(request, obj, message)
        self.log_address(request, obj)
        return entry

    def log_address(self, request, obj):
        if question := getattr(obj, "_taken", ""):
            record(request, obj, f"آدرس {addresses.address_of(obj)} برای این مورد برداشته شد. تا پیش از این: {question}")
        elif text := history.released(obj):
            record(request, obj, text)


class WritingAdmin(OwnRows, AddressAdmin, TextDate, ArticleTools, PersianNumbers, SeoAdmin):
    """Articles and pages: versions, private preview, and a recycle bin instead of deleting."""

    delete_confirmation_template = "panel/content_delete.html"
    owner_field = "author"
    owner_fields = ("author",)
    actions = ["delete_selected"]
    list_per_page = 50

    class Media:
        css = {"all": ["panel/blocks.css"]}
        js = ["panel/content.js", "panel/blocks.js"]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        return seo_panel.editor(request, super().changeform_view(request, object_id, form_url, extra_context))

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "author":
            kwargs["queryset"] = staff_who_may(*(f"academy.{verb}_{self.opts.model_name}" for verb in ("add", "change", "write")),
                                               keep=getattr(request, "owners_now", {}).get("author"))
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "author":
            field.label_from_instance = lambda user: user.full_name or user.email
        return field

    @admin.display(description="وضعیت", ordering="is_published")
    def state(self, obj):
        start = getattr(obj, "published_at", None)
        if not obj.is_published:
            return format_html('<span class="ui-badge">{}</span>', "پیش‌نویس")
        if start and start > timezone.now():
            clock = fa(timezone.localtime(start).strftime("%H:%M"))
            return format_html('<span class="ui-badge is-info">{}، ساعت {}</span>', jalali(start), clock)
        return format_html('<span class="ui-badge is-ok">{}</span>', "منتشر شده")

    @admin.display(description="آخرین ویرایش", ordering="updated_at")
    def edited(self, obj):
        return jalali(obj.updated_at)

    # ---------- to the recycle bin

    def targets(self, item):
        """Pages that could replace this one, as (address, title)."""
        found = [(reverse("blog"), "فهرست آموزش‌ها")]
        found += [(reverse(page.name), f"فهرست {registry.kinds()[page.name].title}") for page in registry.list_pages() if page.name != "blog"]
        found += [(reverse("blog_category", args=[c.slug]), f"دستهٔ {c.name}") for c in Category.objects.all()]
        for rows in (addresses.public_articles(), Page.objects.filter(is_published=True)):
            found += [(other.get_absolute_url(), other.title) for other in rows.only("title", "slug") if other != item]
        return found

    def delete_view(self, request, object_id, extra_context=None):
        item = self.get_object(request, object_id)
        extra = {**(extra_context or {}), "title": "انتقال به سطل بازیافت"}
        if item and self.has_delete_permission(request, item):
            extra |= {"linking": addresses.linking_to(item), "menu_links": history.menu_links(item).count(), "targets": self.targets(item),
                      "public": addresses.look(item.get_absolute_url(), redirects=False)[0] == addresses.ALIVE}
            target = request.POST.get("target", "")
            if target and target not in dict(extra["targets"]):
                messages.error(request, "این صفحه را نمی‌شود جایگزین کرد. یکی از صفحه‌های فهرست را انتخاب کنید.")
                return HttpResponseRedirect(request.path)
        return super().delete_view(request, object_id, extra)

    def delete_model(self, request, obj):
        history.discard(obj, request.user, request.POST.get("target", ""))

    def response_delete(self, request, obj_display, obj_id):
        messages.success(request, self.gone(f"«{obj_display}»"))
        return HttpResponseRedirect(reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist"))

    def gone(self, what):
        return format_html('{} به سطل بازیافت رفت. <a href="{}">دیدن سطل و برگرداندن</a>', what, reverse("admin:cms_revision_changelist"))

    @admin.action(permissions=["delete"], description="انتقال به سطل بازیافت")
    def delete_selected(self, request, queryset):
        if request.POST.get("post"):
            items = list(queryset)
            self.log_deletions(request, items)
            for item in items:
                history.discard(item, request.user)
            messages.success(request, self.gone(f"{fa(len(items))} مورد"))
            return None
        rows = [{"item": item, "linking": len(addresses.linking_to(item))} for item in queryset]
        return TemplateResponse(request, "panel/content_delete_selected.html", {
            **self.admin_site.each_context(request), "title": "انتقال به سطل بازیافت", "rows": rows, "opts": self.opts})


class TagForm(forms.ModelForm):
    class Meta:
        labels = {"name": "نام برچسب"}

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if Tag.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise ValidationError("برچسبی با همین نام هست.")
        return name


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """The address is made from the name once and stays, so old links keep working."""

    form = TagForm
    list_display = ("name", "articles", "address")
    search_fields = ("name",)
    fields = ("name",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(total=Count("links"))

    def save_model(self, request, obj, form, change):
        if not change:
            obj.slug = tags.address(obj.name)
            number = 2
            while Tag.objects.filter(slug=obj.slug).exists():
                obj.slug, number = f"{tags.address(obj.name)}-{number}", number + 1
        super().save_model(request, obj, form, change)

    @admin.display(description="مقاله‌ها", ordering="total")
    def articles(self, obj):
        return fa(obj.total)

    @admin.display(description="آدرس")
    def address(self, obj):
        return format_html('<span class="ui-ltr">{}</span>', addresses.readable(obj.get_absolute_url()))


class OldAddressInline(admin.TabularInline):
    model = OldAddress
    extra = 0
    classes = ("collapse",)
    verbose_name_plural = "آدرس‌های قدیمی این مقاله"


@admin.register(Article)
class ArticleAdmin(WritingAdmin):
    form = ArticleForm
    publish_fields = ("is_published", "published_at")
    list_display = ("title", "category", "state", "is_published", "seo_ready", "edited")
    list_editable = ("is_published",)
    list_filter = ("is_published", "category")
    list_select_related = ("category",)
    search_fields = ("title", "body", "slug")
    inlines = [OldAddressInline]
    fieldsets = (
        ("نوشته", {"fields": ("title", "summary", "body")}),
        ("عکس و ویدیوی بالای مقاله", {"fields": ("image", "image_alt", "video_url")}),
        ("جای مقاله در سایت", {"fields": ("category", "slug", "tags", "new_tags")}),
        ("در گوگل", SeoAdmin.seo_fields[1]),
        ("انتشار", {"fields": ("is_published", "published_at", "author")}),
    )

    quiet = TextDate.quiet | {"tags", "new_tags"}

    def get_fieldsets(self, request, obj=None):
        sets = super().get_fieldsets(request, obj)
        editing = self.has_change_permission(request, obj) if obj else self.has_add_permission(request)
        drop = set() if editing else {"tags", "new_tags"}
        if not request.user.has_perm("cms.add_tag"):
            drop.add("new_tags")
        return [(name, {**options, "fields": [f for f in options["fields"] if f not in drop]}) for name, options in sets]

    def save_related(self, request, form, formsets, change):
        if "tags" in form.cleaned_data:
            chosen = list(form.cleaned_data["tags"])
            if request.user.has_perm("cms.add_tag"):
                words = re.split(r"[,،]", form.cleaned_data.get("new_tags", ""))
                chosen += [tags.named(word) for word in words if word.strip()]
            tags.put(form.instance, {tag.pk: tag for tag in chosen}.values())
        super().save_related(request, form, formsets, change)

    def get_urls(self):
        view = self.admin_site.admin_view(require_POST(self.upload_image))
        return [path("upload-image/", view, name="upload_image"), *super().get_urls()]

    def upload_image(self, request):
        """Pictures dropped into the editor. They also appear in the library, for those who may add to it."""
        # Whoever writes some text may put a picture into it: all of a kind, or their own.
        if not any(rights.may_row(request.user, verb, model) for model in history.FIELDS for verb in ("add", "change")):
            raise PermissionDenied
        upload = request.FILES.get("file")
        if not upload:
            return JsonResponse({"error": "فایلی نرسید."}, status=400)
        try:
            name, content, _ = to_webp(upload, 1600)
        except ValidationError as error:
            return JsonResponse({"error": " ".join(error.messages)}, status=400)
        saved = default_storage.save("editor/" + name, ContentFile(content))
        if rights.may_row(request.user, "add", LibraryImage):
            LibraryImage.objects.create(image=saved, owner=request.user)
        return JsonResponse({"location": default_storage.url(saved)})


@admin.register(Page)
class PageAdmin(WritingAdmin):
    form = PageForm
    inlines = [LayoutInline]
    quiet_inlines = False  # the parts are part of the page
    list_display = ("title", "address", "state", "is_published", "order", "edited")
    list_editable = ("is_published", "order")
    publish_fields = ("is_published",)
    fieldsets = (
        ("نوشته", {"fields": ("title", "body")}),
        ("جای صفحه در سایت", {"fields": ("slug", "order")}),
        ("در گوگل", SeoAdmin.seo_fields[1]),
        ("انتشار", {"fields": ("is_published", "author")}),
    )

    @admin.display(description="آدرس صفحه", ordering="slug")
    def address(self, obj):
        return format_html('<span class="ui-ltr">{}</span>', Truncator(obj.get_absolute_url()).chars(60))


@admin.register(Category)
class CategoryAdmin(AddressAdmin, PersianNumbers, admin.ModelAdmin):
    form = CategoryForm
    fields = ("name", "slug", "seo_title", "seo_description", "order")
    list_display = ("name", "slug", "order")
    list_editable = ("order",)
    prepopulated_fields = {"slug": ("name",)}

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else self.prepopulated_fields
