"""The package of an extension, checked before anything of it is loaded. Unsigned until stage 8: the caller asks for CMS_DEV_MODE."""
import ast
import importlib.util
import json
import sys

from django.conf import settings

from cms_core import registry
from cms_core.theming import package as themes

from . import api, runtime

KEYS = {"id", "name", "version", "publisher", "description", "api", "routes", "public_tables"}
# First words of the addresses of the panel. An extension with such a name would stand in front of them: its pages are under <id>/.
PANEL = {"login", "logout", "password_change", "jsi18n", "autocomplete", "r", "upload_image", "extensions", "security", "backup"}
TOP = {"extension.json", "CHANGELOG.md", "LICENSE"}
# What the version before could not live with (docs/arch/07: going back never touches the database).
CONTRACTS = {"RemoveField", "DeleteModel", "RenameField", "RenameModel", "AlterModelTable", "AlterField", "RunSQL", "RunPython"}


class PackageError(Exception):
    pass


def manifest(files):
    try:
        info = json.loads(files["extension.json"].decode("utf-8"))
        ident, version, routes = info["id"], info["version"], info.get("routes", [])
        name = info["name"]
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise PackageError("extension.json is missing or unreadable; it needs id, name, version and api") from None
    if set(info) - KEYS:
        raise PackageError(f"not supported in this version: {', '.join(sorted(set(info) - KEYS))}")
    if not (isinstance(ident, str) and runtime.ID.fullmatch(ident)):
        raise PackageError("id: 3 to 31 of a-z, 0-9 and _, starting with a letter")
    if not (isinstance(version, str) and runtime.VERSION.fullmatch(version)):
        raise PackageError("version: numbers like 1.2.0")
    if str(info.get("api", "")).split(".")[0] != api.VERSION.split(".")[0] or str(info["api"]) > api.VERSION:
        raise PackageError(f"made for another API; this site has {api.VERSION}")
    if not isinstance(name, str) or not 0 < len(name) <= 80:
        raise PackageError("name: up to 80 characters")
    if not isinstance(routes, list) or not all(isinstance(word, str) and runtime.ID.fullmatch(word) for word in routes):
        raise PackageError("routes: a list of words")
    public = info.get("public_tables", [])
    if not isinstance(public, list) or not all(isinstance(table, str) and table.startswith(f"{ident}_") for table in public):
        raise PackageError(f"public_tables: tables of this extension ({ident}_...) that hold nothing about people")
    return info


def free_name(ident):
    """Not a name of the program, of a library it uses or of Python itself (PKG-7)."""
    if ident in runtime.LOADED:
        return
    from django.apps import apps
    from django.contrib import admin

    taken = set(sys.stdlib_module_names) | {"cms", "core", "academy", "admin", "auth", "panel", "static", "media", "test", "tests"} | PANEL
    taken |= {app.label for app in apps.get_app_configs()} | registry.RESERVED | {settings.ADMIN_PATH}
    taken |= {str(pattern.pattern).split("/")[0].lstrip("^") for pattern in admin.site.get_urls()}
    if ident in taken or ident in settings.KNOWN_PARTS.split() or importlib.util.find_spec(ident) is not None:
        raise PackageError(f"the id {ident} is taken")


def contents(files, ident):
    for path, data in files.items():
        parts = path.split("/")
        if path in TOP:
            continue
        if parts[0] != ident or "__pycache__" in parts or path.endswith((".pyc", ".pyd", ".so", ".dll")):
            raise PackageError(f"only {ident}/, extension.json, CHANGELOG.md and LICENSE: {path[:80]}")
        if parts[1:2] and (parts[1] == "admin" or parts[1].startswith("admin.")):
            raise PackageError("no admin.py: register admin classes with api.admin, so that the switch can close them")
        if "static" in parts:
            raise PackageError("static files are not supported in this version")
        if "templates" in parts and parts[1:3] != ["templates", ident]:
            raise PackageError(f"templates only in {ident}/templates/{ident}/: {path[:80]}")
        if parts[1:2] == ["migrations"] and path.endswith(".py"):
            check_migration(path, data)
    for needed in ("__init__.py", "apps.py", "extension.py"):
        if f"{ident}/{needed}" not in files:
            raise PackageError(f"{ident}/{needed} is missing")


def check_migration(path, data):
    try:
        tree = ast.parse(data.decode("utf-8"))
    except (SyntaxError, ValueError):
        raise PackageError(f"{path} cannot be read") from None
    named = {getattr(node, "attr", getattr(node, "id", "")) for node in ast.walk(tree)}
    if named & CONTRACTS:
        raise PackageError(f"{path}: a migration may only add ({', '.join(sorted(named & CONTRACTS))})")


def free_routes(routes, ident):
    from cms_core.base.models import Article, Page

    used = {word for other, row in runtime.LOADED.items() if other != ident for word in row["routes"]}
    reserved = registry.RESERVED - set(runtime.LOADED.get(ident, {}).get("routes", []))
    for word in routes:
        if word in used or word in reserved or word == settings.ADMIN_PATH:
            raise PackageError(f"the address /{word}/ is already used")
        if Article.objects.filter(slug=word).exists() or Page.objects.filter(slug=word).exists():
            raise PackageError(f"the address /{word}/ belongs to an article or page")


def check(data):
    """(manifest, {path: bytes}) of a ZIP, or PackageError."""
    try:
        files = themes.read_zip(data)
    except themes.Error as error:
        raise PackageError(str(error)) from None
    info = manifest(files)
    free_name(info["id"])
    contents(files, info["id"])
    free_routes(info.get("routes", []), info["id"])
    return info, files
