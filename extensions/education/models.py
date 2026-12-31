"""Courses, their lessons, and who has them. The tables keep the names they had when these models belonged to the core: no row was moved."""
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse

from cms_core.api import Article, Picture, SeoFields


class Course(SeoFields):
    title = models.CharField("عنوان", max_length=160)
    slug = models.SlugField("آدرس", unique=True)
    summary = models.TextField("توضیح کوتاه")
    description = models.TextField("توضیح کامل", blank=True)
    image = Picture("تصویر", upload_to="courses/", blank=True, width_field="image_width", height_field="image_height")
    # Kept here so a page never has to open the file, and still works if the file is missing.
    image_width = models.PositiveIntegerField(null=True, editable=False)
    image_height = models.PositiveIntegerField(null=True, editable=False)
    audience = models.TextField("مناسب چه کسی است", blank=True, help_text="هر خط یک مورد")
    price = models.PositiveIntegerField("قیمت (تومان)", validators=[MinValueValidator(1000)])
    old_price = models.PositiveIntegerField("قیمت قبل از تخفیف (تومان)", null=True, blank=True)
    hours = models.PositiveSmallIntegerField("ساعت ویدیو", null=True, blank=True)
    lesson_count = models.PositiveSmallIntegerField("تعداد جلسه", null=True, blank=True)
    is_published = models.BooleanField("منتشر شده", default=False)
    is_featured = models.BooleanField("دورهٔ اصلی صفحهٔ اول", default=False)
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    updated_at = models.DateTimeField(auto_now=True)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", db_constraint=False,
                                verbose_name="مدرس")

    html_field = "description"
    revision_key = "academy.course"  # stored versions and preview links carry this name

    class Meta:
        db_table = "academy_course"
        permissions = [("teach_course", "Own courses: teach")]
        verbose_name = "دوره"
        verbose_name_plural = "دوره‌ها"
        ordering = ["order", "id"]

    def __str__(self):
        return self.title

    def clean(self):
        if self.old_price and self.price and self.old_price <= self.price:
            raise ValidationError({"old_price": "قیمت قبل از تخفیف باید از قیمت فعلی بیشتر باشد."})

    def get_absolute_url(self):
        return reverse("course", args=[self.slug])

    def has_videos(self):
        """Nobody should be able to pay for a course that has nothing to watch yet."""
        return any(lesson.video_path for lesson in Lesson.objects.filter(section__course=self))

    def is_open_to(self, user):
        """Has this person got the course? Staff who may see the lessons are let in by views.may_watch."""
        return user.is_authenticated and Enrollment.objects.filter(user=user, course=self).exists()


class Section(models.Model):
    course = models.ForeignKey(Course, models.CASCADE, related_name="sections", verbose_name="دوره")
    title = models.CharField("عنوان فصل", max_length=160)
    summary = models.TextField("خلاصه", blank=True)
    order = models.PositiveSmallIntegerField("ترتیب", default=0)

    class Meta:
        db_table = "academy_section"
        verbose_name = "فصل"
        verbose_name_plural = "فصل‌ها"
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.course} / {self.title}"


class Lesson(models.Model):
    section = models.ForeignKey(Section, models.CASCADE, related_name="lessons", verbose_name="فصل")
    title = models.CharField("عنوان درس", max_length=200)
    video = models.CharField(
        "فایل ویدیو", max_length=300, blank=True,
        help_text="مسیر فایل داخل پوشهٔ ویدیوها، مثل jame/01.mp4. فایل را با SFTP روی سرور بگذارید.",
    )
    minutes = models.PositiveSmallIntegerField("مدت (دقیقه)", null=True, blank=True)
    notes = models.TextField("توضیح و دستورها", blank=True)
    is_free = models.BooleanField("نمونهٔ رایگان", default=False)
    order = models.PositiveSmallIntegerField("ترتیب", default=0)

    class Meta:
        db_table = "academy_lesson"
        verbose_name = "درس"
        verbose_name_plural = "درس‌ها"
        ordering = ["section__order", "section_id", "order", "id"]

    def __str__(self):
        return self.title

    @property
    def video_path(self):
        """Absolute path of the video, or None when it is missing or outside the video folder."""
        if not self.video:
            return None
        root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
        path = (root / self.video).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None

    def clean(self):
        if self.video and not self.video_path:
            raise ValidationError({"video": "این فایل در پوشهٔ ویدیوها پیدا نشد."})

    def get_absolute_url(self):
        return reverse("lesson", args=[self.section.course.slug, self.pk])


class Enrollment(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="enrollments", verbose_name="کاربر")
    course = models.ForeignKey(Course, models.PROTECT, related_name="enrollments", verbose_name="دوره")
    created_at = models.DateTimeField("شروع دسترسی", auto_now_add=True)

    class Meta:
        db_table = "academy_enrollment"
        verbose_name = "دسترسی دانشجو"
        verbose_name_plural = "دسترسی دانشجوها"
        constraints = [models.UniqueConstraint(fields=["user", "course"], name="one_enrollment_per_course")]

    def __str__(self):
        return f"{self.user} / {self.course}"


class ArticleCourse(models.Model):
    """The course that is introduced under an article. Both links may point to nothing: an older version of the site,
    which may run on the same database, does not know this table and cannot clean it up."""

    article = models.OneToOneField(Article, models.CASCADE, primary_key=True, related_name="course_link", db_constraint=False, verbose_name="مقاله")
    course = models.ForeignKey(Course, models.CASCADE, related_name="article_links", db_constraint=False, verbose_name="دوره")

    class Meta:
        verbose_name = "دورهٔ مرتبط با مقاله"
        verbose_name_plural = "دوره‌های مرتبط با مقاله‌ها"

    def __str__(self):
        return f"{self.article} / {self.course}"
