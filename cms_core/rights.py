"""The one question about rights.

A right of a model, such as academy.change_article, is about every row. A narrower right, declared with own_rows() below, is about the
rows that belong to the person: a writer's articles, a teacher's courses. A role never narrows what another role gives: whoever has the
wide right has it, whatever else they hold.
"""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied


@dataclass(frozen=True)
class Own:
    path: str  # from the row to its owner: "author", "section__course__teacher"
    right: str  # "academy.write_article"
    verbs: frozenset  # what it allows on own rows
    publish: str = ""  # without this right a published row of one's own is only to see
    live: str = "is_published"


OWN = {}  # "academy.article" -> Own


def own_rows(model, path, right, verbs="view add change", publish=""):
    OWN[model._meta.label_lower] = Own(path, right, frozenset(verbs.split()), publish)


def right_name(action, model):
    """("change", Article) gives "academy.change_article"."""
    return f"{model._meta.app_label}.{action}_{model._meta.model_name}"


def owner_of(row, path):
    """The key of the person the row belongs to, or None."""
    *steps, last = path.split("__")
    for step in steps:
        try:
            row = getattr(row, step)
        except Exception:  # an unsaved row without its parent
            return None
    return getattr(row, f"{last}_id", None)


def full(user, action, model):
    return user.has_perm(right_name(action, model))


def narrow(user, model):
    """The rule for own rows, when this person holds its right; otherwise None."""
    rule = OWN.get(model._meta.label_lower)
    return rule if rule and user.is_active and user.has_perm(rule.right) else None


def may_row(user, action, what):
    """what: a model, or one of its rows."""
    model = what if isinstance(what, type) else type(what)
    if full(user, action, model):
        return True
    rule = narrow(user, model)
    if not rule or action not in rule.verbs:
        return False
    if isinstance(what, type) or what.pk is None:
        return True
    if owner_of(what, rule.path) != user.pk:
        return False
    return not (action in ("change", "delete") and rule.publish and getattr(what, rule.live, False) and not user.has_perm(rule.publish))


def may_publish(user, row):
    """May this person decide whether the public sees it? row: a model or a row."""
    model = row if isinstance(row, type) else type(row)
    new = isinstance(row, type) or row.pk is None
    if full(user, "change", model) or new and full(user, "add", model):
        return True
    rule = narrow(user, model)
    if not rule or not rule.publish or not user.has_perm(rule.publish):
        return False
    return isinstance(row, type) or row.pk is None or owner_of(row, rule.path) == user.pk


def mine(user, rows, action="view"):
    """The rows that this person may see: all of them, their own, or none."""
    model = rows.model
    if full(user, action, model) or action == "view" and full(user, "change", model):
        return rows
    rule = narrow(user, model)
    return rows.filter(**{rule.path: user.pk}) if rule else rows.none()


def may(who, action, what=None):
    """May this person do that? may(request, "view", Article), may(request.user, "cms.view_order_money").

    With a model the question is about every row of it. With a row, the narrower right of its owner counts too.
    who: outside the panel always the request. Then it also counts whether a colleague has finished the whole login; whoever has not
    is an ordinary visitor. Inside the panel, which has asked that at its door, request.user is enough.
    """
    user = getattr(who, "user", who)
    if user is not who:
        from .security import is_trusted_staff

        if not is_trusted_staff(who):
            return False
    if what is None:
        return user.has_perm(action)
    if isinstance(what, type):
        return user.has_perm(right_name(action, what))
    return may_row(user, action, what) or action == "view" and may_row(user, "change", what)


def require(user, action, what):
    if not may(user, action, what):
        raise PermissionDenied
