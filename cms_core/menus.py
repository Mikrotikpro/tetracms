"""Which menu items a visitor sees, and why another one is hidden. No link may lead to a missing page or a hidden section."""
import re
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.functional import cached_property

from cms_core.base.models import Article, Category, OldAddress, Page

from . import registry, state, themes
from .content_addresses import ALIVE, MOVED, look, readable
from .models import MenuItem, menu_address

Kind = MenuItem.Kind
SOCIAL = {Kind.SUPPORT, Kind.TELEGRAM, Kind.YOUTUBE, Kind.INSTAGRAM, Kind.APARAT}


def live_articles():
    return Article.objects.filter(is_published=True, published_at__lte=timezone.now())


class World:
    """What exists on the site now. Each answer costs one query, asked only when an item needs it."""

    def __init__(self, now):
        self.now, self._live = now, {}

    @cached_property
    def anchors(self):
        """Ids of the home page, from the part that shows it."""
        if themes.active():
            return {"main"}  # another theme has its own home page
        return registry.home().anchors(self.now)

    def live(self, name):
        """The open addresses of a part of the site, or None when nobody has told us about this name."""
        place = registry.places().get(name)
        if place and place.live and name not in self._live:
            self._live[name] = place.live()
        return self._live.get(name)

    @cached_property
    def categories(self):
        return set(Category.objects.filter(articles__in=live_articles()).values_list("slug", flat=True))

    @cached_property
    def singles(self):
        return {*live_articles().values_list("slug", flat=True), *Page.objects.filter(is_published=True).values_list("slug", flat=True)}

    def problem(self, address):
        """Why an address of our own must not be linked, or ""."""
        parts = urlsplit(address)
        path = unquote(parts.path)
        if path.startswith((settings.MEDIA_URL, settings.STATIC_URL)):
            return ""
        try:
            match = resolve(path)
        except Resolver404:
            return "چنین صفحه‌ای در سایت نیست."
        if registry.is_moved(match.func):
            return "این آدرس قدیمی است و به صفحهٔ دیگری می‌رود. آدرس تازه را بنویسید."
        if match.url_name == "home" and parts.fragment and parts.fragment not in self.anchors:
            return "این بخش الان در صفحهٔ اول نیست."
        slugs = {"blog_category": lambda: self.categories, "article": lambda: self.singles}.get(match.url_name, lambda: self.live(match.url_name))()
        if slugs is not None and next(iter(match.kwargs.values())) not in slugs:
            return "چنین صفحه‌ای نیست یا هنوز منتشر نشده است."
        return ""


def with_slash(address):
    """"/blog" becomes "/blog/", as the site itself would answer; "#x" belongs to the home page."""
    if address.startswith("#"):
        return "/" + address
    if not address.startswith("/"):
        return address
    parts = urlsplit(address)
    try:
        resolve(unquote(parts.path))
    except Resolver404:
        try:
            resolve(unquote(parts.path) + "/")
        except Resolver404:
            return address
        return parts._replace(path=parts.path + "/").geturl()
    return address


def look_at(item, now, world):
    """(address, "") for an item that may be shown, ("", reason) for one that may not."""
    own = registry.kinds().get(item.kind)
    if own and own.hidden and (why := own.hidden(now)):
        return "", why[0]
    href = with_slash(item.address(now))
    if not href:
        if item.kind == Kind.PAGE:
            return "", "این صفحه هنوز پیش‌نویس است." if item.page else "صفحه‌اش پاک شده است."
        return "", "آدرسش خالی است."
    if item.kind in SOCIAL and href.startswith("http://"):
        href_to_check = "https" + href[4:]
    else:
        href_to_check = href
    # Checked again here: a row can reach the table without the form.
    try:
        menu_address(href_to_check)
    except ValidationError:
        return "", "آدرسش درست نیست."
    if themes.active() and href.startswith(reverse("home") + "#"):
        return "", "قالب فعلی این بخش را ندارد."
    problem = world.problem(href) if item.kind == Kind.URL and href.startswith("/") else ""
    return ("", problem) if problem else (href, "")


def missing_lists(menu):
    """Kinds of the list pages without a link that is seen both on a phone and on a computer."""
    seen = {place: {item.href for item in items} for place, items in menu.items()}
    linked = seen["footer"] | seen["desktop"] & seen["mobile"]
    return [page.name for page in registry.list_pages() if reverse(page.name) not in linked]


def choose():
    """(menu, kinds that the site had to add itself)"""
    now = state.current()
    world, menu = World(now), {}
    for place, items in now.menu.items():
        menu[place] = []
        for item in items:
            item.href, _ = look_at(item, now, world)
            if item.href:
                menu[place].append(item)
    added = missing_lists(menu)
    for kind in added:
        item = MenuItem(place=MenuItem.Place.FOOTER, kind=kind)
        item.href = reverse(kind)
        menu["footer"].append(item)
    return menu, added


def shown():
    return choose()[0]


def tidy(address):
    """What the owner typed as (kind, page, address), or a ValidationError that explains the mistake."""
    address = address.strip()
    host = re.escape(urlsplit(settings.SITE_URL).netloc.removeprefix("www."))
    address = re.sub(rf"^(?:https?://)?(?:www\.)?{host}(?=[/?#]|$)", "", address, flags=re.I) if address else address
    if not address:
        return Kind.HOME, None, ""
    if address.startswith("?"):
        address = "/" + address
    if address.lower().startswith("http://"):
        raise ValidationError("این آدرس با http شروع می‌شود و امن نیست. اگر سایتش https دارد، همان را بنویسید.")
    if re.match(r"[\w-]+(\.[\w-]+)+([/?#]|$)", address):
        raise ValidationError("اول آدرس https:// بگذارید. برای صفحه‌ای از همین سایت، با / شروع کنید، مثل /courses/")
    address = with_slash(address)
    menu_address(address)
    if not address.startswith("/"):
        return Kind.URL, None, address
    for kind in registry.kinds().values():
        if address == kind.typed:
            return kind.name, None, ""
    slug = unquote(address).strip("/")
    page = Page.objects.filter(slug=slug).first()
    if page:  # follows the page when its address changes or it is unpublished
        return Kind.PAGE, page, ""
    moved = OldAddress.objects.filter(slug=slug, article__in=live_articles()).select_related("article").first()
    if moved and not Article.objects.filter(slug=slug).exists():
        address = moved.article.get_absolute_url()
    problem = World(state.current()).problem(address)
    if problem:
        raise ValidationError(problem)
    # The full answer of the site, not only what World knows: it costs queries, so it is asked on saving and not on public pages.
    parts = urlsplit(address)
    found, target = look(unquote(parts.path), parts.query)
    if found == MOVED:
        raise ValidationError(f"این آدرس قدیمی است و به {readable(target)} می‌رود. همان را بنویسید.")
    if found != ALIVE:
        raise ValidationError("در این آدرس صفحه‌ای برای بازدیدکننده نیست. آدرس را از بالای مرورگر کپی کنید.")
    return Kind.URL, None, address
