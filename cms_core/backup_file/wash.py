"""What a restore does to the loaded rows and files before anybody sees them. A file from outside may hold anything that
PostgreSQL accepts; the site must hold only what its own forms would have accepted.

Rows are changed with update(): save() would move dates and note old addresses.
"""
import re
import secrets
import warnings
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models
from PIL import Image

from cms_core import blocks, registry
from cms_core.base.html import clean_html
from cms_core.base.models import User

from .export import files_below

# The kinds of picture by extension. Anything else is not served from a folder of pictures.
PICTURES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".gif": "GIF", ".webp": "WEBP", ".ico": "ICO"}
# Validators whose value ends up in a link, in CSS or in an address of the site.
CHECKED = ("menu_address", "redirect_path", "redirect_target", "hex_colour", "https_only", "phone_number")
PLAIN_NAME = re.compile(r"[A-Za-z0-9_-]{1,80}\.[a-z0-9]{2,5}")
HASHES = ("argon2$", "pbkdf2_sha256$", "!")


def _name_of(validator):
    """Validators are functions or objects; the module's own names are what is compared."""
    from cms_core import models as cms_models
    from cms_core.base import models as base_models

    for module in (cms_models, base_models):
        for name in CHECKED:
            if getattr(module, name, None) is validator:
                return name
    return getattr(validator, "__name__", "")


def _from_blocks(value, data):
    """(body, blocks) of a text with blocks: the body is made again from them, as a save would. Cleaning the body itself would take
    away what only blocks may make (videos, the classes of boxes). Blocks that cannot be read are dropped, and the body is cleaned."""
    try:
        data = blocks.check(data)
        return blocks.render(data), data
    except (ValidationError, TypeError, ValueError, AttributeError, RecursionError):
        return clean_html(value), None


def html():
    changed = 0
    for model in apps.get_models():
        name = getattr(model, "html_field", None)
        if not name:
            continue
        columns = [name, "blocks"] if any(field.name == "blocks" for field in model._meta.local_fields) else [name]
        for pk, value, *data in model._default_manager.values_list("pk", *columns).iterator():
            if data and data[0] is not None:
                body, kept = _from_blocks(value, data[0])
                new = {name: body, "blocks": kept} if (body, kept) != (value, data[0]) else {}
            else:
                cleaned = clean_html(value)
                new = {name: cleaned} if cleaned != value else {}
            if new:
                changed += model._default_manager.filter(pk=pk).update(**new)
    return changed


def addresses():
    """Links, colours and redirects through their own validators. A bad one becomes the default; a bad redirect is removed."""
    changed = 0
    redirect = apps.get_model("cms", "Redirect")
    for model in apps.get_models():
        for field in model._meta.local_fields:
            if isinstance(field, models.URLField):
                checks = [URLValidator(schemes=["http", "https"])]
            else:
                checks = [v for v in field.validators if _name_of(v) in CHECKED]
            if not checks:
                continue
            for pk, value in model._default_manager.exclude(**{field.attname: ""}).values_list("pk", field.attname).iterator():
                try:
                    for check in checks:
                        check(value)
                except (ValidationError, ValueError, TypeError):
                    row = model._default_manager.filter(pk=pk)
                    if model is redirect:
                        row.delete()
                    else:
                        row.update(**{field.attname: field.get_default() if field.has_default() else ""})
                    changed += 1
    return changed


def _is_picture(path):
    kind = PICTURES.get(path.suffix.lower())
    if not kind:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path, formats=[kind]) as picture:
                picture.verify()
    except Exception:  # whatever Pillow says about a file that somebody made up
        return False
    return True


def pictures(*roots):
    """Removes what is not the picture its name says. Returns the names."""
    removed = []
    for root in roots:
        for name, path in files_below(root):
            if not _is_picture(path):
                path.unlink()
                removed.append(name)
    return removed


def private_names(receipts, foreign):
    """A column that names a private file may only name one that came in the same backup; a foreign one gets a new name."""
    receipts, emptied = Path(receipts), 0
    there = {name for name, _ in files_below(receipts)}
    for model, field in registry.private_files():
        renamed = {}
        for pk, value in model._default_manager.exclude(**{field: ""}).values_list("pk", field).iterator():
            row = model._default_manager.filter(pk=pk)
            if value in renamed:
                row.update(**{field: renamed[value]})
            elif value not in there or not PLAIN_NAME.fullmatch(value):
                emptied += row.update(**{field: ""})
            elif foreign:
                renamed[value] = secrets.token_hex(16) + Path(value).suffix
                (receipts / value).rename(receipts / renamed[value])
                row.update(**{field: renamed[value]})
    return emptied


def people(keep, foreign):
    """From another installation, nobody but the person who restores may enter the panel. Unknown kinds of hashes never open anything."""
    switched_off = []
    if foreign:
        staff = User.objects.filter(models.Q(is_staff=True) | models.Q(is_superuser=True)).exclude(pk=keep)
        switched_off = sorted(staff.filter(is_active=True).values_list("email", flat=True))
        staff.update(is_active=False)
    for pk, password in User.objects.values_list("pk", "password").iterator():
        if not password.startswith(HASHES):
            User.objects.filter(pk=pk).update(password="!" + secrets.token_hex(20))
    return switched_off


def invitations():
    """An open link may have been withdrawn after the backup was made: none comes back. Used ones stay as history."""
    apps.get_model("cms", "Invitation").objects.filter(used_at=None).delete()


def themes(foreign):
    """A theme of another installation decides how the whole public site looks, and installing one asks for more than a restore
    does: none comes along. An own backup keeps its themes."""
    if not foreign:
        return []
    apps.get_model("cms", "ThemeDraft").objects.all().delete()  # code of that installation, waiting for one click
    apps.get_model("cms", "LookDraft").objects.all().delete()
    packages = apps.get_model("cms", "ThemePackage").objects
    removed = sorted(f"{slug}@{version}" for slug, version in packages.values_list("slug", "version"))
    apps.get_model("cms", "ThemeFile").objects.all().delete()
    packages.all().delete()
    apps.get_model("cms", "Theme").objects.update(package="", package_before="", package_error="")
    return removed


def extensions():
    """Every switch off, after any restore: an older copy must not open again what was closed since, and a copy of another site
    must not open anything. The superuser switches them on again in the panel."""
    rows = apps.get_model("cms", "Extension").objects
    closed = sorted(rows.filter(on=True).values_list("ident", flat=True))
    rows.all().delete()
    return closed


def wash(*, media, receipts, keep, foreign, other_key):
    report = {"texts_cleaned": html(), "values_reset": addresses(), "receipts_missing": private_names(receipts, foreign),
              "files_refused": pictures(media, receipts), "switched_off": people(keep, foreign), "new_backup_codes_needed": [],
              "themes_removed": themes(foreign), "extensions_off": extensions()}
    invitations()
    if other_key:
        # Their digests are made with SECRET_KEY: with another key none of them would ever fit.
        devices = apps.get_model("cms", "StaffDevice").objects.exclude(backup_codes=[])
        report["new_backup_codes_needed"] = sorted(devices.values_list("user__email", flat=True))
        devices.update(backup_codes=[])
    return report
