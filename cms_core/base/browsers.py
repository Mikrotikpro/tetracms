"""Browsers that have completed a login before.

While somebody guesses the password of an account from many addresses, unknown browsers are refused for that account; the
owner of the account still gets in from a browser named here. The signed cookie only chooses the counter of wrong tries. It
never replaces the password or the second step.
"""
import secrets
import unicodedata

from django.conf import settings
from django.core import signing
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import User

COOKIE = "known"
AGE = 90 * 24 * 3600
MOST = 3  # accounts per browser, such as the owner's own and one for trying things out
SALT = "academy.known-browser"


def login_name(text):
    """The name as Django compares it: a full-width letter or a capital is not another account."""
    return unicodedata.normalize("NFKC", text).strip().lower().replace("\0", "")


def _mark(user):
    # Part of a digest of the password hash: a new password makes every browser unknown.
    return salted_hmac(SALT, user.get_session_auth_hash(), algorithm="sha256").hexdigest()[:20]


def _read(request):
    """The number of the browser, and {user id: mark}."""
    try:
        browser, marks = signing.loads(request.COOKIES.get(COOKIE, ""), salt=SALT, max_age=AGE)
        return browser, marks
    except (signing.BadSignature, ValueError):
        return "", {}


def known(request, email):
    """The number of the browser when it is known for this account, otherwise ""."""
    browser, marks = _read(request)
    user = User.objects.filter(email=email).first() if marks else None
    return browser if user and constant_time_compare(marks.get(str(user.pk), ""), _mark(user)) else ""


def remember(request, response, user):
    browser, marks = _read(request)
    marks.pop(str(user.pk), None)
    marks = {**dict(list(marks.items())[1 - MOST:]), str(user.pk): _mark(user)}
    # The number stays: with a new one, a login to another account would bring five new tries for this one.
    value = signing.dumps([browser or secrets.token_hex(8), marks], salt=SALT)
    response.set_cookie(COOKIE, value, max_age=AGE, httponly=True, samesite="Lax",
                        secure=settings.SESSION_COOKIE_SECURE)
