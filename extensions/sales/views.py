"""Buying, card to card."""
import logging

from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from cms_core.api import settings, throttle
from education.api import Course, may_watch

from .forms import CouponForm, ReceiptForm
from .models import Coupon, Order
from .signals import receipt_submitted, send_after_commit

log = logging.getLogger("sales")


def on_sale(course):
    return bool(settings().card_number) and course.has_videos()


def account_payments(request):
    return {"orders": request.user.orders.select_related("course", "refund")[:20]}


@login_required
@require_POST
def buy(request, slug):
    course = get_object_or_404(Course, slug=slug, is_published=True)
    if may_watch(request, course):
        return redirect("learn", slug)
    if not on_sale(course):
        messages.error(request, "ثبت‌نام این دوره هنوز باز نشده است. برای خبر گرفتن در تلگرام پیام بده.")
        return redirect(course)
    order = request.user.orders.exclude(status=Order.Status.PAID).filter(course=course).first()
    if not order:
        try:
            with transaction.atomic():
                order = Order.objects.create(user=request.user, course=course, amount=course.price)
        except IntegrityError:  # a second click arrived at the same moment
            order = request.user.orders.exclude(status=Order.Status.PAID).get(course=course)
    return redirect("order", order.pk)


@login_required
@never_cache
def order_page(request, pk):
    order = get_object_or_404(Order.objects.select_related("course", "coupon", "refund"), pk=pk, user=request.user)
    coupon_form, form, status = CouponForm(), ReceiptForm(), 200
    if order.can_submit:
        old = (order.amount, order.coupon_id)
        order.reprice()
        if request.method == "GET" and (order.amount, order.coupon_id) != old:
            save_price(order)
        if "coupon" in request.POST:
            coupon_form = CouponForm(request.POST)
            if coupon_form.is_valid() and apply_coupon(request, order, coupon_form):
                return redirect("order", order.pk)
        elif request.method == "POST" and not throttle.take(20, "receipt", str(request.user.pk)):
            form = ReceiptForm(request.POST)  # without the picture: opening it is what costs so much
            form.add_error(None, "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن.")
            status = 429
        elif request.method == "POST":
            form = ReceiptForm(request.POST, request.FILES)
            # The buyer sent what the page showed. If the price moved since, show the new one first.
            if request.POST.get("amount") != str(old[0]) or order.amount != old[0]:
                messages.error(request, "مبلغ سفارش عوض شده است. مبلغ تازه را ببین و دوباره بفرست.")
                save_price(order)
                return redirect("order", order.pk)
            if form.is_valid() and submit_receipt(request, order, form):
                return redirect("order", order.pk)
    return render(request, "academy/order.html", {"order": order, "form": form, "coupon_form": coupon_form}, status=status)


def save_price(order):
    """Only while it is open. The receipt may have arrived, or been approved, since this copy was read."""
    Order.objects.filter(pk=order.pk, status__in=[Order.Status.PENDING, Order.Status.REJECTED]).update(amount=order.amount, coupon=order.coupon)


def apply_coupon(request, order, form):
    key = ("coupon", str(request.user.pk))
    if throttle.too_many(10, *key):
        form.add_error("code", "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن.")
        return False
    coupon = Coupon.objects.filter(code=form.cleaned_data["code"].strip().upper()).first()
    problem = coupon.problem_for(order.course) if coupon else "این کد پیدا نشد."
    if problem:
        throttle.hit(*key)
        form.add_error("code", problem)
        return False
    order.coupon = coupon
    order.reprice()
    save_price(order)
    return True


def submit_receipt(request, order, form):
    data = form.cleaned_data
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order.pk)
            if not order.can_submit:
                return True
            if order.coupon_id:
                coupon = Coupon.objects.select_for_update().get(pk=order.coupon_id)
                if coupon.problem_for(order.course):
                    form.add_error(None, "کد تخفیف همین الان پر شد یا اعتبارش گذشت. اگر واریز کرده‌ای در تلگرام پیام بده.")
                    return False
            order.tracking, order.payer_card = data["tracking"], data["payer_card"]
            order.status, order.submitted_at, order.reject_reason = Order.Status.REVIEW, timezone.now(), ""
            order.receipt = ""  # a new transfer never keeps the picture of the old one
            if data["receipt"]:
                name, content, _ = data["receipt"]
                django_settings.RECEIPT_ROOT.mkdir(parents=True, exist_ok=True)
                (django_settings.RECEIPT_ROOT / name).write_bytes(content)
                order.receipt = name
            order.save()
            send_after_commit(receipt_submitted, order)
    except IntegrityError:
        form.add_error("tracking", "این کد پیگیری قبلاً ثبت شده است.")
        return False
    log.info("receipt submitted order=%s", order.pk)
    return True
