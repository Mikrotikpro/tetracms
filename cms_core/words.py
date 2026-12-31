"""Sizes and moments in words, for the panel."""
from django.utils import timezone

from cms_core.base.templatetags.fa import fa, jalali

GB = 1024 ** 3


def size_text(size):
    for limit, digits, unit in ((GB, 1, "گیگابایت"), (1024 ** 2, 0, "مگابایت")):
        if size >= limit:
            return fa(f"{size / limit:.{digits}f}".removesuffix(".0").replace(".", "٫")) + " " + unit
    return fa(-(-size // 1024)) + " کیلوبایت"


def moment_text(moment):
    """«امروز، ساعت ۰۳:۳۰»"""
    local = timezone.localtime(moment)
    days = (timezone.localdate() - local.date()).days
    return {0: "امروز", 1: "دیروز"}.get(days) or jalali(moment), fa(local.strftime("%H:%M"))


def when(moment):
    return "{}، ساعت {}".format(*moment_text(moment))
