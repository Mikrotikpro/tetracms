"""Lists as a file for Excel."""
import csv
import re
from io import StringIO

from django.contrib.admin.options import IncorrectLookupParameters
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from cms_core.base.templatetags.fa import MONTHS, jalali
from cms_core.base.text import to_ascii_digits

from .security import record

SIGNS = "=+\\-@＝＋－＠"  # Excel takes a cell that starts with one of these for a formula


def cell(value):
    """One line of text that a spreadsheet does not run. Also after a comma or semicolon inside the text: some versions of Excel
    split at semicolons, whatever the quotation marks say."""
    text = re.sub(r"\s+", " ", "" if value is None else str(value)).strip()
    return re.sub(rf"""(^|[;,|])(["' ]*)(?=[{SIGNS}])""", r"\1\2'", text)


def moment(value):
    """1405/10/04 14:30, in Tehran."""
    if not value:
        return ""
    day, month, year = to_ascii_digits(jalali(value)).split()
    return f"{year}/{MONTHS.index(month) + 1:02}/{int(day):02} {timezone.localtime(value):%H:%M}"


def file(name, titles, rows):
    out = StringIO()
    csv.writer(out).writerows([titles, *([cell(value) for value in row] for row in rows)])
    return HttpResponse("\ufeff" + out.getvalue(), content_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}-{timezone.localdate():%Y-%m-%d}.csv"', "Cache-Control": "private, no-store"})


class Exportable:
    """A list of the panel with a button that saves what it shows, all pages of it, with the same search and filters."""

    change_list_template = "panel/security_list.html"
    export_name = export_right = ""

    def may_export(self, request):
        return self.has_view_permission(request) and request.user.has_perm(self.export_right)

    def get_urls(self):
        view = self.admin_site.admin_view(require_POST(self.export))
        return [path("export/", view, name=f"security_export_{self.export_name}"), *super().get_urls()]

    def changelist_view(self, request, extra_context=None):
        address = reverse(f"admin:security_export_{self.export_name}")
        query = request.GET.urlencode()
        return super().changelist_view(request, {
            **(extra_context or {}), "export": self.may_export(request) and address + (f"?{query}" if query else "")})

    def export(self, request):
        if not self.may_export(request):
            raise PermissionDenied
        try:
            rows = [self.export_row(item) for item in self.get_changelist_instance(request).queryset]
        except IncorrectLookupParameters:
            return HttpResponseRedirect(reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist"))
        record(request, self.model, f"خروجی اکسل گرفت: {len(rows)} ردیف.")
        return file(self.export_name, self.export_titles, rows)
