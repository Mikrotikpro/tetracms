"""What the owner hears on Telegram about buying. No personal data of buyers."""
from django.conf import settings

from cms_core.api import SiteSettings
from cms_core.api.panel import notify_owner, panel_address, toman

from .models import Order


def receipt_arrived(sender, order, **kwargs):
    notify_owner(f"رسید تازه منتظر تأیید است.\nدوره: {order.course.title}\nمبلغ: {toman(order.amount)} تومان\n"
                 + settings.SITE_URL + panel_address(Order, "change", order.pk))


def card_was_changed(sender, **kwargs):
    notify_owner("کارت بانکی سایت عوض شد. خریدارها از این به بعد پول را به کارت تازه می‌فرستند.\n"
                 "اگر کار شما نبوده، همین الان کارت را در پنل درست کنید و رمزتان را عوض کنید.\n"
                 + settings.SITE_URL + panel_address(SiteSettings, "changelist"))
