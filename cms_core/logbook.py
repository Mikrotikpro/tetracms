"""What the log of staff actions holds, and how a row reads."""
import json

from django.contrib.admin.models import ADDITION, DELETION, LogEntry
from django.utils import timezone
from django.utils.html import format_html

from cms_core.base import throttle
from cms_core.base.templatetags.fa import fa, jalali

# Fields whose old and new value are kept, because they are about money or access. Never a key, a password or a card number.
# Parts of the site add theirs with registry.watch.
WATCHED = {
    "academy.user": ("is_superuser", "groups", "is_active"),
}
ADDRESS = "نشانی اینترنتی: "


def address_of(request):
    return throttle.client_ip(request) if request and "REMOTE_ADDR" in request.META else ""


def with_address(request, message):
    """Django keeps a list, record() keeps a text. Unknown parts of the list do not disturb Django's own history page."""
    address = address_of(request)
    if not address:
        return message
    # Also when the text holds such a line already: names in it come from people. The last one is the true one, see read().
    return f"{message}\n{ADDRESS}{address}" if isinstance(message, str) else [*message, {"address": address}]


def when(moment):
    """«۴ دی ۱۴۰۵، ساعت ۰۳:۳۰» for the lists of the panel."""
    if not moment:
        return "-"
    return format_html('<span class="ui-num">{}، ساعت {}</span>', jalali(moment), fa(f"{timezone.localtime(moment):%H:%M}"))


def shown(value):
    if value is None or value == "":
        return "خالی"
    if isinstance(value, bool):
        return "بله" if value else "نه"
    if hasattr(value, "__iter__") and not isinstance(value, str):
        return "، ".join(map(str, value)) or "هیچ"
    return str(value)


class Logged:
    """Mixed into every admin class by PanelSite.register."""

    def construct_change_message(self, request, form, formsets, add=False):
        message = super().construct_change_message(request, form, formsets, add)
        values = [[str(form.fields[name].label), "" if add else shown(form.initial.get(name)), shown(form.cleaned_data.get(name))]
                  for name in WATCHED.get(self.opts.label_lower, ()) if name in form.fields and name in form.changed_data]
        return [*message, {"values": values}] if values and isinstance(message, list) else message

    def log_addition(self, request, obj, message):
        return super().log_addition(request, obj, with_address(request, message))

    def log_change(self, request, obj, message):
        return super().log_change(request, obj, with_address(request, message))

    def log_deletions(self, request, queryset):
        return LogEntry.objects.log_actions(user_id=request.user.pk, queryset=queryset, action_flag=DELETION,
                                            change_message=with_address(request, []))


def read(row):
    """What happened, in lines, and the address."""
    text, address, values = row.change_message, "", []
    if text.startswith("["):
        try:
            parts = json.loads(text)
        except ValueError:
            parts = []
        address = next((part["address"] for part in parts if "address" in part), "")
        values = next((part["values"] for part in parts if "values" in part), [])
        text = {ADDITION: "ساخته شد.", DELETION: "حذف شد."}.get(row.action_flag) or row.get_change_message()
    elif ADDRESS in text:
        text, address = (part.strip() for part in text.rsplit(ADDRESS, 1))
    elif not text:
        text = {ADDITION: "ساخته شد.", DELETION: "حذف شد."}.get(row.action_flag, "")
    return [text, *(f"{label}: {old} ← {new}" if old else f"{label}: {new}" for label, old, new in values)], address
