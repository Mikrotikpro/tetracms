"""What an extension gets: `register(api)` in <id>/extension.py. Version 1.0 is exactly the public names of Api.

This is no fence. An extension is Python code in the process of the site and can do everything the site can do. What this object does is
keep honest mistakes apart: own addresses, own models, and a switch that closes everything again. Protection against bad code is that it
comes only from the server's terminal (stage 8: signed packages), after a review and a backup.
"""
import copy
import dataclasses
import functools
import importlib
import logging

from django.apps import apps
from django.contrib import admin
from django.http import Http404
from django.urls import URLPattern, path

from cms_core import registry, state

from . import runtime

log = logging.getLogger("cms")
VERSION = "1.0"
# The hooks of 1.0. A hook is added when a real extension needs it.
HOOKS = ("article.context", "article.related", "page.context", "seo.organization", "seo.person", "llms.sections")
LIMIT = 5  # failures of a hook in a row before the extension is switched off
_failures = {}


class ExtensionError(Exception):
    pass


def switched_on():
    """{id} with a row that says so. Read once in a request. No row is "off": a restore empties the table, so nothing comes back by itself."""
    from cms_core.models import Extension

    return state.current().once("ext.on", lambda: set(Extension.objects.filter(on=True).values_list("ident", flat=True)))


def active(ident):
    row = runtime.LOADED.get(ident)
    return bool(row and row["enabled"] and ident not in runtime.BROKEN and ident in switched_on())


def failed(ident, what, error):
    """Counted for each function on its own: one that works does not hide one that fails."""
    from cms_core.models import Extension

    key = (ident, what)
    _failures[key] = _failures.get(key, 0) + 1
    log.error("extension %s: %s failed (%s of %s)", ident, what, _failures[key], LIMIT, exc_info=error)
    if _failures[key] >= LIMIT:
        Extension.objects.filter(ident=ident).update(on=False, last_error=f"{what}: {type(error).__name__}: {error}"[:300])
        _failures[key] = 0
        switched_on().discard(ident)


class Api:
    def __init__(self, ident, routes):
        self.id, self._routes = ident, tuple(routes)
        self._registry = registry.Registry(ident)

    def _door(self, view):
        ident = self.id

        @functools.wraps(view)
        def inner(request, *args, **kwargs):
            if not active(ident):
                raise Http404
            return view(request, *args, **kwargs)
        return inner

    def _safely(self, function, empty, what, check=lambda result: result):
        """A function of the extension that the core calls on a page of the panel: an error there must not close the panel."""
        ident = self.id

        def inner(*args):
            if not active(ident):
                return empty
            try:
                result = check(function(*args))
            except Exception as error:
                failed(ident, what, error)
                return empty
            _failures.pop((ident, what), None)
            return result
        return inner

    def _patterns(self, patterns, firsts):
        made = []
        for pattern in patterns:
            route = str(pattern.pattern) if isinstance(pattern, URLPattern) else ""
            if not isinstance(pattern, URLPattern) or route.startswith("^") or route.split("/")[0] not in firsts:
                raise ExtensionError(f"an address must be a path() that starts with one of {firsts}, not {route!r}")
            made.append(path(route, self._door(pattern.callback), pattern.default_args, pattern.name))
        return made

    def urls(self, patterns):
        """Public addresses, all under the words of "routes" in extension.json."""
        self._registry.urls(self._patterns(patterns, self._routes))

    def panel_urls(self, patterns):
        """Pages of the panel, all under <id>/. The core puts its door (login, staff) before them; the right is the job of the view."""
        made = self._patterns(patterns, (self.id,))
        self._registry.panel_urls(lambda site: made)

    def on(self, name, function):
        """Changes a value of the core: function(value, **context) returns a value of the same kind."""
        if name not in HOOKS:
            raise ExtensionError(f"no hook {name!r}")

        what = f"{name}:{getattr(function, '__qualname__', id(function))}:{id(function)}"

        @functools.wraps(function)
        def guarded(value, **context):
            if not active(self.id):
                return value
            try:
                # A copy, so that a hook that fails half-way leaves nothing changed (of the first level; what is inside is shared).
                result = function(copy.copy(value) if isinstance(value, (dict, list)) else value, **context)
                kind = str if isinstance(value, str) else type(value)
                if value is not None and not isinstance(result, kind):
                    raise TypeError(f"the hook returned {type(result).__name__} for {type(value).__name__}")
                if isinstance(value, dict) and not value.keys() <= result.keys():
                    raise TypeError(f"the hook removed {sorted(map(str, value.keys() - result.keys()))}")
            except Exception as error:
                failed(self.id, what, error)
                return value
            _failures.pop((self.id, what), None)
            return result
        registry.on(name)(guarded)

    def admin(self, model, admin_class):
        if model._meta.app_label != self.id:
            raise ExtensionError("only own models")
        ident = self.id

        def closed(name):
            def check(site_admin, request, *args):
                if not active(ident):
                    return False
                try:
                    return getattr(super(Gate, site_admin), name)(request, *args)
                except Exception as error:  # the app list of the panel asks this on every page
                    failed(ident, name, error)
                    return False
            return check
        door = self._door

        def get_urls(site_admin):
            patterns = super(Gate, site_admin).get_urls()  # also those that the class adds itself
            for pattern in patterns:
                pattern.callback = door(pattern.callback)
            return patterns
        Gate = type("Gate", (admin_class,), {"get_urls": get_urls})
        for name in ("has_module_permission", "has_view_permission", "has_add_permission", "has_change_permission", "has_delete_permission"):
            setattr(Gate, name, closed(name))
        admin.site.register(model, Gate)

    def panel_menu(self, group, items):
        """Entries for own models in the menu of the panel: registry.PanelItem."""
        own = {model.__name__ for model in apps.get_app_config(self.id).get_models()}
        if any(item.model not in own for item in items):
            raise ExtensionError("only own models")
        self._registry.panel_menu(group, [item if not item.count else dataclasses.replace(
            item, count=self._safely(item.count, 0, f"count:{item.model}", int)) for item in items])

    def tile(self, function):
        def checked(boxes):
            return [{"title": str(box["title"]), "text": str(box["text"]), "url": str(box.get("url", "")), "hot": bool(box.get("hot"))}
                    for box in boxes]
        self._registry.tile(self._safely(function, [], f"tile:{id(function)}", checked))


def register_all():
    for ident, row in runtime.LOADED.items():
        # Even switched off, the words stay reserved, so that no article takes the address meanwhile.
        registry.Registry(ident).reserve(*row["routes"])
        if not row["enabled"]:
            continue
        try:
            importlib.import_module(f"{ident}.extension").register(Api(ident, row["routes"]))
        except Exception as error:  # what it registered before stays closed: active() asks BROKEN
            runtime.BROKEN[ident] = f"{type(error).__name__}: {error}"[:300]
            log.exception("extension %s did not start", ident)
