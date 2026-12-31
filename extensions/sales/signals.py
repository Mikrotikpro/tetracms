"""Sent after the database has committed. A receiver that fails is logged and never disturbs the buyer or the owner."""
from django.db import transaction
from django.dispatch import Signal

receipt_submitted = Signal()  # order
order_reviewed = Signal()  # order, staff, approved
card_changed = Signal()  # settings, staff: the card that buyers pay to has a new number or name


def send_after_commit(signal, order, **data):
    """Receivers are called as receiver(sender=Order, order=..., **data)."""
    transaction.on_commit(lambda: signal.send_robust(type(order), order=order, **data))
