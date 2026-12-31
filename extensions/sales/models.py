"""Selling courses by transfer from card to card. The tables keep the names they had when these models belonged to the core: no row was moved."""
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from education.api import Course


class Coupon(models.Model):
    code = models.CharField("کد", max_length=30, unique=True, validators=[RegexValidator(r"^[A-Za-z0-9_-]+$", "فقط حرف انگلیسی، عدد، - و _")])
    percent = models.PositiveSmallIntegerField("درصد تخفیف", validators=[MinValueValidator(1), MaxValueValidator(90)])
    course = models.ForeignKey(Course, models.CASCADE, null=True, blank=True, verbose_name="فقط برای دورهٔ", help_text="خالی یعنی همهٔ دوره‌ها")
    max_uses = models.PositiveIntegerField("سقف استفاده", null=True, blank=True, help_text="خالی یعنی بدون سقف")
    expires_at = models.DateTimeField("پایان اعتبار", null=True, blank=True)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        db_table = "academy_coupon"
        verbose_name = "کد تخفیف"
        verbose_name_plural = "کدهای تخفیف"

    def __str__(self):
        return self.code

    def clean(self):
        self.code = self.code.strip().upper()

    @property
    def used(self):
        return self.orders.filter(status__in=[Order.Status.REVIEW, Order.Status.PAID]).count()

    def beyond(self, percent, uses=0, days=0):
        """What goes past the ceiling of somebody who does not set prices: {field: why}. 0 for uses or days means no ceiling.

        Every way of making or changing a coupon asks here, and so does switching one off or deleting it.
        """
        found = {}
        if self.percent and self.percent > percent:
            found["percent"] = f"با نقش شما تخفیف حداکثر {percent} درصد است."
        if uses and (self.max_uses is None or self.max_uses > uses):
            found["max_uses"] = f"با نقش شما سقف استفاده لازم است و حداکثر {uses} بار است."
        if days and (self.expires_at is None or self.expires_at > timezone.now() + timedelta(days=days)):
            found["expires_at"] = f"با نقش شما پایان اعتبار لازم است و حداکثر {days} روز دیگر است."
        return found

    def problem_for(self, course):
        """Why this code cannot be used for a course, or an empty string."""
        if not self.is_active or (self.expires_at and self.expires_at <= timezone.now()):
            return "این کد دیگر معتبر نیست."
        if self.course_id and self.course_id != course.pk:
            return "این کد برای این دوره نیست."
        if self.max_uses is not None and self.used >= self.max_uses:
            return "ظرفیت این کد پر شده است."
        return ""


class Order(models.Model):
    """A card-to-card purchase: the buyer sends the money and a receipt, the owner confirms it."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار واریز"
        REVIEW = "review", "در انتظار تأیید شما"
        PAID = "paid", "تأیید شده"
        REJECTED = "rejected", "رد شده"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="orders", verbose_name="کاربر")
    course = models.ForeignKey(Course, models.PROTECT, related_name="orders", verbose_name="دوره")
    coupon = models.ForeignKey(Coupon, models.SET_NULL, null=True, blank=True, related_name="orders", verbose_name="کد تخفیف")
    amount = models.PositiveIntegerField("مبلغ (تومان)")
    status = models.CharField("وضعیت", max_length=10, choices=Status, default=Status.PENDING)
    tracking = models.CharField("کد پیگیری واریز", max_length=40, blank=True)
    payer_card = models.CharField("۴ رقم آخر کارت واریزکننده", max_length=4, blank=True)
    receipt = models.CharField("تصویر رسید", max_length=100, blank=True)
    reject_reason = models.CharField("دلیل رد", max_length=300, blank=True)
    created_at = models.DateTimeField("ثبت", auto_now_add=True)
    submitted_at = models.DateTimeField("ارسال رسید", null=True, blank=True)
    reviewed_at = models.DateTimeField("بررسی", null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="بررسی‌کننده")

    class Meta:
        db_table = "academy_order"
        verbose_name = "سفارش"
        verbose_name_plural = "سفارش‌ها"
        ordering = ["-created_at"]
        constraints = [
            # Two clicks, or two tabs, must not leave the buyer with two payable orders for one course.
            models.UniqueConstraint(fields=["user", "course"], condition=~models.Q(status="paid"), name="one_open_order"),
            # The same bank transfer cannot buy two things.
            models.UniqueConstraint(fields=["tracking"], condition=models.Q(status__in=["review", "paid"]), name="one_order_per_transfer"),
        ]

    def __str__(self):
        return f"{self.user} / {self.course}"

    @property
    def is_refunded(self):
        return hasattr(self, "refund")

    @property
    def state(self):
        """What to ask instead of `status`, which stays "paid" for ever once the money has arrived."""
        return "refunded" if self.is_refunded else self.status

    @property
    def state_name(self):
        return "پول برگشته" if self.is_refunded else self.get_status_display()

    @property
    def can_submit(self):
        return self.status in (self.Status.PENDING, self.Status.REJECTED)

    @property
    def rial(self):
        return self.amount * 10

    def reprice(self):
        """Follow today's price until the buyer has sent the money."""
        if self.coupon and self.coupon.problem_for(self.course):
            self.coupon = None
        percent = self.coupon.percent if self.coupon else 0
        self.amount = self.course.price * (100 - percent) // 100


class Refund(models.Model):
    """The money of a paid order went back to the buyer. The order itself never changes: it says what was paid.

    No constraints in the database: an older version of the site, which may run on the same database, does not know this table.
    """

    order = models.OneToOneField(Order, models.PROTECT, related_name="refund", db_constraint=False, verbose_name="سفارش")
    amount = models.PositiveIntegerField("مبلغ (تومان)")
    reason = models.CharField("دلیل", max_length=300, blank=True)
    refunded_at = models.DateTimeField("ثبت", default=timezone.now)
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+", db_constraint=False,
                              verbose_name="ثبت‌کننده")

    class Meta:
        verbose_name = "بازگشت وجه"
        verbose_name_plural = "بازگشت‌های وجه"

    def __str__(self):
        return str(self.order)
