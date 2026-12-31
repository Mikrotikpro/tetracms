"""What the owner has set in the panel, read at most once for each request and only when a page needs it.

current().texts     {key: text}, see cms_core/texts.py
current().theme     Theme; an unsaved one with the defaults when nothing is stored
current().services  Services, likewise
current().reach     Reach, likewise
current().site      academy SiteSettings
current().menu      {"desktop": [...], "mobile": [...], "footer": [...]}; items of the place "header" are in the first two.
                    Hidden items are left out. Each item has .label, .href and .external
"""
from contextvars import ContextVar

from django.utils.functional import cached_property

from cms_core.base.models import SiteSettings

from . import texts
from .models import MenuItem, Reach, Services, Text, Theme

_state = ContextVar("cms_state", default=None)


class State:
    def __init__(self):
        self._once = {}

    def once(self, key, make):
        """For the parts of the site: make() is asked once in this request."""
        if key not in self._once:
            self._once[key] = make()
        return self._once[key]

    @cached_property
    def texts(self):
        return texts.merged(dict(Text.objects.values_list("key", "value")))

    @cached_property
    def theme(self):
        return Theme.load()

    @cached_property
    def services(self):
        return Services.load()

    @cached_property
    def reach(self):
        return Reach.load()

    @cached_property
    def site(self):
        return SiteSettings.load()

    @cached_property
    def menu(self):
        shown = []
        for item in MenuItem.objects.filter(is_visible=True).select_related("page").defer("page__body").order_by("order", "id"):
            item.href = item.address(self)
            if item.href:
                shown.append(item)
        Place = MenuItem.Place
        return {
            "desktop": [i for i in shown if i.place in (Place.HEADER, Place.DESKTOP)],
            "mobile": [i for i in shown if i.place in (Place.HEADER, Place.MOBILE)],
            "footer": [i for i in shown if i.place == Place.FOOTER],
        }


def current():
    """The state of this request. Outside a request nothing is remembered, so each call reads the database again."""
    return _state.get() or State()


def start():
    return _state.set(State())


def stop(token):
    _state.reset(token)
