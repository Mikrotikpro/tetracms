"""What may be installed: a signed package file, or, only with CMS_DEV_MODE on the server, a plain ZIP."""
import datetime
import json
import zipfile

from django.conf import settings

from . import format as signed
from .models import Floor

Refused = signed.PackageSignatureError


def trust():
    """Public keys only, from a file of the program or of the server. The panel and the database cannot add to it."""
    try:
        return json.loads(settings.TRUST_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def has_keys():
    return bool(trust().get("root"))


def open_package(data, kind, dev):
    """(ZIP of the package, was it signed, what to remember after a successful install)."""
    if not signed.is_bundle(data):
        if dev:
            return data, False, None
        raise Refused("this package is not signed. Unsigned packages need CMS_DEV_MODE=1 on the server")
    floors = dict(Floor.objects.values_list("name", "number"))
    package, ident, version, numbers = signed.check(data, kind, trust(), floors, datetime.date.today())
    return package, True, {"id": ident, "version": version, "floors": numbers}


def remember(seen):
    """After the install: these numbers, and anything older, will not come back."""
    if not seen:
        return
    for name, number in seen["floors"].items():
        row, _ = Floor.objects.get_or_create(name=name)
        if number > row.number:
            Floor.objects.filter(pk=row.pk).update(number=number)
