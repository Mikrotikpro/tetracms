from django.conf import settings
from django.urls import reverse
from django.utils.functional import SimpleLazyObject

from cms_core import menus, reach, registry, state, theme, themes

from . import seo


def person_link():
    """The part of the home page about the person behind the site, or "" when it is not there."""
    home = registry.home()
    return f"{reverse('home')}#{home.person}" if home.view and state.current().theme.show_about and not themes.active() else ""


def site(request):
    """Functions and lazy objects: a page of the panel, which gets them too, does not pay for what it does not use."""
    return {
        "canonical": settings.SITE_URL + request.path, "site_url": settings.SITE_URL, "site": state.current().site,
        "t": SimpleLazyObject(lambda: state.current().texts),  # {{ t.key }}, keys in cms_core/texts.py
        "menu": SimpleLazyObject(menus.shown), "theme": SimpleLazyObject(lambda: state.current().theme),
        "brand": seo.brand, "teacher": seo.teacher, "logo": theme.logo, "icon": theme.icon, "share_image": theme.share_image,
        "cta": lambda: registry.apply("layout.cta", "", request=request), "person_link": person_link,
        "theme_css": theme.sheet_url, "theme_color": lambda: theme.colours(state.current().theme)["ink"],
        "site_codes": lambda: reach.site_codes(request), "measure": lambda: reach.measure(request),
    }
