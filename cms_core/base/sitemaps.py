from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.db.models import Max
from django.urls import reverse

from cms_core import registry

from .models import Page
from .published import filled_categories, published_articles


class Map(Sitemap):
    """Addresses come from SITE_URL, not from the host name the visitor happened to use."""

    def get_domain(self, site=None):
        return settings.SITE_URL.split("://")[1]

    def get_protocol(self, protocol=None):
        return settings.SITE_URL.split("://")[0]

    def lastmod(self, item):
        return item.updated_at


class Lists(Map):
    """The home page and the lists. The first list is the one with the lowest number, see registry.ListPage."""

    def items(self):
        return ["home", *(page.name for page in registry.list_pages())]

    def location(self, item):
        return reverse(item)

    def lastmod(self, item):
        pages = {page.name: page for page in registry.list_pages()}
        return pages.get(item, pages["blog"]).changed()


class Categories(Map):
    def items(self):
        return filled_categories().annotate(updated_at=Max("articles__updated_at")).order_by("order", "id")

    def location(self, item):
        return reverse("blog_category", args=[item.slug])


class Articles(Map):
    def items(self):
        return published_articles().filter(noindex=False)


class Pages(Map):
    def items(self):
        return Page.objects.filter(is_published=True, noindex=False)
