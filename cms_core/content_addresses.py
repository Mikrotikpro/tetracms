"""What the site answers at an address, automatic redirects and the list of addresses that were not found.

Everything here reads the database only; nothing ever makes a request.
"""
import re
from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from django.conf import settings
from django.core.exceptions import SuspiciousOperation, ValidationError
from django.core.files.storage import default_storage
from django.db import connection
from django.db.models import F
from django.http import QueryDict
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone

from cms_core.base.models import Article, Category, OldAddress, Page

from . import registry
from .models import MenuItem, Missing, Redirect, redirect_target

ALIVE, MOVED, HIDDEN, GONE = "alive", "moved", "hidden", "gone"
PLAIN = {"home", "blog", "account", "register", "login", "recover", "sitemap"}  # always there
LIMIT = 500  # rows in the list of missing addresses
NEW_PER_MINUTE = 60
KEEP_FROM = 5  # a row with so many hits is never replaced by a new address
LOCK = 5_404_404


def own(address):
    """The address without our own domain, or None when it leads to another site."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    if not parts.scheme and not parts.netloc:
        return address
    ours = urlsplit(settings.SITE_URL).netloc.lower().removeprefix("www.")
    if parts.scheme in ("http", "https", "") and parts.netloc.lower().removeprefix("www.") == ours:
        return urlunsplit(("", "", parts.path or "/", parts.query, parts.fragment))
    return None


def readable(address):
    """/%D8%A2.../?a=1 becomes /آ.../?a=1, unless that would change its meaning."""
    path, rest = re.fullmatch(r"([^?#]*)(.*)", address, re.S).groups()
    plain = unquote(path)
    return address if re.search(r"[\s\\?#%\x00-\x1f\x7f\ufffd]", plain) else plain + rest


def public_articles():
    return Article.objects.filter(is_published=True, published_at__lte=timezone.now())


def address_of(item):
    return reverse("blog_category", args=[item.slug]) if isinstance(item, Category) else item.get_absolute_url()


def look(path, query="", redirects=True):
    """(state, address): what a visitor without an account gets at a decoded path, and where a moved address ends."""
    if any(ord(letter) < 32 for letter in path):
        return GONE, ""
    if path.startswith(settings.MEDIA_URL):
        try:
            found = default_storage.exists(path.removeprefix(settings.MEDIA_URL))
        except (SuspiciousOperation, OSError, ValueError):
            found = False
        return (ALIVE, path) if found else (GONE, "")
    try:
        match = resolve(path)
    except Resolver404:
        if not path.endswith("/"):
            state, address = look(path + "/", query, False)
            if state in (ALIVE, MOVED):
                return MOVED, address
        return _redirected(path, GONE, redirects)
    if match.namespace:
        return GONE, ""  # the panel is not a page of the site
    slug, name = match.kwargs.get("slug"), match.url_name
    if registry.is_moved(match.func):
        return MOVED, readable(match.func(None, **match.kwargs).url)
    if name == "home" and (target := registry.home().short_link(QueryDict(query))):
        return MOVED, target
    if name in PLAIN or name in {page.name for page in registry.list_pages()}:
        return ALIVE, path
    if name == "article":
        if public_articles().filter(slug=slug).exists() or Page.objects.filter(slug=slug, is_published=True).exists():
            return ALIVE, path
        before = OldAddress.objects.select_related("article").filter(slug=slug, article__in=public_articles()).first()
        if before:
            return MOVED, before.article.get_absolute_url()
        draft = Article.objects.filter(slug=slug).exists() or Page.objects.filter(slug=slug).exists()
        return _redirected(path, HIDDEN if draft else GONE, redirects)
    if name == "blog_category":
        found = Category.objects.filter(slug=match.kwargs["category"]).exists()
    elif place := registry.places().get(name):
        found = place.look(**match.kwargs)
        if found is None:
            return _redirected(path, HIDDEN, redirects)
    else:
        found = False
    return (ALIVE, path) if found else _redirected(path, GONE, redirects)


def _redirected(path, state, redirects):
    row = redirect_for(path) if redirects else None
    return (MOVED, row.destination) if row else (state, "")


def destination(target):
    """The target, or "" when nobody may be sent there. Asked at every use: a row can be written around the form."""
    try:
        redirect_target(target)
        urlsplit(target)
    except (ValidationError, ValueError):
        return ""
    inside = own(target)
    if inside is None:
        return target
    if not re.match(r"/(?![/\\])", inside):
        return ""
    parts = urlsplit(inside)
    # An address of the earlier site is never an end, and asking where it leads could come back here.
    if _is_old(unquote(parts.path), parts.query):
        return ""
    return inside if look(unquote(parts.path), parts.query, redirects=False)[0] == ALIVE else ""


def _is_old(path, query):
    try:
        match = resolve(path)
    except Resolver404:
        return False
    return registry.is_moved(match.func) or match.url_name == "home" and registry.home().is_short_link(QueryDict(query))


def redirect_for(path):
    """The row that answers for a path. Only for addresses where the site itself has nothing to show."""
    other = path[:-1] if path.endswith("/") else path + "/"
    rows = {row.path: row for row in Redirect.objects.filter(path__in=[path, other], is_active=True)}
    row = rows.get(path) or rows.get(other)
    if row:
        row.destination = destination(row.target)
    return row if row and row.destination else None


def led_on(paths):
    """{path: target} of the active redirects from these paths, in one query. For a part that knows its pages by their first address."""
    return dict(Redirect.objects.filter(path__in=paths, is_active=True).values_list("path", "target"))


# ---------- when something moves

def point(model, field, before, after):
    """Rows that lead to the old address lead to the new one, with their ?query or #anchor."""
    for row in model.objects.filter(**{field + "__startswith": before}):
        value = getattr(row, field)
        rest = value[len(before):]
        if value.startswith(before) and rest[:1] in ("", "?", "#"):
            model.objects.filter(pk=row.pk).update(**{field: after + rest})


def moved(item, before):
    """An item had the address `before` until now. Old links keep working and lead straight to the new address."""
    after = address_of(item)
    point(Redirect, "target", before, after)
    point(MenuItem, "url", before, after)
    # Articles remember their old addresses themselves (OldAddress). Something else may live at the old address by now.
    # A redirect that still works there was kept while the item was a draft (see `used`).
    if not isinstance(item, Article) and look(before, redirects=False)[0] != ALIVE and not redirect_for(before):
        Redirect.objects.update_or_create(path=before, defaults={"target": after, "is_active": True})


def used(item):
    """An item is open at its address, so nothing may lead away from there. Returns the redirects that went: [(path, target)].

    While it is a draft or waits for its date they stay, and visitors still arrive somewhere.
    """
    address = address_of(item)
    if look(address, redirects=False)[0] != ALIVE:
        return []
    mine = [address]
    if isinstance(item, Article):
        mine += [f"/{slug}/" for slug in item.old_addresses.values_list("slug", flat=True)]
    rows = Redirect.objects.filter(path__in=mine + [path.rstrip("/") for path in mine])
    gone = list(rows.filter(is_active=True).values_list("path", "target"))
    rows.delete()
    if isinstance(item, Page):
        OldAddress.objects.filter(slug=item.slug).delete()
    return gone


def occupied(model, slug, pk=None):
    """Why something new cannot live at this address, or ""."""
    if model is Category:
        return ""
    if resolve(f"/{slug}/").url_name != "article":
        return "این آدرس را خود سایت لازم دارد. آدرس دیگری بنویسید."
    for other in (Article, Page):
        rows = other.objects.filter(slug=slug)
        found = (rows.exclude(pk=pk) if other is model else rows).first()
        if found:
            return f"این آدرس الان مال {'مقالهٔ' if other is Article else 'صفحهٔ'} «{found}» است. آدرس دیگری بنویسید."
    return ""


def claimed(model, slug, pk=None):
    """Who gets the visitors of this address today although nothing lives there: a question for the writer, or ""."""
    address = reverse("blog_category" if model is Category else "article", args=[slug])
    row = Redirect.objects.filter(path__in=[address, address.rstrip("/")], is_active=True).first()
    if row:
        return f"بازدیدکننده‌های این آدرس الان به {readable(row.target)} فرستاده می‌شوند."
    return remembered(model, slug, pk)


def remembered(model, slug, pk=None):
    """The article that had this address earlier and still gets its visitors, in words, or ""."""
    if model is Category:
        return ""
    before = OldAddress.objects.select_related("article").filter(slug=slug)
    before = (before.exclude(article=pk) if model is Article and pk else before).first()
    return f"این آدرس قبلاً مال مقالهٔ «{before.article}» بوده و هنوز به آن می‌رسد." if before else ""


# ---------- links inside our own texts

class _Links(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.found = []
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        if tag == "a" and (address := dict(attributes).get("href")):
            self.found.append(address.strip())


def inside_links():
    """(item, href, decoded path, query) for every link of a text that leads to our own site."""
    from .content_history import FIELDS

    for model in FIELDS:
        field = model.html_field
        for item in model.objects.only("title", "slug", "is_published", field):
            for href in _Links(getattr(item, field)).found:
                if href.startswith(("#", "{", "%7B")) or (inside := own(href)) is None or re.match(r"[a-z][a-z0-9+.-]*:", inside, re.I):
                    continue
                try:
                    parts = urlsplit(urljoin(address_of(item), inside))
                except ValueError:
                    continue
                yield item, href, unquote(parts.path), parts.query


def broken_links():
    """[{item, href, state, address}] of links that do not lead straight to an open page."""
    known, rows = {}, []
    for item, href, path, query in inside_links():
        if path.startswith((settings.STATIC_URL, settings.MEDIA_URL)):
            continue  # files, not pages
        if (path, query) not in known:
            known[path, query] = look(path, query)
        state, address = known[path, query]
        if state != ALIVE:
            rows.append({"item": item, "href": readable(href), "state": state, "address": address})
    order = [GONE, HIDDEN, MOVED]
    return sorted(rows, key=lambda row: order.index(row["state"]))


def linking_to(item):
    """Our other texts that link to this item, under its present address or an earlier one."""
    mine = {address_of(item).rstrip("/")}
    if isinstance(item, Article):
        mine |= {"/" + slug for slug in item.old_addresses.values_list("slug", flat=True)}
    found = {(type(source), source.pk): source for source, _, path, _ in inside_links() if path.rstrip("/") in mine}
    found.pop((type(item), item.pk), None)
    return list(found.values())


# ---------- addresses that were not found

# Scanners look for these on every site; they were never pages of this one. Below /account/, /pay/ and /learn/ an address tells about a person.
NOISE = re.compile(
    r"/\.|//|\\|^/(captcha/|account/|pay/|learn/|wp-(?!content/uploads/)|cgi-bin|vendor/|phpmyadmin|pma/|actuator|boaform|solr/|owa/|hnap1|api/|graphql|_|apple-touch-icon)"
    r"|\.(php\d?|phtml|aspx?|jspx?|cgi|env|git|sql|bak|old|ini|ya?ml|log|sh|exe|dll|zip|rar|gz|tgz|tar|7z|config|conf|key|pem|js|css|map|txt|json|xml)/?$",
    re.I)


def worth_recording(path):
    return not NOISE.search(path)


def note_missing(path):
    """One hit in the list of missing addresses. Call it in its own transaction."""
    path, now = path[:Missing._meta.get_field("path").max_length], timezone.now()
    if Missing.objects.filter(path=path).update(hits=F("hits") + 1, last_seen=now):
        return
    if Missing.objects.filter(last_seen__gte=now - timedelta(minutes=1)).count() >= NEW_PER_MINUTE or not _alone():
        return
    if Missing.objects.count() < LIMIT:
        Missing.objects.create(path=path, last_seen=now)
        return
    weakest = Missing.objects.filter(hits__lt=KEEP_FROM).order_by("hits", "last_seen").values_list("pk", flat=True).first()
    if weakest:
        Missing.objects.filter(pk=weakest).update(path=path, hits=1, last_seen=now)


def _alone():
    """Counting and adding must not happen twice at once, or the list grows past its limit. Whoever comes second is not counted."""
    if connection.vendor != "postgresql":
        return True
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [LOCK])
        return cursor.fetchone()[0]
