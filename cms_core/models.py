"""Settings and tools of the panel.

No foreign key here has a constraint in the database: if the site must go back to the version before `cms`, that version
does not know these tables, and it must still be able to delete a page or a user. So an id may point to nothing.
"""
import re
from urllib.parse import unquote

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

from cms_core.base.models import Picture, owner

from . import registry

# Browsers read "//host" and "/\host" as another site and drop line breaks, so none of these may pass as an inside address.
_CHAR = r"[^\s\\\x00-\x1f\x7f]"
_REST = _CHAR + "*"
_INSIDE = rf"/(?!/){_REST}"
_HTTPS = rf"https://[^\s\\/?#\x00-\x1f\x7f]+{_REST}"

menu_address = RegexValidator(rf"^(?:{_INSIDE}|#{_REST}|{_HTTPS}|(?:mailto|tel):{_CHAR}+)\Z",
                              "آدرس باید با / یا # یا https:// یا mailto: یا tel: شروع شود و فاصله نداشته باشد.")
redirect_target = RegexValidator(rf"^(?:{_INSIDE}|{_HTTPS})\Z", "مقصد باید با / یا https:// شروع شود و فاصله نداشته باشد.")
redirect_path = RegexValidator(r"^/(?!/)[^\\?#\x00-\x1f\x7f]*\Z", "فقط قسمت بعد از دامنه را بنویسید، مثل /old-page/ و بدون علامت سؤال.")
hex_colour = RegexValidator(r"^#[0-9a-fA-F]{6}\Z", "رنگ را مثل #f0bd4f بنویس.")


def colour(label, default):
    return models.CharField(label, max_length=7, default=default, validators=[hex_colour])


class Singleton(models.Model):
    """A table with one row."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """The stored row, or an unsaved one with the defaults."""
        return cls.objects.filter(pk=1).first() or cls()


class Theme(Singleton):
    class Font(models.TextChoices):
        RUBIK = "rubik", "روبیک"
        ALEXANDRIA = "alexandria", "الکساندریا"

    logo = Picture("لوگو", upload_to="site/", blank=True, width_field="logo_width", height_field="logo_height",
                   help_text="خالی یعنی نام سایت نوشته می‌شود")
    logo_width = models.PositiveIntegerField(null=True, editable=False)
    logo_height = models.PositiveIntegerField(null=True, editable=False)
    favicon = Picture("آیکن مرورگر", upload_to="site/", blank=True, help_text="مربع، دست‌کم ۱۸۰ در ۱۸۰")
    share_image = Picture("عکس اشتراک‌گذاری", upload_to="site/", blank=True, help_text="در تلگرام و شبکه‌ها دیده می‌شود؛ ۱۲۰۰ در ۶۳۰")
    # The defaults are the colours of static/css/site.css.
    ink = colour("رنگ تیره", "#0a101c")
    ink2 = colour("رنگ تیرهٔ دوم", "#131d31")
    paper = colour("رنگ زمینهٔ روشن", "#f7f3ea")
    gold = colour("طلایی", "#f0bd4f")
    orange = colour("نارنجی", "#ff7a1a")
    heading_font = models.CharField("قلم تیترها", max_length=12, choices=Font, default=Font.RUBIK)
    show_city = models.BooleanField("بخش شهر", default=True)
    show_path = models.BooleanField("بخش سرفصل‌ها", default=True)
    show_free = models.BooleanField("بخش آموزش رایگان", default=True)
    show_about = models.BooleanField("بخش معرفی", default=True)
    show_faq = models.BooleanField("سؤال‌های متداول", default=True)
    show_final = models.BooleanField("صحنهٔ پایانی", default=True)
    # With a default in the database too: the version before these columns must still be able to write this row.
    show_services = models.BooleanField("بخش خدمات", default=True, db_default=True)
    show_product = models.BooleanField("بخش محصول", default=True, db_default=True)
    custom_css = models.TextField("CSS دلخواه", blank=True)
    # Which theme shows the site: "" is the built-in look, "default" the neutral one, "name@version" an installed one.
    package = models.CharField("قالب", max_length=60, blank=True, default="", db_default="")
    package_before = models.CharField("قالب قبلی", max_length=60, blank=True, default="", db_default="")
    package_error = models.CharField("خطای قالب", max_length=300, blank=True, default="", db_default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = "ظاهر سایت"

    def __str__(self):
        return "ظاهر سایت"

    def clean(self):
        for name in ("ink", "ink2", "paper", "gold", "orange"):
            setattr(self, name, getattr(self, name).lower())


class ThemePackage(models.Model):
    """An installed theme: its files in the database, so that the site never needs a folder it can write to (and a backup holds them)."""

    slug = models.CharField("شناسه", max_length=32)
    version = models.CharField("نسخه", max_length=16)
    name = models.CharField("نام", max_length=80)
    files = models.JSONField("فایل‌ها", default=dict)  # {path: base64}
    installed_at = models.DateTimeField("زمان نصب", default=timezone.now)

    class Meta:
        verbose_name = "قالب نصب‌شده"
        verbose_name_plural = "قالب‌های نصب‌شده"
        constraints = [models.UniqueConstraint(fields=["slug", "version"], name="cms_themepackage_once")]

    def __str__(self):
        return f"{self.name} {self.version}"


class ThemeFile(models.Model):
    """One picture, font or stylesheet of an installed theme, so that sending it never reads the whole theme."""

    package = models.ForeignKey(ThemePackage, models.CASCADE, related_name="assets", verbose_name="قالب")
    path = models.CharField("مسیر", max_length=200)
    data = models.TextField("محتوا")  # base64

    class Meta:
        verbose_name = verbose_name_plural = "فایل قالب"
        constraints = [models.UniqueConstraint(fields=["package", "path"], name="cms_themefile_once")]

    def __str__(self):
        return self.path


class ThemeDraft(models.Model):
    """What the code editor has saved and not yet published: only the files that differ from the parent. Every saved draft passed
    all checks."""

    base = models.CharField("قالب اصلی", max_length=32, unique=True)  # "default" or the id of an installed theme
    files = models.JSONField("فایل‌ها", default=dict)  # {path: text}
    updated_at = models.DateTimeField("زمان ذخیره", auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = "پیش‌نویس قالب"

    def __str__(self):
        return self.base


class LookDraft(models.Model):
    """The visual editor: what is being tried, and what the look was before the last publish. One row."""

    draft = models.JSONField("پیش‌نویس", default=dict)
    before = models.JSONField("قبل از آخرین انتشار", default=dict)
    updated_at = models.DateTimeField("زمان ذخیره", auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = "پیش‌نویس ظاهر"

    def __str__(self):
        return "پیش‌نویس ظاهر"


class Text(models.Model):
    key = models.CharField("کلید", max_length=80, unique=True)
    value = models.TextField("متن", blank=True, help_text="خالی یعنی متن پیش‌فرض")

    class Meta:
        verbose_name = "متن"
        verbose_name_plural = "متن‌های سایت"
        ordering = ["key"]

    def __str__(self):
        from .texts import REGISTRY

        return REGISTRY[self.key][1] if self.key in REGISTRY else self.key

    def clean(self):
        from .texts import REGISTRY

        if self.key and self.key not in REGISTRY:
            raise ValidationError({"key": "چنین متنی در سایت نیست."})


class MenuItem(models.Model):
    class Place(models.TextChoices):
        HEADER = "header", "بالای سایت"
        DESKTOP = "desktop", "بالا، فقط کامپیوتر"
        MOBILE = "mobile", "بالا، فقط موبایل"
        FOOTER = "footer", "پایین سایت"

    class Kind(models.TextChoices):
        """The kinds of the core. Parts of the site register more (registry.menu_kind), so the column itself knows no list."""

        URL = "url", "آدرس دلخواه"
        PAGE = "page", "صفحهٔ ثابت"
        HOME = "home", "صفحهٔ اول"
        BLOG = "blog", "آموزش‌ها"
        SUPPORT = "support", "پشتیبانی تلگرام"
        TELEGRAM = "telegram", "کانال تلگرام"
        YOUTUBE = "youtube", "یوتیوب"
        INSTAGRAM = "instagram", "اینستاگرام"
        APARAT = "aparat", "آپارات"

    place = models.CharField("جا", max_length=10, choices=Place)
    title = models.CharField("نوشته", max_length=60, blank=True, help_text="خالی یعنی نام خودش")
    kind = models.CharField("به کجا می‌رود", max_length=10, default=Kind.PAGE)
    page = models.ForeignKey("academy.Page", models.SET_NULL, null=True, blank=True, db_constraint=False,
                             related_name="menu_items", verbose_name="صفحه", help_text="فقط برای «صفحهٔ ثابت»")
    url = models.CharField("آدرس", max_length=300, blank=True, validators=[menu_address], help_text="فقط برای «آدرس دلخواه»")
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    is_visible = models.BooleanField("نمایش", default=True)

    class Meta:
        verbose_name = "گزینهٔ منو"
        verbose_name_plural = "منوها"
        ordering = ["place", "order", "id"]

    def __str__(self):
        try:
            return self.label
        except ObjectDoesNotExist:  # the older version of the site deleted the page
            return self.kind_name

    def clean(self):
        errors = {}
        if self.kind == self.Kind.URL:
            if not self.url:
                errors["url"] = "آدرس را بنویسید."
            if not self.title:
                errors["title"] = "نوشتهٔ لینک را بنویسید."
        else:
            self.url = ""
        if self.kind not in self.Kind.values and self.kind not in registry.kinds():
            errors["kind"] = "چنین گزینه‌ای در این سایت نیست."
        if self.kind != self.Kind.PAGE:
            self.page = None
        elif not self.page_id:
            errors["page"] = "صفحه را انتخاب کن."
        if errors:
            raise ValidationError(errors)

    @property
    def kind_name(self):
        own = registry.kinds().get(self.kind)
        return own.title if own else self.Kind(self.kind).label if self.kind in self.Kind.values else self.kind

    @property
    def label(self):
        return self.title or (self.page.title if self.page else self.kind_name)

    @property
    def external(self):
        return self.href.startswith(("https://", "http://"))

    def address(self, state):
        """Where the link goes now, or "" when it must not be shown."""
        if self.kind == self.Kind.URL:
            return self.url
        if self.kind == self.Kind.PAGE:
            return self.page.get_absolute_url() if self.page and self.page.is_published else ""
        if own := registry.kinds().get(self.kind):
            return own.address(state)
        return getattr(state.site, f"{self.kind}_url", "")


class PageLayout(models.Model):
    """Ready-made parts around the text of a fixed page that offers something. A page without this row is a plain text.

    Lists are lines of text, so a page has one form, and its versions hold everything in one row (see landing.py).
    """

    class Kind(models.TextChoices):
        SERVICE = "service", "صفحهٔ یک خدمت"
        LIST = "list", "فهرست خدمات"
        PRODUCT = "product", "معرفی محصول"
        PROJECT = "project", "صفحهٔ یک پروژه"
        PROJECTS = "projects", "فهرست پروژه‌ها"

    page = models.OneToOneField("academy.Page", models.CASCADE, db_constraint=False, related_name="layout", verbose_name="صفحه")
    kind = models.CharField("نوع صفحه", max_length=10, choices=Kind, default=Kind.SERVICE)
    short_title = models.CharField("نام کوتاه", max_length=40)
    summary = models.TextField("معرفی کوتاه", max_length=500)
    teaser = models.CharField("جملهٔ فهرست", max_length=200, blank=True)
    art = models.CharField("شکل", max_length=20, blank=True)  # the site offers them, see landing.arts
    image = Picture("عکس", upload_to="pages/", blank=True, width_field="image_width", height_field="image_height")
    image_width = models.PositiveIntegerField(null=True, editable=False)
    image_height = models.PositiveIntegerField(null=True, editable=False)
    image_alt = models.CharField("توضیح عکس", max_length=150, blank=True)
    problems_title = models.CharField("تیتر مشکل‌ها", max_length=80, blank=True)
    problems = models.TextField("مشکل‌ها", blank=True)
    deliverables_title = models.CharField("تیتر کارها", max_length=80, blank=True)
    deliverables = models.TextField("کارها یا چیزهایی که تحویل می‌شود", blank=True)
    steps = models.TextField("مرحله‌ها", blank=True)
    questions = models.TextField("سؤال‌ها", blank=True)
    closing = models.TextField("متن پایان صفحه", max_length=600, blank=True)
    facts = models.TextField("مشخصات پروژه", max_length=600, blank=True, default="", db_default="")
    button_label = models.CharField("نوشتهٔ دکمه", max_length=30, blank=True)
    button_url = models.CharField("آدرس دکمه", max_length=300, blank=True, validators=[menu_address])
    related = models.JSONField("مطلب‌های مرتبط", default=list, blank=True)  # ["article-5", "course-1"]: a new address changes nothing
    order = models.PositiveSmallIntegerField("ترتیب", default=0)

    class Meta:
        verbose_name = "بخش‌های آماده"
        verbose_name_plural = "بخش‌های آماده (برای صفحهٔ خدمت یا محصول)"
        ordering = ["order", "id"]
        default_permissions = ()  # it is a part of the page: the rights of the page decide

    def __str__(self):
        return self.short_title

    @staticmethod
    def _lines(text):
        return [line.strip() for line in text.splitlines() if line.strip()]

    def _points(self, text):
        """«عنوان: توضیح | آدرس» in each line, only the first piece is needed -> [{"title", "text", "url"}]"""
        points = []
        for line in self._lines(text):
            words, _, url = line.rpartition("|") if "|" in line else (line, "", "")
            title, _, more = words.partition(":")
            points.append({"title": title.strip(), "text": more.strip(), "url": url.strip()})
        return points

    @property
    def problem_list(self):
        return self._points(self.problems)

    @property
    def deliverable_list(self):
        return self._points(self.deliverables)

    @property
    def fact_list(self):
        return self._points(self.facts)

    @property
    def step_list(self):
        return self._points(self.steps)

    @property
    def faq(self):
        """Blocks with an empty line between them; the first line of a block is the question -> [(question, answer)]"""
        blocks = [self._lines(block) for block in re.split(r"\n\s*\n", self.questions.replace("\r\n", "\n"))]
        return [(block[0], "\n".join(block[1:])) for block in blocks if len(block) > 1]


class Services(Singleton):
    """The two secrets hold the output of cms.crypto.encrypt. They are not editable, so no form can show them by accident."""

    sms_enabled = models.BooleanField("پیامک روشن است", default=False)
    kavenegar_key = models.TextField("کلید کاوه‌نگار", blank=True, editable=False)
    kavenegar_template = models.CharField("نام الگوی کاوه‌نگار", max_length=60, blank=True)
    telegram_enabled = models.BooleanField("خبر رسید تازه در تلگرام", default=False)
    telegram_token = models.TextField("توکن ربات تلگرام", blank=True, editable=False)
    telegram_chat = models.CharField("شناسهٔ گفتگو", max_length=64, blank=True)
    maintenance = models.BooleanField("سایت موقتاً بسته است", default=False)
    maintenance_text = models.CharField("متن صفحهٔ بسته بودن سایت", max_length=300, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = "پیامک، تلگرام و حالت تعمیر"

    def __str__(self):
        return "پیامک، تلگرام و حالت تعمیر"


class Reach(Singleton):
    """How the site is found and measured: only names and codes, never HTML or script. All of it is public, nothing here is a secret."""

    class Training(models.TextChoices):
        SILENT = "", "چیزی گفته نشود"
        YES = "yes", "آزاد است"
        NO = "no", "مجاز نیست"

    google_code = models.CharField("کد تأیید گوگل", max_length=100, blank=True)
    bing_code = models.CharField("کد تأیید بینگ", max_length=40, blank=True)
    yandex_code = models.CharField("کد تأیید یاندکس", max_length=40, blank=True)
    ga4_id = models.CharField("شناسهٔ Google Analytics", max_length=20, blank=True)
    gtm_id = models.CharField("شناسهٔ Tag Manager", max_length=20, blank=True)
    clarity_id = models.CharField("شناسهٔ Clarity", max_length=20, blank=True)
    training = models.CharField("آموزش مدل‌های هوش مصنوعی", max_length=3, blank=True, choices=Training, default=Training.SILENT)
    indexnow = models.BooleanField("خبر دادن به موتورهای جست‌وجو", default=False)
    indexnow_key = models.CharField(max_length=32, blank=True, editable=False)

    class Meta:
        verbose_name = verbose_name_plural = "گوگل، آمار و هوش مصنوعی"

    def __str__(self):
        return "گوگل، آمار و هوش مصنوعی"


class Revision(models.Model):
    """An earlier version of something. With deleted=True it is the recycle bin: the real row is gone."""

    model = models.CharField("نوع", max_length=60)  # "academy.article"
    object_id = models.CharField("شناسه", max_length=40)
    title = models.CharField("عنوان", max_length=200)
    data = models.JSONField("محتوا", encoder=DjangoJSONEncoder)
    extra = models.JSONField("وابسته‌ها", default=dict, blank=True, encoder=DjangoJSONEncoder)
    deleted = models.BooleanField("پاک شده", default=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, db_constraint=False,
                             related_name="+", verbose_name="چه کسی")
    created_at = models.DateTimeField("زمان", default=timezone.now)

    class Meta:
        verbose_name = "نسخهٔ قبلی"
        verbose_name_plural = "نسخه‌های قبلی و سطل زباله"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["model", "object_id", "-created_at"], name="cms_revision_of"),
            models.Index(fields=["deleted", "-created_at"], name="cms_revision_bin"),
        ]

    def __str__(self):
        return self.title


class LibraryImage(models.Model):
    image = Picture("عکس", upload_to="library/", width_field="width", height_field="height")
    width = models.PositiveIntegerField(null=True, editable=False)
    height = models.PositiveIntegerField(null=True, editable=False)
    title = models.CharField("نام", max_length=150, blank=True)
    created_at = models.DateTimeField("زمان", auto_now_add=True)
    owner = owner("بارگذار")

    class Meta:
        permissions = [("own_libraryimage", "Own pictures")]
        verbose_name = "عکس"
        verbose_name_plural = "کتابخانهٔ عکس"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title or self.image.name


class Redirect(models.Model):
    # Decoded, the way request.path gives it.
    path = models.CharField("آدرس قدیمی", max_length=500, unique=True, validators=[redirect_path], help_text="مثل /old-page/")
    target = models.CharField("مقصد", max_length=500, validators=[redirect_target], help_text="مثل /new-page/ یا https://...")
    is_active = models.BooleanField("فعال", default=True)
    hits = models.PositiveIntegerField("تعداد استفاده", default=0, editable=False)

    class Meta:
        verbose_name = "انتقال آدرس"
        verbose_name_plural = "انتقال آدرس‌ها"
        ordering = ["path"]

    def __str__(self):
        return self.path

    def clean(self):
        self.path = unquote(self.path)
        try:
            redirect_path(self.path)
        except ValidationError as error:
            raise ValidationError({"path": error})
        if unquote(re.split(r"[?#]", self.target)[0]) == self.path:
            raise ValidationError({"target": "مقصد همان آدرس قدیمی است."})


class Missing(models.Model):
    path = models.CharField("آدرس", max_length=500, unique=True)
    hits = models.PositiveIntegerField("تعداد", default=1)
    last_seen = models.DateTimeField("آخرین بار", default=timezone.now, db_index=True)

    class Meta:
        verbose_name = "صفحهٔ پیدا نشده"
        verbose_name_plural = "صفحه‌های پیدا نشده"
        ordering = ["-last_seen"]

    def __str__(self):
        return self.path


class StaffDevice(models.Model):
    """The phone app of one staff member for the second step of the login."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, models.CASCADE, db_constraint=False, related_name="staff_device",
                                verbose_name="کاربر")
    secret = models.TextField(editable=False)  # cms.crypto.encrypt
    confirmed = models.BooleanField("فعال", default=False)
    last_step = models.BigIntegerField(default=0, editable=False)  # a code is good for one use
    backup_codes = models.JSONField(default=list, blank=True, editable=False)  # digests only

    class Meta:
        verbose_name = "ورود دومرحله‌ای"
        verbose_name_plural = "ورودهای دومرحله‌ای"
        # For the staff roles. They live here only because a permission needs some model.
        permissions = [
            ("view_order_money", "دیدن مبلغ و رسید سفارش‌ها"),
            ("export_orders", "خروجی مالی سفارش‌ها"),
            ("export_users", "خروجی اطلاعات کاربران"),
        ]

    def __str__(self):
        return str(self.user)


class Invitation(models.Model):
    """A link that makes one account of a colleague, once. Only the digest of the link is kept. See invitations.py."""

    email = models.EmailField("ایمیل")
    full_name = models.CharField("نام و نام خانوادگی", max_length=120)
    roles = models.JSONField("نقش‌ها", default=list)  # keys of auth.Group
    digest = models.CharField(max_length=64, unique=True, editable=False)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+", db_constraint=False,
                                   verbose_name="دعوت‌کننده")
    created_at = models.DateTimeField("ساخته شد", default=timezone.now)
    expires_at = models.DateTimeField("تا چه زمانی")
    used_at = models.DateTimeField("استفاده شد", null=True, blank=True)

    class Meta:
        verbose_name = "دعوت همکار"
        verbose_name_plural = "دعوت همکاران"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.email


class TwoStepRule(models.Model):
    """For whom the second step of the login is not a choice. A row means: required."""

    role = models.PositiveIntegerField(unique=True)  # the key of an auth.Group; SUPERUSERS for the superusers
    SUPERUSERS = 0

    class Meta:
        verbose_name = "قانون ورود دومرحله‌ای"
        verbose_name_plural = "قانون‌های ورود دومرحله‌ای"

    def __str__(self):
        return str(self.role)


class Tag(models.Model):
    """A word that joins articles across categories. Its address stays as it was made."""

    name = models.CharField("نام", max_length=40, unique=True)
    slug = models.SlugField("آدرس", max_length=60, unique=True, allow_unicode=True)

    class Meta:
        verbose_name = "برچسب"
        verbose_name_plural = "برچسب‌ها"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("blog_tag", args=[self.slug])


class ArticleTag(models.Model):
    article = models.ForeignKey("academy.Article", models.CASCADE, db_constraint=False, related_name="tag_links")
    tag = models.ForeignKey(Tag, models.CASCADE, db_constraint=False, related_name="links")

    class Meta:
        default_permissions = ()  # part of the article
        constraints = [models.UniqueConstraint(fields=["article", "tag"], name="cms_article_tag_once")]


class ContactForm(Singleton):
    """The ready-made form of /contact-form/. Off until the owner turns it on."""

    enabled = models.BooleanField("فرم تماس روشن است", default=False)
    intro = models.CharField("جملهٔ بالای فرم", max_length=300, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = "تنظیم فرم تماس"

    def __str__(self):
        return "تنظیم فرم تماس"


class Message(models.Model):
    """What a visitor wrote in the contact form. About a person: see own.personal()."""

    class Status(models.TextChoices):
        NEW = "new", "تازه"
        OPEN = "open", "در حال پیگیری"
        DONE = "done", "انجام شد"

    created_at = models.DateTimeField("زمان", default=timezone.now)
    name = models.CharField("نام", max_length=80)
    contact = models.CharField("موبایل یا ایمیل", max_length=120)
    subject = models.CharField("موضوع", max_length=120)
    body = models.TextField("متن پیام", max_length=3000)
    status = models.CharField("وضعیت", max_length=8, choices=Status, default=Status.NEW)
    note = models.TextField("یادداشت داخلی", blank=True, max_length=2000)

    class Meta:
        verbose_name = "پیام فرم تماس"
        verbose_name_plural = "پیام‌های فرم تماس"
        ordering = ["-created_at", "-id"]

    def __str__(self):  # no name or phone: this goes into the log
        return f"پیام شمارهٔ {self.pk}"


class Extension(models.Model):
    """The switch of an installed extension. Which code there is, is not in the database (cms_core/ext/runtime.py): this can only close."""

    ident = models.CharField("شناسه", max_length=31, unique=True)
    on = models.BooleanField("روشن", default=False, db_default=False)
    last_error = models.CharField("آخرین خطا", max_length=300, blank=True, default="", db_default="")

    class Meta:
        verbose_name = "افزونه"
        verbose_name_plural = "افزونه‌ها"
        default_permissions = ()

    def __str__(self):
        return self.ident
