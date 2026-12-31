"""Counts tries. Every try is a row of its own in the cache, because add() is the only atomic step that every cache has:
two tries at the same moment can never be counted as one.
"""
import hashlib

from django.conf import settings
from django.core.cache import cache

WINDOW = 15 * 60
MOST = 100  # hit() counts no further; no limit that hit() or clear() is used with is higher


def client_ip(request):
    # Nginx overwrites X-Real-IP; without a proxy the header is attacker-controlled, so ignore it.
    if settings.BEHIND_PROXY:
        return request.META.get("HTTP_X_REAL_IP") or request.META["REMOTE_ADDR"]
    return request.META["REMOTE_ADDR"]


def _keys(limit, parts):
    name = "throttle:" + hashlib.sha256("|".join(parts).encode()).hexdigest()
    return [f"{name}:{n}" for n in range(limit)]


def claim(limit, *parts, window=WINDOW):
    """Like take(), but answers with the name of the try, for give_back(), or ""."""
    keys = _keys(limit, parts)
    # Reading first also removes rows that have run out. On such a row two add() at once could both succeed.
    used = cache.get_many(keys)
    return next((key for key in keys if key not in used and cache.add(key, 1, window)), "")


def give_back(claimed):
    cache.delete_many(claimed)


def take(limit, *parts, window=WINDOW):
    """Use up one of the tries. False when none is left, also for tries that arrive at the same moment."""
    return bool(claim(limit, *parts, window=window))


def too_many(limit, *parts):
    return len(cache.get_many(_keys(limit, parts))) >= limit


def hit(*parts, window=WINDOW):
    take(MOST, *parts, window=window)


def clear(*parts):
    cache.delete_many(_keys(MOST, parts))
