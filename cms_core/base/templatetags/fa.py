from datetime import date

from django import template
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()
DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


@register.filter
def fa(value):
    return str(value).translate(DIGITS)


@register.filter
def toman(value):
    return f"{value:,}".replace(",", "٬").translate(DIGITS)


@register.filter
def card(value):
    return " ".join(value[i:i + 4] for i in range(0, len(value), 4))


@register.filter
def gold(value, tag="span"):
    """'a *b* c' becomes three pieces, with b highlighted."""
    parts = []
    for i, part in enumerate(str(value).split("*")):
        if part.strip():
            css = ' class="g"' if i % 2 else ""
            parts.append(f"<{tag}{css}>{escape(part.strip())}</{tag}>" if tag == "span" or i % 2 else escape(part.strip()))
    return mark_safe(" ".join(parts).replace("</b> ،", "</b>،").replace("</b> .", "</b>."))


MONTHS = "فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند".split()


@register.filter
def jalali(moment):
    """2026-12-25 becomes ۴ دی ۱۴۰۵."""
    day = timezone.localtime(moment).date()
    # Days since 1 Farvardin 979 (20 March 1600), then the 33-year leap cycle.
    days = day.toordinal() - date(1600, 3, 20).toordinal()
    year = 979 + 33 * (days // 12053)
    days %= 12053
    year += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        year += (days - 1) // 365
        days = (days - 1) % 365
    month, rest = divmod(days, 31) if days < 186 else divmod(days - 186, 30)
    return fa(f"{rest + 1} {MONTHS[month if days < 186 else month + 6]} {year}")
