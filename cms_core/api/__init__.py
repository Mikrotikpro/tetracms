"""The only thing that extensions and sites may import from the core, with cms_core.api.panel for pages of the panel.

Version 0: private to this repository. Names may still change until stage 7 declares version 1.
"""
from cms_core import landing, themes as _themes
from cms_core import state as _state
from cms_core.base import captcha, seo, throttle
from cms_core.base.html import clean_html, first_text
from cms_core.base.images import to_webp
from cms_core.base.models import Article, Category, OldAddress, Page, Picture, SeoFields, SiteSettings
from cms_core.base.published import filled_categories, published_articles
from cms_core.base.seo import absolute
from cms_core.base.sitemaps import Map
from cms_core.base.text import card_is_valid, to_ascii_digits
from cms_core.content_addresses import led_on, redirect_for
from cms_core.models import MenuItem
from cms_core.registry import PanelItem, Registry, apply, on, register
from cms_core.rights import may, may_publish, mine, right_name

VERSION = 0


def render_page(request, kind, template, context):
    """django.shortcuts.render for a public page, in the chosen theme. kind: "home", or None when only the core draws the page."""
    return _themes.render(request, kind, template, context)


def settings():
    """The row of SiteSettings, read once in a request."""
    return _state.current().site


def state():
    """What was read in this request. state().once(name, function) asks the database only once, see cms_core/state.py."""
    return _state.current()


def theme():
    return _state.current().theme


def texts():
    """{key: sentence}, see Registry.texts."""
    return _state.current().texts


__all__ = [
    "VERSION", "Article", "Category", "Map", "MenuItem", "OldAddress", "Page", "PanelItem", "Picture", "Registry", "SeoFields", "SiteSettings", "absolute",
    "apply", "captcha", "card_is_valid", "clean_html", "filled_categories", "first_text", "landing", "led_on", "may", "may_publish", "mine", "on", "published_articles", "redirect_for",
    "register", "render_page", "right_name", "seo", "settings", "state", "texts", "theme", "throttle", "to_ascii_digits", "to_webp",
]
