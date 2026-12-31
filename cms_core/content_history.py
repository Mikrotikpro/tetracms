"""Earlier versions of articles, pages and other texts, the recycle bin, and private preview links."""
from datetime import datetime, timedelta
from types import SimpleNamespace

from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core import serializers, signing
from django.core.exceptions import SuspiciousOperation, ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Cast
from django.db.models.signals import post_save, pre_save
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_safe

from cms_core.base.models import Article, Category, OldAddress, Page

from . import content_addresses as addresses
from . import registry
from .models import MenuItem, PageLayout, Revision

LIMIT = 30
SEO = ("seo_title", "seo_description", "focus_keyword", "noindex")
FIELDS = {}  # model -> only these fields are ever stored or brought back
STAY = {}  # model -> what an old version never brings back: it needs another right, or it is not part of the text
KINDS = {}  # "academy.article" -> model
NAMES, OF, STAYS, SHOW = {}, {}, {}, {}  # model -> its name, the name before a title, what stays when a version returns, how it is shown
LABELS = {
    "title": "عنوان", "slug": "آدرس صفحه", "category": "دسته", "summary": "خلاصه", "body": "متن", "image": "عکس اصلی",
    "image_alt": "توضیح عکس", "video_url": "ویدیو", "seo_title": "عنوان گوگل", "seo_description": "توضیح گوگل",
    "focus_keyword": "کلمهٔ کلیدی", "noindex": "پنهان از گوگل", "is_published": "انتشار", "published_at": "زمان انتشار", "order": "ترتیب",
    "old": "آدرس‌های قدیمی", "layout": "بخش‌های آماده", "blocks": "بلوک‌ها", "tags": "برچسب‌ها",
}
MENU = ("place", "title", "kind", "url", "order", "is_visible")


def revision_key(model):
    """The name of a model in stored versions and preview links. A model that has moved to another app keeps its first one."""
    return getattr(model, "revision_key", None) or model._meta.label_lower


def add_model(model, *, fields, stay, name, of, show, stays=" و زمان آن", labels=None):
    """fields: what a version holds. stay: which of them an old version never brings back, and `stays` says so in words.
    name, of: «دوره», «دورهٔ». show(item) -> (template, context): the normal page of the site for it."""
    FIELDS[model], STAY[model], KINDS[revision_key(model)] = (*fields, *SEO), stay, model
    NAMES[model], OF[model], STAYS[model], SHOW[model] = name, of, stays, show
    LABELS.update(labels or {})
    watch_addresses(model)


def watch_addresses(model):
    pre_save.connect(before_save, sender=model, dispatch_uid="cms.content")
    post_save.connect(after_save, sender=model, dispatch_uid="cms.content")


def snapshot(item):
    """(data, extra). The form of these rows never changes: earlier versions of the site read them too, and `same` compares them whole."""
    row = serializers.serialize("python", [item], fields=FIELDS[type(item)])[0]
    row["model"] = revision_key(type(item))
    # As text here, because the JSON encoder would cut the microseconds.
    row["fields"] = {name: value.isoformat() if isinstance(value, datetime) else value for name, value in row["fields"].items()}
    extra = {}
    if isinstance(item, Article):
        extra = {"old": sorted(item.old_addresses.values_list("slug", flat=True)), "category": item.category.name}
    return registry.apply("version.stored", ([row], extra), item=item)


def fields_of(row):
    """The stored fields, or {} when the row is damaged."""
    try:
        return dict(row.data[0]["fields"])
    except (IndexError, KeyError, TypeError, ValueError):
        return {}


def same(data, other):
    """A form cuts the moment of publishing to the second; that is not a change."""
    return _to_the_second(data) == _to_the_second(other)


def _to_the_second(data):
    try:
        fields = data[0]["fields"]
        return [{**data[0], "fields": {**fields, "published_at": (fields.get("published_at") or "")[:19]}}]
    except (IndexError, KeyError, TypeError):
        return data


def versions(model, pk):
    return Revision.objects.filter(model=revision_key(model), object_id=str(pk), deleted=False)


def keep(item, user=None, at=None):
    """Store the state of an item, unless the last version already has it."""
    data, extra = snapshot(item)
    rows = versions(type(item), item.pk)
    last = rows.first()
    if last and same(last.data, data) and last.extra.get("old") == extra.get("old"):
        return
    now = timezone.now()
    if not at or at > now or (last and at <= last.created_at):
        at = now
    Revision.objects.create(model=revision_key(type(item)), object_id=str(item.pk), title=str(item)[:200],
                            data=data, extra=extra, user=user, created_at=at)
    Revision.objects.filter(pk__in=list(rows.values_list("pk", flat=True)[LIMIT:])).delete()


def changes(row, older):
    """What is different from the version before it, in words."""
    new, old = (fields_of(SimpleNamespace(data=_to_the_second(version.data))) for version in (row, older))
    names = [name for name in LABELS if new.get(name) != old.get(name)]
    if row.extra.get("old") != older.extra.get("old"):
        names.append("old")
    return "، ".join(LABELS[name] for name in names)


# ---------- signals

def before_save(sender, instance, raw=False, **kwargs):
    """The state before a change is kept too, when no version has it yet: the first save, or a change made outside the panel."""
    stored = None if raw or not instance.pk else sender.objects.filter(pk=instance.pk).first()
    instance._address_before = addresses.address_of(stored) if stored else None
    # The model forgets an old address of another article as soon as this one takes it. A draft leaves the way open.
    instance._way_on = None
    if sender is Article and not raw:
        before = OldAddress.objects.select_related("article").filter(slug=instance.slug).exclude(article=instance.pk).first()
        instance._way_on = before and before.article_id
    if stored and sender in FIELDS:
        keep(stored, at=stored.updated_at)


def after_save(sender, instance, raw=False, **kwargs):
    if raw:
        return
    if way_on := getattr(instance, "_way_on", None):
        target = Article.objects.get(pk=way_on).get_absolute_url()
        addresses.Redirect.objects.update_or_create(path=addresses.address_of(instance), defaults={"target": target, "is_active": True})
    instance._released = addresses.used(instance)
    before = getattr(instance, "_address_before", None)
    if before and before != addresses.address_of(instance):
        addresses.moved(instance, before)


def released(item):
    """What the log says about redirects that ended with the last save, or ""."""
    return " ".join(f"آدرس {path} دیگر به {addresses.readable(target)} فرستاده نمی‌شود و مال همین نوشته است."
                    for path, target in getattr(item, "_released", None) or [])


def after_log(sender, instance, created=False, raw=False, **kwargs):
    """The panel writes one line in its log for every save, from a form or from a list, after everything is stored."""
    if raw or not created or instance.action_flag == DELETION or not instance.content_type_id:
        return
    model = instance.content_type.model_class()
    if model in FIELDS and instance.object_id:
        item = model.objects.filter(pk=instance.object_id).first()
        if item:
            keep(item, instance.user)


# ---------- bringing something back

def _exists(field, name):
    try:
        return field.storage.exists(name)
    except (SuspiciousOperation, OSError, ValueError):
        return False


def fill(item, row, skip=()):
    """Copy the known fields of a stored version. Returns what could not be brought back, in words."""
    stored, notes = fields_of(row), []
    for name in FIELDS[type(item)]:
        if name in skip or name not in stored:
            continue
        field, value = item._meta.get_field(name), stored[name]
        try:
            value = field.to_python(value)
            if field.is_relation:
                if value is not None and not field.related_model.objects.filter(pk=value).exists():
                    notes.append(f"«{LABELS[name]}» این نسخه دیگر وجود ندارد.")
                    value = None
                setattr(item, field.attname, value)
                continue
        except (ValidationError, TypeError, ValueError):
            raise ValidationError({name: "مقدار ذخیره‌شده خواندنی نیست."})
        if isinstance(field, models.ImageField) and value and not _exists(field, str(value)):
            notes.append("فایل عکس اصلی این نسخه دیگر روی سرور نیست.")
            continue
        setattr(item, name, value)
    return registry.apply("version.fill", notes, item=item, stored=stored)


@transaction.atomic
def restore(row, slug="", category=None):
    """Make a stored version the present one. (item, notes), or a ValidationError that names the fields to ask for."""
    model, skip = KINDS[row.model], STAY[KINDS[row.model]]
    if not fields_of(row):
        raise ValidationError("این نسخه خواندنی نیست و نمی‌شود آن را برگرداند.")
    if row.deleted:
        if model.objects.filter(pk=row.object_id).exists():
            raise ValidationError("این مورد قبلاً برگشته است.")
        item, skip = model(pk=int(row.object_id)), ()
    else:
        item = model.objects.select_for_update().filter(pk=row.object_id).first()
        if not item:
            raise ValidationError("این مورد حذف شده است. اول آن را از سطل بازیافت برگردانید.")
    notes = fill(item, row, skip)
    if slug and "slug" not in skip:
        item.slug = slug
    if category and model is Article:
        item.category_id = category
    if row.deleted:
        item.is_published = False
    errors = {}
    try:
        item.full_clean()
    except ValidationError as error:
        errors = error.message_dict
    if "slug" not in errors and "slug" not in skip:
        problem = addresses.occupied(model, item.slug, item.pk) or addresses.remembered(model, item.slug, item.pk)
        if problem:
            errors["slug"] = [problem]
    if errors:
        raise ValidationError(errors)
    if not row.deleted and snapshot(item) == snapshot(model.objects.get(pk=item.pk)):
        return item, notes  # the same text is not an update
    own = None if row.deleted else addresses.address_of(model.objects.get(pk=item.pk))
    item.save(force_insert=row.deleted)
    registry.apply("version.restored", item, stored=fields_of(row))
    item._released = [(path, target) for path, target in item._released if target != own]
    if item._released:
        notes.append(released(item))
    for kept in addresses.Redirect.objects.filter(path=addresses.address_of(item), is_active=True):
        notes.append(f"تا وقتی این نوشته منتشر نشده، آدرس {kept.path} بازدیدکننده را به {addresses.readable(kept.target)} می‌فرستد.")
    if row.deleted:
        notes += _bring_back(item, row)
        Revision.objects.filter(model=row.model, object_id=row.object_id, deleted=True).delete()
    return item, notes


def _bring_back(item, row):
    """Old addresses, menu links and the date of the last change of something from the recycle bin."""
    notes, lost = [], []
    if isinstance(item, Article):
        for slug in row.extra.get("old", []):
            taken = (addresses.occupied(Article, slug, item.pk) or OldAddress.objects.filter(slug=slug).exists() or slug == item.slug)
            if taken:
                lost.append(slug)
                continue
            OldAddress.objects.create(slug=slug, article=item)
    if lost:
        notes.append(f"آدرس قدیمی {'، '.join(lost)} حالا جای دیگری استفاده می‌شود و برنگشت.")
    links = 0
    for stored in row.extra.get("menu", []):
        link = MenuItem(**{name: stored[name] for name in MENU if name in stored})
        if link.kind == MenuItem.Kind.PAGE:
            link.page_id = item.pk
        else:
            # A link to a page hides by itself while the page is a draft; a plain address does not.
            link.url, link.is_visible = item.get_absolute_url(), False
        try:
            link.full_clean()
        except ValidationError:
            continue
        link.save()
        links += link.kind != MenuItem.Kind.PAGE
    if links:
        notes.append("لینک منو هم برگشت ولی پنهان است؛ بعد از انتشار، در «منوها» روشنش کنید.")
    if (author := row.extra.get("author")) and get_user_model().objects.filter(pk=author).exists():
        type(item).objects.filter(pk=item.pk).update(author_id=author)
    changed = parse_datetime(row.extra.get("updated_at") or "")
    if changed:
        type(item).objects.filter(pk=item.pk).update(updated_at=changed)
    return notes


# ---------- recycle bin

def menu_links(item):
    here = Q(kind=MenuItem.Kind.URL, url=item.get_absolute_url())
    return MenuItem.objects.filter(here | Q(kind=MenuItem.Kind.PAGE, page=item.pk) if isinstance(item, Page) else here)


@transaction.atomic
def discard(item, user, target=""):
    """Move an article or a page to the recycle bin. With a target, visitors of its addresses go there."""
    item = type(item).objects.get(pk=item.pk)
    keep(item, at=item.updated_at)
    data, extra = snapshot(item)
    links, address = menu_links(item), item.get_absolute_url()
    extra |= {"menu": list(links.values(*MENU)), "updated_at": item.updated_at.isoformat()}
    if getattr(item, "author_id", None):  # not part of the text, so not among the fields of a version
        extra["author"] = item.author_id
    row = Revision.objects.create(model=revision_key(type(item)), object_id=str(item.pk), title=str(item)[:200],
                                  data=data, extra=extra, user=user, deleted=True)
    links.delete()
    item.delete()
    if target:
        addresses.point(addresses.Redirect, "target", address, target)
        for path in [address, *(f"/{slug}/" for slug in extra.get("old", []))]:
            addresses.Redirect.objects.update_or_create(path=path, defaults={"target": target, "is_active": True})
    return row


def mentions(name, rows):
    """Those of the stored versions that contain a file name."""
    return rows.annotate(raw=Cast("data", models.TextField())).filter(raw__contains=name)


@transaction.atomic
def purge(row):
    """Delete something in the recycle bin for ever, with its versions and its own picture, unless anything else shows that."""
    from .content_library import places

    fields, field = fields_of(row), None
    picture = fields.get("image")
    if row.model in KINDS and picture:
        field = KINDS[row.model]._meta.get_field("image")
    elif isinstance(fields.get("layout"), dict) and (picture := fields["layout"].get("image")):
        field = PageLayout._meta.get_field("image")
    Revision.objects.filter(model=row.model, object_id=row.object_id).delete()
    if field and picture not in places() and not mentions(picture, Revision.objects.all()).exists() and _exists(field, picture):
        transaction.on_commit(lambda: field.storage.delete(picture))


# ---------- showing something that is not public

PREVIEW_DAYS = 7
SALT = "cms.content.preview"


def _stamp(item):
    """Changes with every save. The log also counts saves that leave the date of the last change alone."""
    log = LogEntry.objects.filter(content_type=ContentType.objects.get_for_model(item), object_id=str(item.pk))
    return f"{item.updated_at.isoformat()} {log.order_by('-pk').values_list('pk', flat=True).first()}"


def make_token(item):
    item = type(item).objects.get(pk=item.pk)
    return signing.dumps([revision_key(type(item)), item.pk, _stamp(item)], salt=SALT)


def item_of(token):
    try:
        label, pk, stamp = signing.loads(token, salt=SALT, max_age=timedelta(days=PREVIEW_DAYS))
    except (signing.BadSignature, TypeError, ValueError):
        return None
    item = KINDS[label].objects.filter(pk=pk).first() if label in KINDS else None
    return item if item and _stamp(item) == stamp else None


def from_version(row):
    """An unsaved copy that looks like a stored version."""
    model = KINDS[row.model]
    item = model(pk=int(row.object_id), updated_at=row.created_at)
    fill(item, row)
    setattr(item, model.html_field, item.final_html())
    return item


def show(request, item, note):
    """The normal page of the site for something that is not public: no index, no cache, no canonical, og or JSON-LD."""
    item.noindex = item.is_published = True  # on this copy only: the templates then leave all that out
    parent, context = SHOW[type(item)](item)
    response = render(request, "panel/content_preview.html", {**context, "parent": parent, "note": note})
    for name, value in (("X-Robots-Tag", "noindex"), ("Cache-Control", "private, no-store"), ("Referrer-Policy", "no-referrer")):
        response.headers[name] = value
    return response


@require_safe
def preview(request, token):
    item = item_of(token)
    if not item:
        raise Http404
    return show(request, item, "پیش‌نمایش خصوصی است و هنوز منتشر نشده.")
