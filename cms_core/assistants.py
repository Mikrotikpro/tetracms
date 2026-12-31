"""What search engines and AI assistants read besides the pages: /llms.txt, the rule about training in robots.txt, and IndexNow.

IndexNow tells Bing, Yandex and others at once that a page is new, changed or gone. Google does not take part.
A save in the panel never waits for it and never fails because of it.
"""
import json
import logging
import re
import secrets
from urllib.parse import urlsplit
from urllib.request import Request

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_safe

from cms_core.base import seo, sms
from cms_core.base.models import Category, Page
from cms_core.base.published import published_articles

from . import content_addresses as addresses
from . import registry, state
from .content_history import FIELDS as KINDS

log = logging.getLogger("cms")
INDEXNOW = "https://api.indexnow.org/indexnow"
WAIT = 5
AGAIN = 600  # seconds in which the same address is not sent twice
PER_DAY = 200  # messages, each with one or many addresses

# Robots whose makers say that they collect for training, and that others of theirs do the searching. Google-Extended is left out on purpose:
# it also decides whether Gemini may use a page for an answer.
TRAINERS = ("GPTBot", "ClaudeBot", "CCBot", "Applebot-Extended", "meta-externalagent", "Bytespider")


# ---------- robots.txt and llms.txt

def robots_lines():
    """(lines for everybody, lines for a group of their own). Empty as long as the owner has not decided."""
    training = state.current().reach.training
    if training not in ("yes", "no"):
        return [], []
    own = [*(f"User-agent: {name}" for name in TRAINERS), "Disallow: /", ""] if training == "no" else []
    return [f"Content-Signal: search=yes, ai-input=yes, ai-train={training}"], own


def _plain(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def _link(name, address, words=""):
    name, words = _plain(name).replace("[", "(").replace("]", ")"), _plain(words)
    return f"- [{name}]({address})" + (f": {words}" if words else "")


def entries(items):
    """[(name, address, words)] of things with a page of their own."""
    return [(item.title, seo.absolute(item.get_absolute_url()), item.meta_description) for item in items]


@require_safe
def llms(request):
    """A short map of the site for assistants, made from what is published now. Pages hidden from search engines are not in it."""
    texts, site = state.current().texts, state.current().site
    pages = Page.objects.filter(is_published=True, noindex=False)
    links = [(name, getattr(site, field, "")) for name, field in (
        ("پشتیبانی", "support_url"), ("تلگرام", "telegram_url"), ("یوتیوب", "youtube_url"), ("اینستاگرام", "instagram_url"), ("آپارات", "aparat_url"))]
    facts = [f"- سازنده: {_plain(texts['teacher'])}، {_plain(texts['teacher_job'])}", f"- نشانی: {seo.absolute('/')}"]
    sections = registry.apply("llms.sections", [
        ("صفحه‌ها", entries(pages)),
        ("آموزش‌های رایگان", entries(published_articles().filter(noindex=False))),
        ("راه‌های ارتباط", [(name, address, "") for name, address in links if address]),
    ])
    latin = _plain(texts["brand_latin"])
    lines = [f"# {_plain(texts['brand'])}" + (f" ({latin})" if latin else ""), "", f"> {_plain(registry.apply('llms.summary', seo.site_description()))}", "",
             *registry.apply("llms.facts", facts)]
    for title, rows in sections:
        if rows:
            lines += ["", f"## {_plain(title)}", *(_link(*row) for row in rows)]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


# ---------- IndexNow

def new_key():
    return secrets.token_hex(16)


def _key():
    """The key when sending is on. It is public: it stands in a file of the site."""
    row = state.current().reach
    return row.indexnow_key if row.indexnow and re.fullmatch(r"[0-9a-f]{32}", row.indexnow_key) else ""


def key_address():
    key = _key()
    return seo.absolute(f"/{key}.txt") if key else ""


@require_safe
def key_file(request, key):
    if key != _key():
        raise Http404
    return HttpResponse(key, content_type="text/plain; charset=utf-8")


def may_send():
    """A copy of the site on a computer or without https must not speak for the real one, and nobody is called to a closed site."""
    parts = urlsplit(settings.SITE_URL)
    return bool(_key()) and parts.scheme == "https" and "." in (parts.hostname or "") and not settings.DEBUG and not state.current().services.maintenance


def _post(body):
    """HTTP status, or "connect". Runs in the background too, so it touches neither the database nor the cache."""
    try:
        with sms.urlopen(Request(INDEXNOW, body, {"Content-Type": "application/json; charset=utf-8"}), timeout=WAIT) as answer:
            status = answer.status
    except OSError as error:  # HTTPError is one too
        status = getattr(error, "code", None) or "connect"
    except Exception:
        status = "connect"
    if status not in (200, 202):
        log.warning("indexnow: %s", status)
    return status


def _body(paths):
    key = _key()
    return json.dumps({"host": urlsplit(settings.SITE_URL).netloc, "key": key, "keyLocation": seo.absolute(f"/{key}.txt"),
                       "urlList": [seo.absolute(path) for path in paths]}).encode()


_background = sms.Background(threads=1, waiting=20)


def _one_more():
    """Counts one message against the limit of today."""
    day = timezone.localdate()
    return any(cache.add(f"indexnow-day:{day}:{number}", 1, 25 * 3600) for number in _places(day))


def _places(day):
    taken = cache.get_many([f"indexnow-day:{day}:{number}" for number in range(PER_DAY)])
    return [number for number in range(PER_DAY) if f"indexnow-day:{day}:{number}" not in taken][:20]


def tell(*paths):
    """These addresses have changed. In the background, and quietly when it does not work."""
    try:
        if may_send():
            paths = [path for path in dict.fromkeys(paths) if cache.add(f"indexnow:{path}", 1, AGAIN)]
            if paths and _one_more():
                _background.run(_post, _body(paths))
    except Exception as error:
        log.warning("indexnow not sent: %s", type(error).__name__)


def send_everything():
    """(problem or "", number of addresses): all pages of the sitemap, asked for by the owner, who waits for the answer."""
    if not may_send():
        return "اول «خبر دادن خودکار» را روشن و ذخیره کنید. از نسخهٔ آزمایشی و وقتی سایت بسته است چیزی فرستاده نمی‌شود.", 0
    if not cache.add("indexnow-all", 1, AGAIN):
        return "تازه فرستاده شده است. ده دقیقهٔ دیگر دوباره بزنید.", 0
    if not _one_more():
        return "سهم امروز تمام شده است. فردا دوباره بزنید.", 0
    paths = []
    for sitemap in registry.sitemaps().values():
        found = sitemap()
        paths += [found.location(item) for item in found.items()]
    status = _post(_body(paths[:10_000]))
    if status in (200, 202):
        return "", len(paths[:10_000])
    return {"connect": "سرور سایت به IndexNow وصل نشد. چند دقیقهٔ دیگر دوباره امتحان کنید."}.get(
        status, f"IndexNow آن را نپذیرفت (کد {status}). فایل کلید را در مرورگر باز کنید؛ اگر باز نمی‌شود، مشکل از همان است."), 0


def _live(item):
    """The address at which visitors see this item now, or ""."""
    if item is None or getattr(item, "noindex", False):
        return ""
    address = addresses.address_of(item)
    if isinstance(item, Category):
        return address if published_articles().filter(category=item.pk).exists() else ""
    return address if addresses.look(address, redirects=False)[0] == addresses.ALIVE else ""


def _quietly(function):
    """Only for what has a text and a page of its own. Whatever goes wrong here, the save goes on."""
    def receiver(sender, instance, raw=False, **kwargs):
        if raw or sender is not Category and sender not in KINDS:
            return
        try:
            if may_send():
                with transaction.atomic():
                    function(sender, instance)
        except Exception as error:
            log.warning("indexnow not prepared: %s", type(error).__name__)
    return receiver


@_quietly
def _before(sender, instance):
    instance._was_live = _live(sender.objects.filter(pk=instance.pk).first()) if instance.pk else ""


@_quietly
def _after(sender, instance):
    paths = [path for path in (getattr(instance, "_was_live", ""), _live(instance)) if path]
    if paths:
        transaction.on_commit(lambda: tell(*paths), robust=True)


@_quietly
def _gone(sender, instance):
    address = getattr(instance, "_was_live", "")
    if address:
        transaction.on_commit(lambda: tell(address), robust=True)


@_quietly
def _going(sender, instance):
    instance._was_live = _live(instance)


def watch():
    """For all models, because the parts of the site add theirs later."""
    for signal, receiver in ((pre_save, _before), (post_save, _after), (pre_delete, _going), (post_delete, _gone)):
        signal.connect(receiver, dispatch_uid="cms.indexnow")
