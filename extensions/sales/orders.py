"""What the owner does with a receipt, and with money that goes back."""
import logging
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from education.api import Enrollment

from .models import Order, Refund
from .signals import order_reviewed, send_after_commit

log = logging.getLogger("sales")
FRIDAY = 4


def refuse_own(order, staff):
    """Nobody decides about their own payment, except the superuser, who answers to nobody anyway."""
    if order.user_id == staff.pk and not staff.is_superuser:
        raise PermissionDenied("This order belongs to the reviewer")


def lock(order_id):
    """All orders of the buyer, always in the same order. Approving one and paying back another at the same moment both decide about the access."""
    buyer = Order.objects.values_list("user", flat=True).get(pk=order_id)
    return {order.pk: order for order in Order.objects.select_for_update().filter(user=buyer).order_by("pk")}[order_id]


@transaction.atomic
def approve(order_id, staff):
    """Open the course. Safe to call twice; returns False when the order was not waiting for review."""
    order = lock(order_id)
    if order.status != Order.Status.REVIEW:
        return False
    refuse_own(order, staff)
    order.status, order.reviewed_at, order.reviewed_by = Order.Status.PAID, timezone.now(), staff
    order.save()
    Enrollment.objects.get_or_create(user=order.user, course=order.course)
    log.info("order approved order=%s by=%s", order.pk, staff.pk)
    send_after_commit(order_reviewed, order, staff=staff, approved=True)
    return True


@transaction.atomic
def reject(order_id, staff, reason):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status != Order.Status.REVIEW:
        return False
    refuse_own(order, staff)
    order.status, order.reject_reason = Order.Status.REJECTED, reason[:300]
    order.reviewed_at, order.reviewed_by = timezone.now(), staff
    order.save()
    log.info("order rejected order=%s by=%s", order.pk, staff.pk)
    send_after_commit(order_reviewed, order, staff=staff, approved=False)
    return True


@transaction.atomic
def refund(order_id, staff, reason=""):
    """Write down that the whole amount went back by hand, and close the course. False when there is nothing to pay back (any more).

    The access belongs to the newest paid order: whoever bought the course again keeps it.
    """
    order = lock(order_id)
    if order.status != Order.Status.PAID or Refund.objects.filter(order=order).exists():
        return False
    refuse_own(order, staff)
    Refund.objects.create(order=order, amount=order.amount, reason=reason[:300], staff=staff)
    if not Order.objects.filter(user=order.user_id, course=order.course_id, status=Order.Status.PAID, refund=None).exists():
        Enrollment.objects.filter(user=order.user_id, course=order.course_id).delete()
    log.info("order refunded order=%s by=%s", order.pk, staff.pk)
    return True


def last_day(approved_at, days=7):
    """The last day to withdraw without a reason: working days from the day after the approval. Fridays do not count.
    Official holidays do not either, but the site does not know them, so the real day may be later."""
    day = timezone.localtime(approved_at)
    while days:
        day += timedelta(days=1)
        days -= day.weekday() != FRIDAY
    return day
