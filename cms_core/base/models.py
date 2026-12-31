from django.conf import settings
import re

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

from cms_core import registry

from .html import clean_html, first_text
from .text import card_is_valid, clean_mobile, to_ascii_digits


mobile_validator = RegexValidator(r"^09\d{9}$", "شمارهٔ موبایل را مثل 09121234567 بنویس.")


https_only = RegexValidator(r"^https://[^\s]+\Z", "آدرس باید با https:// شروع شود.")
phone_number = RegexValidator(r"^(0\d{10}|\+[1-9]\d{7,14})\Z", "شماره را با ارقام بنویس، مثل 09121234567 یا با کد کشور +98…")


class Picture(models.ImageField):
    """Django opens the file to learn its size. A file missing from the disk must not break the page or the panel."""

    def update_dimension_fields(self, *args, **kwargs):
        try:
            super().update_dimension_fields(*args, **kwargs)
        except OSError:
            pass

    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, "django.db.models.ImageField", args, kwargs


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra):
        user = self.model(email=email.strip().lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        return self.create_user(email, password, is_staff=True, is_superuser=True, **extra)

    def get_by_natural_key(self, email):
        return self.get(email=email.strip().lower())


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField("ایمیل", unique=True)
    full_name = models.CharField("نام و نام خانوادگی", max_length=120)
    mobile = models.CharField("موبایل", max_length=11, unique=True, null=True, validators=[mobile_validator])
    is_active = models.BooleanField("فعال", default=True)
    is_staff = models.BooleanField("دسترسی به پنل", default=False)
    date_joined = models.DateTimeField("تاریخ عضویت", default=timezone.now)

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        verbose_name = "کاربر"
        verbose_name_plural = "کاربران"

    def __str__(self):
        return self.email

    def clean(self):
        self.email = self.email.strip().lower()
        self.mobile = clean_mobile(self.mobile) or None


class SeoFields(models.Model):
    """What Google shows, editable for everything that has its own address."""

    seo_title = models.CharField("عنوان سئو", max_length=70, blank=True, help_text="خالی یعنی همان عنوان")
    seo_description = models.CharField("توضیح متا", max_length=170, blank=True, help_text="خالی یعنی از خلاصه یا متن ساخته می‌شود")
    focus_keyword = models.CharField("کلمهٔ کلیدی اصلی", max_length=80, blank=True, help_text="فقط برای راهنمای سئو؛ در سایت دیده نمی‌شود")
    noindex = models.BooleanField("پنهان از گوگل", default=False)

    html_field = "body"

    class Meta:
        abstract = True

    @property
    def meta_title(self):
        return self.seo_title or self.title

    @property
    def meta_description(self):
        return self.seo_description or first_text(getattr(self, "summary", "") or re.sub(r"\{\w+\}", "", getattr(self, self.html_field)), 155)

    def final_html(self):
        """What visitors get: made from the blocks when the text has them, else the classic text, cleaned."""
        if getattr(self, "blocks", None) is not None:
            from cms_core import blocks

            return blocks.render(self.blocks)
        return clean_html(getattr(self, self.html_field))

    def save(self, *args, **kwargs):
        # Cleaned here, not in the form, so no path into the database can skip it.
        setattr(self, self.html_field, self.final_html())
        super().save(*args, **kwargs)


def free_address(value):
    if value in registry.RESERVED or value == settings.ADMIN_PATH:
        raise ValidationError("این آدرس برای خود سایت رزرو است.")


class Category(models.Model):
    name = models.CharField("نام", max_length=60, unique=True)
    slug = models.SlugField("آدرس", unique=True)
    seo_title = models.CharField("عنوان سئو", max_length=70, blank=True)
    seo_description = models.CharField("توضیح متا", max_length=170, blank=True)
    order = models.PositiveSmallIntegerField("ترتیب", default=0)

    @property
    def meta_title(self):
        from .seo import brand

        return f"{self.seo_title or 'آموزش ' + self.name} | {brand()}"

    @property
    def meta_description(self):
        return self.seo_description or f"مقاله‌ها و ویدیوهای رایگان دربارهٔ {self.name}."

    class Meta:
        verbose_name = "دستهٔ مقاله"
        verbose_name_plural = "دسته‌های مقاله"
        ordering = ["order", "id"]

    def __str__(self):
        return self.name


def owner(label, **more):
    """Whose row it is, for the rights that reach only one's own. No constraint in the database: the version before, which may run
    on the same database, knows neither the column nor what to do when the person is deleted."""
    return models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", db_constraint=False,
                             verbose_name=label, **more)


class Article(SeoFields):
    title = models.CharField("عنوان", max_length=160)
    slug = models.SlugField("آدرس", max_length=120, unique=True, validators=[free_address],
                            help_text="با حروف انگلیسی. اگر عوضش کنی، آدرس قبلی خودکار به آدرس تازه می‌رود.")
    category = models.ForeignKey(Category, models.PROTECT, related_name="articles", verbose_name="دسته")
    summary = models.TextField("خلاصه", blank=True)
    body = models.TextField("متن")
    blocks = models.JSONField("بلوک‌ها", null=True, blank=True, editable=False)  # NULL: the classic editor
    image = Picture("تصویر شاخص", upload_to="articles/", blank=True, width_field="image_width", height_field="image_height")
    # Kept here so a page never has to open the file, and still works if the file is missing.
    image_width = models.PositiveIntegerField(null=True, editable=False)
    image_height = models.PositiveIntegerField(null=True, editable=False)
    image_alt = models.CharField("متن جایگزین تصویر", max_length=150, blank=True)
    video_url = models.URLField("لینک ویدیوی آپارات", blank=True, validators=[
        RegexValidator(r"^https://www\.aparat\.com/v/[A-Za-z0-9]+/?$", "لینک باید مثل https://www.aparat.com/v/xxxx باشد.")])
    is_published = models.BooleanField("منتشر شده", default=False)
    published_at = models.DateTimeField("تاریخ انتشار", null=True, blank=True, help_text="خالی یعنی لحظهٔ انتشار؛ تاریخ آینده یعنی انتشار زمان‌بندی‌شده")
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)
    author = owner("نویسنده")

    class Meta:
        permissions = [("write_article", "Own articles: write"), ("publish_article", "Own articles: publish")]
        verbose_name = "مقاله"
        verbose_name_plural = "مقاله‌ها"
        ordering = ["-published_at", "-id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("article", args=[self.slug])

    @property
    def is_live(self):
        return self.is_published and self.published_at is not None and self.published_at <= timezone.now()

    @property
    def aparat_id(self):
        return self.video_url.rstrip("/").rsplit("/", 1)[-1] if self.video_url else ""

    def save(self, *args, **kwargs):
        if self.is_published and not self.published_at:
            self.published_at = timezone.now()
        before = Article.objects.filter(pk=self.pk).values_list("slug", flat=True).first() if self.pk else None
        super().save(*args, **kwargs)
        OldAddress.objects.filter(slug=self.slug).delete()
        if before and before != self.slug:
            OldAddress.objects.update_or_create(slug=before, defaults={"article": self})


class OldAddress(models.Model):
    slug = models.SlugField("آدرس قدیمی", max_length=120, unique=True)
    article = models.ForeignKey(Article, models.CASCADE, related_name="old_addresses", verbose_name="مقاله")

    class Meta:
        verbose_name = "آدرس قدیمی"
        verbose_name_plural = "آدرس‌های قدیمی"

    def __str__(self):
        return self.slug


class Page(SeoFields):
    title = models.CharField("عنوان", max_length=160)
    slug = models.SlugField("آدرس", unique=True, validators=[free_address])
    body = models.TextField("متن")
    blocks = models.JSONField("بلوک‌ها", null=True, blank=True, editable=False)
    is_published = models.BooleanField("منتشر شده", default=False)
    order = models.PositiveSmallIntegerField("ترتیب در پاورقی", default=0)
    updated_at = models.DateTimeField(auto_now=True)
    author = owner("نویسنده")

    class Meta:
        permissions = [("write_page", "Own pages: write"), ("publish_page", "Own pages: publish")]
        verbose_name = "صفحهٔ ثابت"
        verbose_name_plural = "صفحه‌های ثابت"
        ordering = ["order", "id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("article", args=[self.slug])


# ---------- texts of the home page

STAR = "کلمه‌هایی که بین دو ستاره باشند طلایی می‌شوند، مثل *کابل*"


class SiteSettings(models.Model):
    home_title = models.CharField("تیتر بزرگ صفحهٔ اول", max_length=90, help_text=STAR)
    home_subtitle = models.CharField("زیر تیتر", max_length=160)
    home_story = models.CharField("جملهٔ کلمه‌به‌کلمه", max_length=200, help_text=STAR)
    courses_title = models.CharField("تیتر بخش دوره‌ها", max_length=100)
    path_title = models.CharField("تیتر بخش سرفصل‌ها", max_length=100)
    path_subtitle = models.CharField("توضیح بخش سرفصل‌ها", max_length=160, blank=True)
    free_title = models.CharField("تیتر بخش رایگان", max_length=100)
    about_title = models.CharField("تیتر معرفی", max_length=100)
    about_text = models.TextField("متن معرفی", help_text="بین پاراگراف‌ها یک خط خالی بگذار")
    about_image = Picture("عکس شما", upload_to="site/", blank=True, width_field="about_image_width", height_field="about_image_height")
    about_image_width = models.PositiveIntegerField(null=True, editable=False)
    about_image_height = models.PositiveIntegerField(null=True, editable=False)
    faq_title = models.CharField("تیتر سؤال‌ها", max_length=100)
    final_title = models.CharField("تیتر صحنهٔ پایانی", max_length=60)
    final_text = models.CharField("متن صحنهٔ پایانی", max_length=160)

    home_seo_title = models.CharField("عنوان سئوی صفحهٔ اول", max_length=70)
    home_seo_description = models.CharField("توضیح متای صفحهٔ اول", max_length=170)
    courses_seo_title = models.CharField("عنوان سئوی صفحهٔ دوره‌ها", max_length=70, default="")
    courses_seo_description = models.CharField("توضیح متای صفحهٔ دوره‌ها", max_length=170, default="")
    blog_seo_title = models.CharField("عنوان سئوی صفحهٔ آموزش‌ها", max_length=70, default="")
    blog_seo_description = models.CharField("توضیح متای صفحهٔ آموزش‌ها", max_length=170, default="")

    card_number = models.CharField("شمارهٔ کارت", max_length=19, blank=True, help_text="۱۶ رقم. تا وقتی خالی است خرید بسته می‌ماند.")
    card_owner = models.CharField("به نام", max_length=100, blank=True)
    card_bank = models.CharField("بانک", max_length=60, blank=True)
    card_note = models.CharField("توضیح کنار کارت", max_length=250, blank=True)

    support_url = models.URLField("لینک پشتیبانی تلگرام")
    support_text = models.CharField("متن پشتیبانی دوره‌ها", max_length=120)
    telegram_url = models.URLField("کانال تلگرام", blank=True)
    youtube_url = models.URLField("یوتیوب", blank=True)
    instagram_url = models.URLField("اینستاگرام", blank=True)
    aparat_url = models.URLField("آپارات", blank=True)
    # Contact for service jobs, apart from the support of the courses. With a default in the database too: the version before must still write this row.
    service_telegram_url = models.URLField(
        "تلگرام برای سفارش خدمات", blank=True, default="", db_default="", validators=[https_only],
        help_text="مثل ⁦https://t.me/name⁩. خالی یعنی همان لینک پشتیبانی.")
    service_phone = models.CharField(
        "تلفن سفارش خدمات", max_length=16, blank=True, default="", db_default="", validators=[phone_number],
        help_text="مثل ⁦09121234567⁩. خالی یعنی شماره‌ای نشان داده نمی‌شود.")

    class Meta:
        verbose_name = "تنظیمات و متن‌های سایت"
        verbose_name_plural = "تنظیمات و متن‌های سایت"

    def __str__(self):
        return "تنظیمات سایت"

    @property
    def blog_seo(self):
        from .seo import blog_crumbs, site_description

        name, brand = blog_crumbs()[-1][0], blog_crumbs()[0][0]
        return {"meta_title": self.blog_seo_title or f"{name} | {brand}", "meta_description": self.blog_seo_description or site_description()}

    def clean(self):
        digits = "".join(c for c in to_ascii_digits(self.card_number) if c.isdigit())
        if self.card_number and not card_is_valid(digits):
            raise ValidationError({"card_number": "شمارهٔ کارت درست نیست. دوباره نگاهش کنید."})
        self.card_number = digits

    @classmethod
    def load(cls):
        """The one row. On a new site there is none until somebody saves the form; then an empty one, so that every page works."""
        return cls.objects.first() or cls()
