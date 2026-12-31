"""Roles are groups. The ready-made ones are made after `migrate` when they are missing, and never changed afterwards: what a site has,
it keeps. The superuser makes roles of their own, and changes any role, from the rights that the parts of the site offer here.

Two roles are not groups. «مدیر کل» is the superuser flag: everything, and alone with roles, keys, the card number, theme code,
backups and the log. Those are asked by is_superuser in the code and are offered to no role. «دانشجو» is every account without a role.
"""
from django.apps import apps
from django.contrib.auth.models import Group, Permission

ALL, WRITE = "view add change delete", "view add change"
VERBS = {"view": "دیدن", "add": "ساختن", "change": "ویرایش", "delete": "حذف"}

# name: [what it may do, in the words of the form; {model: verbs}; other rights]. The parts of the site add theirs with registry.role.
ROLES = {}
# "academy.view_article": (section, words). Only these can be ticked in a role of one's own.
CATALOGUE = {}


def add(name, models, others=(), what=""):
    role = ROLES.setdefault(name, ["", {}, []])
    role[0] = what or role[0]
    role[1].update({model if isinstance(model, str) else model._meta.label_lower: verbs for model, verbs in models.items()})
    role[2].extend(others)


def offer(section, model, words, verbs=ALL):
    """The rights about every row of a model: «دیدن مقاله‌ها» and so on."""
    label = model if isinstance(model, str) else model._meta.label_lower
    app, name = label.split(".")
    CATALOGUE.update({f"{app}.{verb}_{name}": (section, f"{VERBS[verb]} {words}") for verb in verbs.split()})


def offer_right(section, right, words):
    CATALOGUE[right] = (section, words)


def rights(name):
    """{"academy.view_article", ...}"""
    _, models, others = ROLES[name]
    found = set(others)
    for model, verbs in models.items():
        app, model = model.split(".")
        found |= {f"{app}.{verb}_{model}" for verb in verbs.split()}
    return found


def permissions(wanted, using="default"):
    """The Permission rows of these rights, those that the database has."""
    found = Permission.objects.using(using).select_related("content_type")
    return [row for row in found if f"{row.content_type.app_label}.{row.codename}" in wanted]


def names_of(group):
    return {f"{row.content_type.app_label}.{row.codename}" for row in group.permissions.select_related("content_type")}


def make_missing(sender, using="default", **kwargs):
    """After `migrate`, which calls this once for every app. Only after the last one do the rights of all models exist."""
    if sender != [app for app in apps.get_app_configs() if app.models_module][-1]:
        return
    present = set(Group.objects.using(using).values_list("name", flat=True))
    for name in ROLES:
        if name not in present:
            group = Group.objects.using(using).create(name=name)
            group.permissions.set(permissions(rights(name), using))


def describe(group):
    """What the role does, in words. A ready-made role that differs from its description says so."""
    if group.name not in ROLES:
        return ""
    # Only rights of the catalogue: a database from before the split also holds some under their former names.
    ready = {f"{row.content_type.app_label}.{row.codename}" for row in permissions(rights(group.name))}
    if names_of(group) & set(CATALOGUE) != ready & set(CATALOGUE):
        return "دسترسی‌های این نقش با تعریف آماده فرق دارد. فهرست دقیقش در صفحهٔ «نقش‌ها» است."
    return ROLES[group.name][0]


def may_give(giver):
    """Who gives roles, edits them and invites colleagues. Nobody hands out a right above their own, because only those who have
    every right hand out anything. Asked again when an invitation is used."""
    return bool(giver) and giver.is_active and giver.is_superuser
