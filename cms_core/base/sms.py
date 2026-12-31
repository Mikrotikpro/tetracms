"""Password recovery codes by SMS.

A key stored in the panel (cms Services) decides alone: switched off there, or unreadable, means off.
Only without such a key do the settings of the server count: SMS_BACKEND is the dotted path of a function
send(mobile, code); academy.sms.kavenegar in production.

Nothing here lets an address or an error text of a provider out: the address holds the key.
"""
import hmac
import json
import logging
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.module_loading import import_string

log = logging.getLogger("academy")
TTL = 300
MAX_TRIES = 5
DAY = 25 * 3600
PER_NUMBER = 10  # messages a day; for the whole site see SMS_DAILY_LIMIT in the settings
WAIT = 10
MAX_ANSWER = 1024 * 1024
KAVENEGAR = "https://api.kavenegar.com"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


urlopen = build_opener(_NoRedirect).open


def _read(response):
    end, body = time.monotonic() + WAIT, b""
    while part := response.read1(65536):
        body += part
        if len(body) > MAX_ANSWER or time.monotonic() > end:
            raise ValueError
    return body


def call(url, data):
    """POST to a provider. Gives (HTTP status, answer as a dict); "connect" when nobody answered, "bad" when the answer makes no sense."""
    try:
        try:
            with urlopen(url, data, timeout=WAIT) as response:
                status, body = getattr(response, "status", 200), _read(response)
        except HTTPError as error:
            status, body = error.code, b"{}"
            try:
                body = _read(error)
                json.loads(body)
            except Exception:  # the code says enough
                body = b"{}"
        answer = json.loads(body)
        return (status, answer) if isinstance(answer, dict) else ("bad", {})
    except OSError as error:
        log.warning("a provider does not answer: %s", type(getattr(error, "reason", error)).__name__)
        return "connect", {}
    except Exception as error:
        log.warning("a provider answers nonsense: %s", type(error).__name__)
        return "bad", {}


class Background:
    """A few threads for messages, so that a slow provider delays nobody. What they run must not touch the database or the cache."""

    def __init__(self, threads=2, waiting=100):
        self.pool = ThreadPoolExecutor(threads, thread_name_prefix="message")
        self.room = threading.BoundedSemaphore(waiting)

    def run(self, function, *args):
        if not self.room.acquire(blocking=False):
            log.error("message dropped: too many are waiting")
            return False
        try:
            self.pool.submit(function, *args).add_done_callback(lambda _: self.room.release())
        except RuntimeError:  # the server is shutting down
            self.room.release()
            return False
        return True


_background = Background()


def _panel():
    """The settings of the panel when a key is stored there, otherwise None."""
    from cms_core import state

    services = state.current().services
    return services if services.kavenegar_key else None


def _panel_account(services):
    """(key, template); the key is "" when it cannot be read any more."""
    from cms_core.crypto import decrypt

    return decrypt(services.kavenegar_key), services.kavenegar_template


def account():
    """Key and template that a test message would use, switched on or not."""
    services = _panel()
    if services:
        return _panel_account(services)
    if settings.SMS_BACKEND.endswith("kavenegar"):
        return settings.KAVENEGAR_API_KEY, settings.KAVENEGAR_TEMPLATE
    return "", ""


def enabled():
    """Can we send codes at all? Every page that offers password recovery asks this."""
    services = _panel()
    if services:
        return services.sms_enabled and all(_panel_account(services))
    return bool(settings.SMS_BACKEND)


def print_to_console(mobile, code):
    print(f"[SMS TEST] {mobile}: {code}", flush=True)


def kavenegar(mobile, code, *account):
    """Send in the background: waiting here would make the answer slower for numbers that have an account."""
    _background.run(_kavenegar, mobile, code, *account)


def _kavenegar(mobile, code, key="", template=""):
    """200, another code of Kavenegar, "connect" or "bad"."""
    url = f"{KAVENEGAR}/v1/{key or settings.KAVENEGAR_API_KEY}/verify/lookup.json"
    data = urlencode({"receptor": mobile, "token": code, "template": template or settings.KAVENEGAR_TEMPLATE}).encode()
    status, answer = call(url, data)
    said = answer.get("return")
    if isinstance(said, dict) and type(said.get("status")) is int:
        status = said["status"]
    elif status == 200:
        status = "bad"
    if status != 200:
        log.error("kavenegar refused the message: %s", status)
    return status


def _take(name, limit):
    """The first free place of today, or None. add() is atomic, so two requests never get the same one."""
    keys = [f"{name}:{n}" for n in range(limit)]
    taken = cache.get_many(keys)
    return next((n for n, key in enumerate(keys) if key not in taken and cache.add(key, 1, DAY)), None)


def may_send(mobile):
    """Counts one message against the limits of today and answers. Call it right before send_code, only for a known number:
    the limit of the site protects the owner's money, and invented numbers must not use it up."""
    day, limit = timezone.localdate(), getattr(settings, "SMS_DAILY_LIMIT", 200)
    if _take(f"sms-number:{day}:{mobile}", PER_NUMBER) is None:
        return False
    place = _take(f"sms-site:{day}", limit)
    if place in (None, limit - 1) and cache.add(f"sms-full:{day}", 1, DAY):
        from cms_core.services import notify_owner

        log.warning("daily sms limit reached: %s", limit)
        notify_owner("پیامک‌های امروز به سقف روزانه رسید. تا فردا کد بازیابی رمز برای کسی فرستاده نمی‌شود.\n"
                     "اگر این تعداد عادی نیست، شاید کسی از صفحهٔ بازیابی رمز سوءاستفاده می‌کند.")
    return place is not None


def _digest(mobile, code):
    return salted_hmac("sms-code", f"{mobile}:{code}", algorithm="sha256").hexdigest()


def send_code(mobile):
    if not enabled():
        return
    code = f"{secrets.randbelow(1_000_000):06}"
    cache.set(f"sms:{mobile}", _digest(mobile, code), TTL)
    try:
        services = _panel()
        if services:
            kavenegar(mobile, code, *_panel_account(services))
        else:
            import_string(settings.SMS_BACKEND)(mobile, code)
    except Exception as error:
        log.error("sms not sent: %s", type(error).__name__)


def check_code(mobile, code):
    expected = cache.get(f"sms:{mobile}")
    if not expected:
        return False
    # add() is atomic, so guesses sent at the same moment cannot share one try.
    if not any(cache.add(f"sms-try:{expected}:{n}", 1, TTL) for n in range(MAX_TRIES)):
        return False
    if not hmac.compare_digest(expected, _digest(mobile, code)):
        return False
    cache.delete(f"sms:{mobile}")
    return True
