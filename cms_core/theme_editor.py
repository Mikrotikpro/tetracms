"""The code editor of themes: templates and CSS of a child theme, for the superuser who has the second step on.

What it may and may not do:
- It never changes a theme that is there. It writes the child "<id>_custom", so an update of the parent keeps the changes.
- The names of the files come from the parent, never from the request. No JavaScript and no Python exist in a theme.
- A draft is stored only when the whole child passes the checks of an installed theme, run in a process of its own (theming/sandbox.py).
- Publishing makes a new version and never changes an old one. Going back is one button, and old versions stay in a list.
The built-in look is not a theme package (it runs in Django's engine), so it cannot be edited here.
"""
import hashlib
import json
import time

from django.contrib import admin, messages
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.base import SessionBase
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.test import RequestFactory
from django.urls import Resolver404, resolve, reverse
from django.views.decorators.http import require_safe

from cms_core.base.middleware import policy
from cms_core.base.models import Category, Page
from cms_core.base.published import published_articles

from . import registry, security, themes
from .models import Theme, ThemeDraft, ThemePackage
from .theming import package, sandbox
from .theming.engine import ThemeError

UNLOCKED, HOUR = "code_editor_at", 3600  # the password again, once an hour
KEPT = 20  # published versions of one child
LONGEST_ID = 31


# ---------- who

def may_use(request):
    """The superuser, logged in all the way, with the second step switched on."""
    if not (request.user.is_superuser and security.is_trusted_staff(request)):
        return False
    device = security.device_of(request.user)
    return bool(device) and security.is_verified(request, device)


def unlocked(request):
    return time.time() - request.session.get(UNLOCKED, 0) < HOUR


# ---------- the files

def is_text(path):
    return (path.startswith("templates/") and path.endswith(".html")) or (path.startswith("static/css/") and path.endswith(".css"))


def child_id(base):
    return base + themes.CUSTOM


def bases():
    """[{slug, name}] of the themes that can have a child: the default one and installed themes that are not children."""
    found = [{"slug": themes.DEFAULT, "name": package.manifest(themes.folder_files(themes.DEFAULT), installed_from_zip=False)["name"]}]
    for slug in ThemePackage.objects.order_by("slug").values_list("slug", flat=True).distinct():
        row = themes.newest(slug)
        if row and not slug.endswith(themes.CUSTOM) and not themes.parent_of(row):
            found.append({"slug": slug, "name": row.name})
    return found


def base_of(slug):
    found = next((item for item in bases() if item["slug"] == slug), None)
    if not found or len(child_id(slug)) > LONGEST_ID:
        raise Http404
    return found


def offered(base):
    """{path: text of the parent} of every file the editor knows. A page that the parent does not have starts empty."""
    theirs = themes.parent_files(base)[1]
    found = {path: data.decode("utf-8") for path, data in sorted(theirs.items()) if is_text(path)}
    for name in package.PAGES:
        found.setdefault("templates/" + name, "")
    return found


def published(base):
    """The versions of the child, newest first."""
    rows = ThemePackage.objects.filter(slug=child_id(base)).defer("files")
    return sorted((row for row in rows if package.VERSION.fullmatch(row.version)),
                  key=lambda row: [int(part) for part in row.version.split(".")], reverse=True)


def overrides(base):
    """{path: text} that differ from the parent: the saved draft, else the newest published version."""
    draft = ThemeDraft.objects.filter(base=base).first()
    if draft:
        return dict(draft.files)
    versions = published(base)
    if not versions:
        return {}
    files = themes.unpack(ThemePackage.objects.values_list("files", flat=True).get(pk=versions[0].pk))
    return {path: data.decode("utf-8") for path, data in files.items() if is_text(path)}


def assemble(base, changed, version="0.0.1"):
    """The files of the child."""
    theirs = themes.parent_files(base)[1]
    name = package.manifest(theirs, installed_from_zip=False)["name"]
    manifest = {"id": child_id(base), "name": f"{name[:60]} (ویرایش‌شده)", "version": version, "theme_api": package.API, "parent": base}
    return {"theme.json": json.dumps(manifest, ensure_ascii=False).encode(),
            **{path: text.encode() for path, text in changed.items() if is_text(path)}}


def fingerprint(changed):
    return hashlib.sha256(json.dumps(changed, sort_keys=True).encode()).hexdigest()


def check(base, changed):
    """Why these changes may not be kept, or ""."""
    return sandbox.problem(assemble(base, changed), themes.parent_files(base)[1])


def save(base, path, text):
    """Keeps one file in the draft, or ThemeError and nothing changes."""
    known = offered(base)
    if path not in known:
        raise Http404
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    changed = overrides(base)
    if not text.strip() or text == known[path]:
        changed.pop(path, None)
    else:
        changed[path] = text
    if wrong := check(base, changed):
        raise ThemeError(wrong)
    ThemeDraft.objects.update_or_create(base=base, defaults={"files": changed})


# ---------- publishing

def sample_addresses():
    """One address of every kind of page a theme shows, from what the site really has."""
    found = [("صفحهٔ اول", reverse("home")), ("فهرست آموزش‌ها", reverse("blog"))]
    if article := published_articles().first():
        found.append(("یک مقاله", article.get_absolute_url()))
    if category := Category.objects.order_by("pk").first():
        found.append(("یک دسته", reverse("blog_category", args=[category.slug])))
    if page := Page.objects.filter(is_published=True).order_by("pk").first():
        found.append(("یک صفحه", page.get_absolute_url()))
    return registry.apply("theme.samples", found)  # the parts of the site add their own pages


def rehearse(key):
    """Shows the real pages of the site with the theme `key`, as a visitor without an account. ThemeError when one of them fails:
    the trial with invented data does not reach every branch of a template."""
    for _, address in sample_addresses():
        request = RequestFactory().get(address)
        request.user, request.session, request.is_error = AnonymousUser(), SessionBase(), True
        try:
            match = resolve(address)
        except Resolver404:
            continue
        if match.url_name not in themes.PREVIEWABLE:
            continue
        token = themes._preview.set(key)
        try:
            match.func(request, *match.args, **match.kwargs)
        except Http404:
            pass
        except Exception as error:
            raise ThemeError(f"صفحهٔ {address} با این قالب ساخته نمی‌شود: {str(error)[:200]}") from None
        finally:
            themes._preview.reset(token)


def publish(base, seen):
    """(key, active) of the new version made of the draft whose fingerprint is `seen`."""
    changed_since = "پیش‌نویس بعد از باز کردن این صفحه عوض شده یا منتشر شده است. دوباره نگاهش کنید."
    draft = ThemeDraft.objects.filter(base=base).first()
    if not draft or fingerprint(draft.files) != seen:
        raise ThemeError(changed_since)
    changed = dict(draft.files)
    if wrong := check(base, changed):  # the parent may be newer than on the day of saving
        raise ThemeError(wrong)
    with transaction.atomic():
        now = Theme.objects.select_for_update().filter(pk=1).first() or Theme.load()
        # Gone once it is published, so a second click makes no twin of the version and "back" still means the one before.
        locked = ThemeDraft.objects.select_for_update().filter(base=base).first()
        if not locked or fingerprint(locked.files) != seen:
            raise ThemeError(changed_since)
        locked.delete()
        versions = published(base)
        number = max([int(row.version.rsplit(".", 1)[-1]) for row in versions], default=0) + 1
        files = assemble(base, changed, f"1.0.{number}")
        row = themes.store(package.manifest(files), files)
        key = f"{row.slug}@{row.version}"
        rehearse(key)
        # The look of the site changes only when this theme, or its parent, is what visitors see already.
        active = themes.split(now.package)[0] in (base, child_id(base))
        if active:
            themes.use(key)
        now = Theme.load()
        for old in published(base)[KEPT:]:
            if f"{old.slug}@{old.version}" not in (now.package, now.package_before):
                old.delete()
    return key, active


# ---------- the pages of the panel

def page(request, template, title, status=200, **context):
    response = render(request, template, {**admin.site.each_context(request), "title": title, **context}, status=status)
    # The frame of the preview is on this site; the rest of the panel keeps its rules.
    response["Content-Security-Policy"] = policy("'self' 'unsafe-inline'", "'self' data: blob:", "'self' blob:", frames="'self'")
    return response


def gate(request):
    """None when the editor is open for this request, otherwise the page that says what is missing."""
    if not request.user.is_superuser:
        raise PermissionDenied
    if not may_use(request):
        if request.method == "POST":
            raise PermissionDenied
        return page(request, "panel/theme_code_locked.html", "ویرایشگر کد", two_step=True)
    if not unlocked(request):
        if request.method == "POST" and "password" in request.POST:
            problem = security.password_problem(request, request.POST["password"])
            if not problem:
                request.session[UNLOCKED] = time.time()
                return redirect(request.get_full_path())
            messages.error(request, str(problem))
        return page(request, "panel/theme_code_locked.html", "ویرایشگر کد", two_step=False)
    return None


def list_page(request):
    if stopped := gate(request):
        return stopped
    now = Theme.load().package
    found = [{**item, "versions": len(published(item["slug"])), "draft": ThemeDraft.objects.filter(base=item["slug"]).exists(),
              "active": themes.split(now)[0] in (item["slug"], child_id(item["slug"])), "fits": len(child_id(item["slug"])) <= LONGEST_ID}
             for item in bases()]
    return page(request, "panel/theme_code_list.html", "ویرایشگر کد", themes=found)


def edit_page(request, base):
    if stopped := gate(request):
        return stopped
    found, known = base_of(base), offered(base)
    path = request.GET.get("file", "templates/base.html")
    if path not in known:
        raise Http404
    here = f"{reverse('admin:look_code_edit', args=[base])}?file={path}"
    typed = None
    if request.method == "POST":
        action = request.POST.get("do")
        try:
            if action == "save":
                typed = request.POST.get("text", "")
                save(base, path, typed)
                security.record(request, ThemeDraft.objects.get(base=base), f"پیش‌نویس قالب {base}: {path}")
                messages.success(request, "پیش‌نویس ذخیره شد و همهٔ بررسی‌ها را گذراند. سایت هنوز عوض نشده است.")
                return redirect(here)
            if action == "reset":
                save(base, path, "")
                messages.success(request, "این فایل در پیش‌نویس به حالت قالب اصلی برگشت.")
                return redirect(here)
            if action == "discard":
                ThemeDraft.objects.filter(base=base).delete()
                messages.success(request, "پیش‌نویس کنار گذاشته شد.")
                return redirect(here)
            if action == "publish":
                key, active = publish(base, request.POST.get("seen", ""))
                security.record(request, Theme.load(), f"نسخهٔ تازهٔ قالب منتشر شد: {key}")
                messages.success(request, "منتشر شد و سایت همین نسخه را نشان می‌دهد." if active else
                                 "نسخه ساخته شد. سایت هنوز قالب دیگری را نشان می‌دهد؛ برای دیدن آن، در «قالب‌ها» فعالش کنید.")
                return redirect(here)
        except ThemeError as error:
            messages.error(request, str(error))
    changed = overrides(base)
    now = Theme.load()
    draft = ThemeDraft.objects.filter(base=base).first()
    addresses = sample_addresses()
    shown = request.GET.get("page")
    if shown not in [address for _, address in addresses]:
        shown = addresses[0][1]
    versions = [{"key": f"{row.slug}@{row.version}", "version": row.version, "when": row.installed_at,
                 "active": now.package == f"{row.slug}@{row.version}"} for row in published(base)]
    return page(request, "panel/theme_code.html", f"ویرایشگر کد: {found['name']}", base=base, path=path,
                text=typed if typed is not None else changed.get(path, known[path]),
                files=[{"path": name, "changed": name in changed, "empty": not known[name] and name not in changed} for name in known],
                file_changed=path in changed, draft=draft, seen=fingerprint(draft.files) if draft else "",
                versions=versions, has_before=now.package != now.package_before, addresses=addresses, shown=shown,
                phone=request.GET.get("w") != "desktop", preview=reverse("theme_preview_page", args=[themes.DRAFT + base, shown.lstrip("/")])
                if shown != "/" else reverse("theme_preview", args=[themes.DRAFT + base]))


@require_safe
def draft_file(request, base, path):
    """A stylesheet of the draft, for the preview only."""
    if not may_use(request):
        raise Http404
    text = overrides(base_of(base)["slug"]).get(f"static/{path}")
    return themes.served(path, None if text is None else text.encode(), "private, no-store")
