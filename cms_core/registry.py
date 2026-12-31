"""What the parts of a site tell the core: extensions such as `education`, and the site itself.

The core asks here and never names a part. A part calls register() once, in AppConfig.ready(), through cms_core.api.
Django calls ready() in the order of INSTALLED_APPS. Where two parts answer the same question the later one wins: a site stands on its extensions.
Numbers called `order` say where something stands among the others; the core uses 10, 20, 30 ..., so there is room.
"""
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Kind:
    """A kind of menu link that leads to a fixed place."""

    name: str
    title: str
    address: Callable  # address(state) -> "" hides the item
    order: int = 50
    typed: str = ""  # whoever types this address means this kind
    hidden: Callable | None = None  # hidden(state) -> None or (reason, None or (words, address of the way to change it))


@dataclass(frozen=True)
class ListPage:
    """A page that search engines and visitors must always be able to reach. Its address has the name of its menu kind."""

    name: str
    changed: Callable  # -> date of the last change
    order: int


@dataclass(frozen=True)
class Place:
    """What lives at the addresses with one name."""

    look: Callable  # look(**parts of the address) -> True open, None hidden, False nothing there
    live: Callable | None = None  # -> set of slugs that are open; for menus, which ask often


@dataclass(frozen=True)
class PanelItem:
    model: str
    title: str
    page: str = ""  # the named page to open instead of the plain list
    count: Callable | None = None  # count(request) -> work that waits


@dataclass(frozen=True)
class Home:
    view: Callable
    sections: dict  # field of Theme -> (label, help): what the owner may switch off
    anchors: Callable  # anchors(state) -> ids that the page has now
    person: str  # id of the part about the person behind the site
    short_link: Callable  # short_link(query) -> address that an old "/?p=123" leads to, or None
    is_short_link: Callable  # the same question without the database


RESERVED = {"blog", "account", "static", "media", "captcha", "panel", "preview", "theme"}
_apps, _urls, _moved, _sitemaps, _lists, _kinds, _places = [], [], set(), {}, {}, {}, {}
_personal, _private_files = [], []
_groups, _shortcuts, _panel_urls, _panel_items, _tiles, _notices, _account, _homes, _filters = {}, [], [], [], [], [], [], [], {}


class Registry:
    def __init__(self, app):
        self.app = app

    # ---------- the public site

    def urls(self, patterns, moved=False):
        """Looked up before the one-word addresses of articles, in the order of the parts: a later part cannot take over an address of an earlier one.

        moved=True: addresses of an earlier site. Those are asked first, because an old address may look like a present one. So where another part
        has a pattern they name every address exactly, and each view only answers with a redirect.
        """
        if moved:
            _urls.insert(0, patterns)
            _moved.update(pattern.callback for pattern in patterns)
        else:
            _urls.append(patterns)

    def reserve(self, *words):
        """Words that an article or a page may not use as its address."""
        RESERVED.update(words)

    def sitemap(self, name, sitemap, order):
        _sitemaps[name] = (order, sitemap)

    def list_page(self, name, changed, order):
        _lists[name] = ListPage(name, changed, order)

    def menu_kind(self, name, title, address, **more):
        _kinds[name] = Kind(name, title, address, **more)

    def address(self, name, look, live=None):
        """What lives at the addresses of the url pattern `name`: for menus, redirects and the check of links."""
        _places[name] = Place(look, live)

    def account_section(self, template, context, order=50):
        """A part of /account/. context(request) -> dict for the template."""
        _account.append((order, template, context))

    def home(self, view, sections=None, anchors=lambda state: set(), person="author", short_link=lambda query: None, is_short_link=lambda query: False):
        """Who answers "/". At most one part does."""
        if _homes:
            raise RuntimeError(f"{self.app}: another part answers the home page already")
        _homes.append(Home(view, sections or {}, anchors, person, short_link, is_short_link))

    def texts(self, group, items, title="", before="", after=None):
        """Sentences that the owner may change: items = [(key, label, default)]. With a title a new group, before another one;
        without a title more items in an existing group, after a key ("" = at its beginning, None = at its end)."""
        from . import texts

        texts.add(group, items, title, before, after)

    def words(self, **defaults):
        """Other defaults for texts that exist already, such as the name of the site."""
        from . import texts

        texts.replace(defaults)

    # ---------- content

    def block(self, kind, name, render):
        """One more block of the block editor. render(data) -> HTML, escaping what comes from the person."""
        from . import blocks

        blocks.block(kind, name, render)

    def text_model(self, model, **options):
        """Something with a title and a text: versions, private preview, check of links, places of pictures. See content_history.add_model."""
        from . import content_history

        content_history.add_model(model, **options)

    # ---------- backups

    def personal(self, *models):
        """Rows about people: a backup of "content and settings" leaves them out. A link to a person is left out in every other table by itself."""
        _personal.extend(models)

    def private_files(self, model, field):
        """A column that holds the name of a file below RECEIPT_ROOT. A restore checks it against the files of the backup."""
        _private_files.append((model, field))

    # ---------- people and rights

    def role(self, name, rights, others=(), what=""):
        """Rights for a ready-made role, a new one or one of the core. rights: {model: "view change"}. A `what` replaces the words of the role."""
        from . import roles

        roles.add(name, rights, others, what)

    def offer(self, section, model, words, verbs="view add change delete"):
        """Rights about every row of a model, for the roles that the superuser makes: «دیدن <words>» and so on."""
        from . import roles

        roles.offer(section, model, words, verbs)

    def offer_right(self, section, right, words):
        """One right of its own, "app.codename", with what the role form says about it."""
        from . import roles

        roles.offer_right(section, right, words)

    def own_rows(self, model, path, right, verbs="view add change", publish=""):
        """A narrower right that reaches only the rows of the person. path: from the row to its owner. See cms_core/rights.py."""
        from . import rights

        rights.own_rows(model, path, right, verbs, publish)

    def watch(self, model, *fields):
        """Fields whose old and new value the log keeps. Never a key, a password or a card number."""
        from . import logbook

        name = model._meta.label_lower
        if name in logbook.WATCHED:
            raise RuntimeError(f"the log of {name} is already decided")
        logbook.WATCHED[name] = fields

    # ---------- the panel

    def panel_menu(self, group, items, order=80, after=""):
        """Models in the menu of the panel: items = [PanelItem]. A model that stood elsewhere moves here. after: name of the model before them."""
        for other in _groups.values():
            other["items"] = [old for old in other["items"] if old.model not in {new.model for new in items}]
        place = _groups.setdefault(group, {"order": order, "items": []})
        names = [item.model for item in place["items"]]
        here = names.index(after) + 1 if after in names else len(names)
        place["items"][here:here] = items

    def shortcut(self, title, address, right, order=80):
        """A button on the first page of the panel. address: name of a page; right: "app.right", or None for superusers. Both may be functions."""
        _shortcuts.append((order, title, address, right))

    def panel_urls(self, urls):
        """urls(admin_site) -> patterns, each view wrapped in admin_site.admin_view."""
        _panel_urls.append(urls)

    def panel_items(self, items, order=80):
        """items(request) -> more items for the menu, see areas.py."""
        _panel_items.append((order, items))

    def tile(self, tiles, order=80):
        """tiles(request) -> boxes of the dashboard, see areas.py."""
        _tiles.append((order, tiles))

    def notice(self, notices):
        """notices(request) -> [{"text", "url", "button"}] on top of the dashboard."""
        _notices.append(notices)


def register(app):
    if app in _apps:
        raise RuntimeError(f"{app} is registered already")
    _apps.append(app)
    return Registry(app)


# ---------- filters

def on(name):
    """@on("article.context"): the function gets the value and the named arguments of apply(), and returns the new value."""
    def add(function):
        _filters.setdefault(name, []).append(function)
        return function
    return add


def apply(name, value, **context):
    for function in _filters.get(name, ()):
        value = function(value, **context)
    return value


# ---------- questions of the core

def personal_tables():
    return {model._meta.db_table for model in _personal}


def private_files():
    return list(_private_files)


def _in_order(rows):
    return [row[1:] for row in sorted(rows, key=lambda row: row[0])]


def urls():
    return [pattern for patterns in _urls for pattern in patterns]


def is_moved(view):
    return view in _moved


def sitemaps():
    return {name: sitemap for name, (_, sitemap) in sorted(_sitemaps.items(), key=lambda item: item[1][0])}


def list_pages():
    return sorted(_lists.values(), key=lambda page: page.order)


def kinds():
    """{name: Kind} in the order of the form."""
    return {kind.name: kind for kind in sorted(_kinds.values(), key=lambda kind: kind.order)}


def places():
    return _places


def account_sections():
    return _in_order(_account)


def home():
    return _homes[0] if _homes else Home(None, {}, lambda state: set(), "author", lambda query: None, lambda query: False)


def panel_groups():
    return [(name, group["items"]) for name, group in sorted(_groups.items(), key=lambda item: item[1]["order"])]


def shortcuts():
    return [tuple(value() if callable(value) else value for value in row) for row in _in_order(_shortcuts)]


def panel_urls(admin_site):
    return [pattern for urls in _panel_urls for pattern in urls(admin_site)]


def panel_items(request):
    return [item for (items,) in _in_order(_panel_items) for item in items(request)]


def tiles(request):
    return [box for (boxes,) in _in_order(_tiles) for box in boxes(request)]


def notices(request) -> list[dict[str, Any]]:
    return [notice for found in _notices for notice in found(request)]
