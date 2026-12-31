"""Two-step login, roles, the log of staff actions and exports."""
import logging
import time

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.db.models.signals import post_migrate
from django.urls import path, reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from cms_core.base import throttle
from cms_core.base.browsers import login_name
from cms_core.base.models import User

from . import logbook, roles
from .models import StaffDevice, TwoStepRule

log = logging.getLogger("cms")


def ready():
    user_logged_in.connect(logged_in, dispatch_uid="cms.security")
    user_login_failed.connect(login_failed, dispatch_uid="cms.security")
    post_migrate.connect(roles.make_missing, dispatch_uid="cms.security")
    from . import admin_security  # noqa: F401  registers its admin classes


def panel_urls(admin_site):
    from . import admin_security, two_step

    return [path("security/two-step/", admin_site.admin_view(two_step.page), name="security_two_step"),
            path("security/two-step/rules/", admin_site.admin_view(admin_security.two_step_rules), name="security_two_step_rules")]


def public_urls():
    from . import invitations

    return [path("account/invite/<str:token>/", invitations.page, name="invite")]


def tiles(request):
    return []


def menu(request):
    items = [{"group": "حساب من", "title": "ورود دومرحله‌ای", "url": reverse("admin:security_two_step")}]
    if request.user.is_superuser:
        people, only = reverse("admin:academy_user_changelist"), "is_staff__exact=1"
        # The same address as the list of students, apart from the filter. The pages of one person go by who that person is.
        one = request.resolver_match and request.path.startswith(people) and next(iter(request.resolver_match.kwargs.values()), None)
        if one:
            here = str(one).isdecimal() and User.objects.filter(pk=one, is_staff=True).exists()
        else:
            here = request.path == people and request.GET.get("is_staff__exact") == "1" or \
                request.path.startswith(people) and only in request.GET.get("_changelist_filters", "")
        items.append({"group": "همکارها", "title": "فهرست همکارها", "url": f"{people}?{only}", "here": here})
        items.append({"group": "همکارها", "title": "اجباری کردن ورود دومرحله‌ای", "url": reverse("admin:security_two_step_rules")})
    return items


# ---------- who is in

SINCE, SEEN, MARK, SETUP = "staff_since", "staff_seen", "second_step", "two_step_setup"  # names in the session
LONGEST, IDLE = 12 * 3600, 6 * 3600  # shorter idle time would throw away an article that somebody writes for hours


def logged_in(sender, request, user, **kwargs):
    # login() keeps what the session holds when the same person logs in again, so the second step must be taken back here.
    for name in (MARK, SETUP):
        request.session.pop(name, None)
    request.session[SINCE] = request.session[SEEN] = time.time()
    if user.is_staff:
        record(request, user, "رمز درست بود. کد دوم هنوز وارد نشده." if needs_code(user) else "وارد شد.", user)


def login_failed(sender, credentials, request=None, **kwargs):
    staff = User.objects.filter(email=login_name(credentials.get("username") or ""), is_staff=True).first()
    if staff:
        record_failure(request, staff, "ورود ناموفق: رمز درست نبود.")
    elif request:  # without the name: people type their password there by mistake
        log.warning("login failed ip=%s", logbook.address_of(request))


def record_failure(request, user, text):
    if throttle.take(20, "failures-in-log", str(user.pk), window=24 * 3600):
        record(request, user, text, user)


def is_fresh(request):
    """Staff type their password again after 12 hours, or after 6 hours without use. Buyers keep their long session."""
    now, session = time.time(), request.session
    return now - session.get(SINCE, 0) < LONGEST and now - session.get(SEEN, 0) < IDLE


def device_of(user):
    return StaffDevice.objects.filter(user_id=user.pk, confirmed=True).first()


def needs_code(user):
    """Has this person switched the second step on?"""
    return device_of(user) is not None


def two_step_required(user):
    """Is the second step a must for one of the roles of this person?"""
    roles_of_person = list(user.groups.values_list("pk", flat=True)) + [TwoStepRule.SUPERUSERS] * user.is_superuser
    return TwoStepRule.objects.filter(role__in=roles_of_person).exists()


def must_set_up(user):
    """True for somebody who has to switch the second step on before anything else."""
    return user.is_staff and not needs_code(user) and two_step_required(user)


def mark(request, device):
    """Proof in the session that the second step was done: good for this person, password, device and session only."""
    parts = (request.user.pk, request.user.get_session_auth_hash(), device.pk, device.secret, request.session.session_key)
    return salted_hmac("cms.second-step", "|".join(map(str, parts)), algorithm="sha256").hexdigest()


def is_verified(request, device):
    return constant_time_compare(request.session.get(MARK, ""), mark(request, device))


def may_enter(request):
    """Asked by PanelSite.has_permission about staff who gave the right password. False sends them to the login page."""
    if not is_fresh(request):
        return False
    device = device_of(request.user)
    if device and not is_verified(request, device):
        return False
    if time.time() - request.session[SEEN] > 300:  # not at every request: each change is written to the database
        request.session[SEEN] = time.time()
    return True


def second_step(request):
    """The page that asks for the code, or None. PanelSite.login calls it for GET and POST, so it also takes the answer."""
    from . import two_step

    user = request.user
    if not (user.is_authenticated and user.is_active and user.is_staff and is_fresh(request)):
        return None  # the password comes first
    device = device_of(user)
    return two_step.ask(request, device) if device and not is_verified(request, device) else None


def is_trusted_staff(request):
    """Staff who have finished the whole login. Everybody else is an ordinary visitor, whatever the staff flag says."""
    user = request.user
    return user.is_authenticated and user.is_active and user.is_staff and may_enter(request) and not must_set_up(user)


def close_sessions(user):
    """Logs somebody out everywhere. Returns the number of closed sessions."""
    closed = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()).iterator():
        if session.get_decoded().get("_auth_user_id") == str(user.pk):
            session.delete()
            closed += 1
    return closed


# ---------- shared helpers

class Problem(str):
    """A text to show, with the status that the answer should have."""

    status = 200


class Locked(Problem):
    status = 429


def password_problem(request, password):
    """"Type your password again" before a dangerous action: "" when it is right, otherwise a Persian text to show.

    Five wrong tries in 15 minutes lock it for this person, wherever they are logged in. Answer with the text and its .status (429 when locked).
    Do not raise inside a database transaction after this: the rollback would also take the count back.
    """
    key = ("confirm", str(request.user.pk))
    # Counted before the password is looked at, so that tries sent together cannot slip through.
    if not throttle.take(5, *key):
        return Locked("تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کنید.")
    if not request.user.check_password(password or ""):
        return Problem("رمز درست نیست.")
    throttle.clear(*key)
    return ""


def record(request, obj, text, user=None):
    """One row in the log of staff actions. No secrets and no full card numbers in the text.

    obj is what was changed, or a model class when it is not about one row. The address of the visitor is added here.
    """
    is_class = isinstance(obj, type)
    LogEntry.objects.create(
        user=user or request.user, content_type=ContentType.objects.get_for_model(obj),
        object_id="" if is_class else str(obj.pk or ""),
        object_repr=str(obj._meta.verbose_name_plural if is_class else obj)[:200],
        action_flag=CHANGE, change_message=logbook.with_address(request, text),
    )
