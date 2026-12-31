from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.urls import path
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from cms_core.api import may
from cms_core.api.panel import Exportable, fa, may_open, moment, panel_address, record, toman
from cms_core.api.panel import when_in_list as when
from education.api import Course, Enrollment

from . import orders
from .models import Coupon, Order, Refund

User = get_user_model()

# Shown only with the right to see money. The reason is free text and may name an amount.
MONEY = ("price", "coupon", "tracking", "payer_card", "reject_reason", "money_back_reason")


def link(model, pk, text):
    return format_html('<a href="{}">{}</a>', panel_address(model, "change", pk), text)


def regret(request, order):
    """What to do after a payment was approved by mistake."""
    if not may(request.user, "delete", Enrollment):
        return "اشتباه شد؟ از مدیر بخواهید دسترسی این شخص را در «دوره‌های باز هر دانشجو» بردارد."
    address = f"{panel_address(Enrollment, 'changelist')}?{urlencode({'q': order.user.email})}"
    return format_html('اشتباه شد؟ دسترسی را از «<a href="{}">دوره‌های باز هر دانشجو</a>» بردارید.', address)


class Refunded(admin.SimpleListFilter):
    """Not shown as long as no money ever went back."""

    title, parameter_name = "بازگشت وجه", "refunded"

    def lookups(self, request, model_admin):
        return [("yes", "پول برگشته"), ("no", "پول برنگشته")] if Refund.objects.exists() else []

    def queryset(self, request, queryset):
        return queryset.filter(refund__isnull=self.value() == "no") if self.value() in ("yes", "no") else queryset


@admin.register(Order)
class OrderAdmin(Exportable, admin.ModelAdmin):
    """A financial record: the only things to do with an order are to approve or reject it."""

    list_display = ("buyer", "course", "price", "tracking", "payer_card", "state", "sent")
    list_filter = ("status", Refunded, "course")
    search_fields = ("user__email", "user__full_name", "user__mobile", "tracking")
    ordering = ("-submitted_at", "-created_at")
    list_select_related = ("user", "course", "coupon", "reviewed_by", "refund__staff")
    change_form_template = "panel/order.html"
    # A name ending in _link is shown to those who may open what it leads to; the others get the plain one.
    fields = readonly_fields = ("buyer_link", "contact", "course_link", "price", "coupon", "state", "tracking", "payer_card", "made",
              "sent", "decided", "decided_by", "reject_reason")
    refund_fields = ("money_back", "money_back_reason")  # only for an order whose money went back
    export_name, export_right = "orders", "cms.export_orders"
    export_titles = ("شماره", "خریدار", "ایمیل", "موبایل", "دوره", "مبلغ (تومان)", "کد تخفیف", "وضعیت", "کد پیگیری",
                     "۴ رقم آخر کارت", "ثبت", "ارسال رسید", "بررسی", "بررسی‌کننده", "دلیل رد", "بازگشت وجه", "دلیل بازگشت وجه")

    @staticmethod
    def sees_money(request):
        return may(request.user, "cms.view_order_money")

    def visible(self, request, names):
        return names if self.sees_money(request) else tuple(name for name in names if name not in MONEY)

    def get_list_display(self, request):
        return self.visible(request, self.list_display)

    def get_fields(self, request, obj=None):
        plain = {}
        if not may_open(request, User):
            plain["buyer_link"] = "buyer"
        if not may_open(request, Course):
            plain["course_link"] = "course_name"
        return tuple(plain.get(name, name) for name in self.visible(request, (*self.fields, *(self.refund_fields if obj and obj.is_refunded else ()))))

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj)

    def get_search_fields(self, request):
        return self.visible(request, self.search_fields)

    def lookup_allowed(self, lookup, value, request=None):
        # Django lets everybody filter by any column of the table: ?amount__gte=1000 would tell the amount step by step.
        open_ones = ("id", "pk", "status", "course", "created_at", "submitted_at", "reviewed_at")
        return (self.sees_money(request) or lookup.split("__")[0] in open_ones) and super().lookup_allowed(lookup, value, request)

    @admin.display(description="خریدار", ordering="user__full_name")
    def buyer(self, obj):
        return obj.user.full_name

    @admin.display(description="خریدار")
    def buyer_link(self, obj):
        return link(User, obj.user_id, obj.user.full_name)

    @admin.display(description="دوره")
    def course_link(self, obj):
        return link(Course, obj.course_id, obj.course)

    @admin.display(description="دوره")
    def course_name(self, obj):
        return obj.course.title

    @admin.display(description="ثبت", ordering="created_at")
    def made(self, obj):
        return when(obj.created_at)

    @admin.display(description="ارسال رسید", ordering="submitted_at")
    def sent(self, obj):
        return when(obj.submitted_at)

    @admin.display(description="بررسی", ordering="reviewed_at")
    def decided(self, obj):
        return when(obj.reviewed_at)

    @admin.display(description="بررسی‌کننده")
    def decided_by(self, obj):
        return obj.reviewed_by.full_name if obj.reviewed_by else "-"

    @admin.display(description="تماس")
    def contact(self, obj):
        return f"{obj.user.email} | {obj.user.mobile or 'بدون موبایل'}"

    @admin.display(description="مبلغ", ordering="amount")
    def price(self, obj):
        return f"{toman(obj.amount)} تومان"

    @admin.display(description="وضعیت", ordering="status")
    def state(self, obj):
        return format_html('<span class="pill {}">{}</span>', obj.state, obj.state_name)

    @admin.display(description="بازگشت وجه")
    def money_back(self, obj):
        return format_html("{}، {}", when(obj.refund.refunded_at), obj.refund.staff.full_name if obj.refund.staff else "-")

    @admin.display(description="دلیل بازگشت وجه")
    def money_back_reason(self, obj):
        return obj.refund.reason or "-"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def may_review(self, request, order):
        own = order and order.user_id == request.user.pk  # see orders.refuse_own
        return request.user.is_superuser or (may(request.user, "change", Order) and not own)

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<uuid:pk>/review/", wrap(require_POST(self.review)), name="order_review"),
            path("<uuid:pk>/refund/", wrap(require_POST(self.refund)), name="order_refund"),
            path("<uuid:pk>/receipt/", wrap(self.receipt), name="order_receipt"),
            *super().get_urls(),
        ]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        order = self.get_object(request, object_id) if object_id else None
        return super().changeform_view(request, object_id, form_url, {
            **(extra_context or {}), "may_review": self.may_review(request, order), "sees_money": self.sees_money(request),
            "subtitle": order and f"{order.user.full_name} ({order.user.email})، {order.course}", "regret": order and regret(request, order),
            "last_day": order and order.state == Order.Status.PAID and orders.last_day(order.reviewed_at or order.created_at),
        })

    def refund(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if not self.may_review(request, order):
            raise PermissionDenied
        if not order:
            raise Http404
        if orders.refund(pk, request.user, request.POST.get("reason", "").strip()):
            record(request, order, "بازگشت وجه را ثبت کرد." + (" (سفارش خودش)" if order.user_id == request.user.pk else ""))
            is_open = Enrollment.objects.filter(user=order.user_id, course=order.course_id).exists()
            messages.success(request, "بازگشت وجه ثبت شد. " + (
                "دوره برای این شخص باز ماند، چون یک بار دیگر هم آن را خریده است." if is_open else "دوره برای این شخص بسته شد."))
        else:
            messages.warning(request, "ثبت نشد: یا پول این سفارش قبلاً برگشته، یا پرداختش هنوز تأیید نشده است.")
        return HttpResponseRedirect(panel_address(Order, "change", pk))

    def review(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if not self.may_review(request, order):
            raise PermissionDenied
        if not order:
            raise Http404
        own = " (سفارش خودش)" if order.user_id == request.user.pk else ""
        if "approve" in request.POST:
            done, text = orders.approve(pk, request.user), "پرداخت تأیید شد و دوره برای خریدار باز شد."
        else:
            reason = request.POST.get("reason", "").strip()
            if not reason:
                messages.error(request, "دلیل رد را بنویسید تا خریدار بداند چه کند.")
                return HttpResponseRedirect(panel_address(Order, "change", pk))
            done, text = orders.reject(pk, request.user, reason), "سفارش رد شد و دلیلش به خریدار نشان داده می‌شود."
        if done and "approve" in request.POST:
            text = format_html("{} {}", text, regret(request, order))
        if done:
            record(request, order, ("پرداخت را تأیید کرد." if "approve" in request.POST else "پرداخت را رد کرد.") + own)
        messages.add_message(request, messages.SUCCESS if done else messages.WARNING,
                             text if done else "این سفارش قبلاً بررسی شده بود.")
        return HttpResponseRedirect(panel_address(Order, "changelist") + "?status__exact=review")

    def receipt(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if not (self.has_view_permission(request, order) and self.sees_money(request)):
            raise PermissionDenied
        file = settings.RECEIPT_ROOT / order.receipt if order and order.receipt else None
        if not file or not file.is_file():
            raise Http404
        return FileResponse(open(file, "rb"), content_type="image/webp", headers={"Cache-Control": "private, no-store"})

    def export_row(self, order):
        return (order.pk, order.user.full_name, order.user.email, order.user.mobile, order.course.title, order.amount, order.coupon,
                order.state_name, order.tracking, order.payer_card, moment(order.created_at), moment(order.submitted_at),
                moment(order.reviewed_at), order.reviewed_by and order.reviewed_by.full_name, order.reject_reason,
                *((moment(order.refund.refunded_at), order.refund.reason) if order.is_refunded else ("", "")))


class CouponForm(forms.ModelForm):
    ceiling = None  # (percent, uses, days), set for somebody who does not set prices

    def _post_clean(self):
        super()._post_clean()  # the instance now holds what was typed
        for field, text in (self.ceiling and self.instance.beyond(*self.ceiling) or {}).items():
            self.add_error(field if field in self.fields else None, text)


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    form = CouponForm
    list_display = ("code", "percent", "course", "used", "max_uses", "expires_at", "is_active")
    list_editable = ("is_active",)

    @staticmethod
    def ceiling(request):
        """(percent, uses, days) for this person, or None: whoever sets prices needs no ceiling."""
        if may(request.user, "change", Course):
            return None
        return settings.STAFF_COUPON_MAX, settings.STAFF_COUPON_MAX_USES, settings.STAFF_COUPON_MAX_DAYS

    def within(self, request, obj):
        ceiling = self.ceiling(request)
        return not (obj and ceiling and obj.beyond(*ceiling))

    def has_change_permission(self, request, obj=None):
        # A larger coupon is not theirs: not to raise, and also not to switch on again or to extend.
        return self.within(request, obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self.within(request, obj) and super().has_delete_permission(request, obj)

    def get_changelist_instance(self, request):
        changelist = super().get_changelist_instance(request)
        if self.ceiling(request):
            changelist.list_editable = ()  # Django asks for the right there without looking at the row
        return changelist

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        return type(form.__name__, (form,), {"__module__": form.__module__, "ceiling": self.ceiling(request)})

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        ceiling = self.ceiling(request)
        if db_field.name == "percent" and ceiling:
            field.help_text = f"حداکثر {fa(ceiling[0])} درصد"
        return field

    @admin.display(description="استفاده شده")
    def used(self, obj):
        return obj.used
