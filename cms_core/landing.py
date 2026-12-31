"""Fixed pages that offer something: a service, the list of the services, a product of our own.

The page itself stays an academy.Page, with everything that pages have. PageLayout holds the ready-made parts around its text.
Other parts of the site join in with filters: "page.context" (every fixed page), "landing.choices", "landing.context", "landing.arts".
"""
import re

from django.core.exceptions import ValidationError
from django.utils.html import escape

from cms_core.base import seo
from cms_core.base.models import Page
from cms_core.base.templatetags.fa import fa
from cms_core.base.published import published_articles

from . import registry, state, texts
from .models import PageLayout

Kind = PageLayout.Kind
FIELDS = ("kind", "short_title", "summary", "teaser", "art", "image", "image_alt", "problems_title", "problems", "deliverables_title", "deliverables", "steps",
          "facts", "questions", "closing", "button_label", "button_url", "related", "order")


# ---------- what there is

def layout_of(page):
    """The ready-made parts of a page, or None for a plain one. An old version of a page brings its own."""
    if hasattr(page, "chosen_layout"):
        return page.chosen_layout
    if "layout" in page._state.fields_cache:  # read together with the page
        return getattr(page, "layout", None)
    return PageLayout.objects.filter(page=page.pk).first() if page.pk else None


def published(kind=None):
    """[PageLayout] of the open pages, read once in a request. Each has .page"""
    rows = state.current().once("cms.landing", lambda: list(
        PageLayout.objects.filter(page__is_published=True).select_related("page").defer("page__body", "problems", "deliverables", "steps", "questions")))
    return [row for row in rows if kind is None or row.kind == kind]


def services():
    return [with_art(row) for row in published(Kind.SERVICE)]


def products():
    return [with_art(row) for row in published(Kind.PRODUCT)]


def projects():
    return [with_art(row) for row in published(Kind.PROJECT)]


def list_page():
    """The open page with the list of the services, or None."""
    return next(iter(published(Kind.LIST)), None)


# ---------- how a page is shown

def arts():
    """{name: (title, template)} of the drawings and pictures of its own that the site offers for pages without a photo from the panel."""
    return registry.apply("landing.arts", {})


def with_art(layout):
    layout.art_template = arts().get(layout.art, ("", ""))[1]
    return layout


def choices():
    """[(group, [(key, title)])] of what a page may recommend."""
    articles = [(f"article-{pk}", title) for pk, title in published_articles().values_list("pk", "title")]
    return registry.apply("landing.choices", [("مقاله‌ها", articles)] if articles else [])


def related(layout):
    """The chosen articles that are open now, in the order of the choice."""
    keys = [key.removeprefix("article-") for key in layout.related or [] if isinstance(key, str) and key.startswith("article-")]
    found = {str(item.pk): item for item in published_articles().filter(pk__in=[key for key in keys if key.isdecimal()])}
    return [found[key] for key in keys if key in found]


# ---------- contact

def phone(site):
    """(address for tel:, the number with Persian digits), or None."""
    number = site.service_phone
    return ("+98" + number[1:] if number.startswith("0") else number, fa(number)) if number else None


def fill(text, site):
    """{service_phone}, {telegram_url} and the like in the text of a page stand for the settings: one change there is enough for all pages.

    Without a telephone number the words that lead to it ("or call: ") leave with it.
    """
    if "{" not in text and "%7B" not in text:
        return text
    text = text.replace("%7B", "{").replace("%7D", "}")
    number = phone(site)
    if number:
        text = text.replace("{service_phone}", f'<a href="tel:{escape(number[0])}"><bdi dir="ltr">{number[1]}</bdi></a>')
    else:
        text = re.sub(r" یا [^.<>{}]{0,40}\{service_phone\}", "", text).replace("{service_phone}", "")
    values = {"service_telegram_url": site.service_telegram_url or site.support_url}
    values |= {name: getattr(site, name) for name in ("support_url", "telegram_url", "youtube_url", "instagram_url", "aparat_url")}
    for name, value in values.items():
        if not value:  # a list entry that would lead nowhere goes
            text = re.sub(r"<li>(?:(?!</li>).)*?\{%s\}.*?</li>\n?" % name, "", text)
        text = text.replace("{%s}" % name, escape(value or "/contact/"))
    return text


def shown_as(page, context):
    """(template, context) of the public page."""
    layout, now = layout_of(page), state.current()
    body = context.get("body") or page.body
    if (filled := fill(body, now.site)) != body:
        context = {**context, "body": filled}
    if not layout:
        return "academy/page.html", context
    product = layout.kind == Kind.PRODUCT
    project = layout.kind == Kind.PROJECT
    context = {
        **context, "layout": with_art(layout), "product": product, "button": layout.button_url or (not product and now.site.service_telegram_url) or now.site.support_url,
        "phone": None if product else phone(now.site), "related": related(layout),
        "top": list_page() if layout.kind == Kind.SERVICE else next(iter(published(Kind.PROJECTS)), None) if project else None,
        "services": [] if product or project or layout.kind == Kind.PROJECTS else [row for row in services() if row.page_id != page.pk],
        "projects": [row for row in projects() if row.page_id != page.pk] if project or layout.kind == Kind.PROJECTS else [],
        "products": products() if layout.kind == Kind.LIST else [],
    }
    if layout.faq:
        context["faq_ld"] = seo.script(seo.faq_page(layout.faq))
    return "academy/landing.html", registry.apply("landing.context", context, layout=layout)


# ---------- versions and the recycle bin hold the parts together with their page

@registry.on("version.stored")
def keep_the_layout(stored, item):
    """Only pages that have ready-made parts get the extra field, so the versions of all others stay as they are."""
    if isinstance(item, Page) and (layout := layout_of(item)):
        (row,), _ = stored
        # An empty new field is left out, so that versions made before it compare as equal.
        row["fields"]["layout"] = {name: getattr(layout, name).name if name == "image" else getattr(layout, name)
                                   for name in FIELDS if name != "facts" or layout.facts}
    return stored


@registry.on("version.fill")
def bring_the_layout(notes, item, stored):
    if not isinstance(item, Page):
        return notes
    item.chosen_layout, values = None, stored.get("layout")
    if values is None:
        return notes
    if not isinstance(values, dict):
        raise ValidationError({"body": "مقدار ذخیره‌شدهٔ بخش‌های آماده خواندنی نیست."})
    layout = PageLayout(**{name: values[name] for name in FIELDS if name in values and name != "image"})
    picture = values.get("image") or ""
    try:
        there = not picture or PageLayout._meta.get_field("image").storage.exists(picture)
    except (OSError, ValueError):
        there = False
    if there:
        layout.image = picture
    else:
        notes.append("فایل عکس این نسخه دیگر روی سرور نیست.")
    layout.clean_fields(exclude=["page", "image"])
    layout.page = item
    item.chosen_layout = layout
    return notes


@registry.on("version.restored")
def store_the_layout(item, stored):
    if isinstance(item, Page) and hasattr(item, "chosen_layout"):
        before, layout = PageLayout.objects.filter(page=item.pk).first(), item.chosen_layout
        del item.chosen_layout
        if layout:
            layout.pk, layout.page_id = before and before.pk, item.pk
            layout.save()
        elif before:
            before.delete()
    return item


texts.add("landing", [
    ("service_problems", "خدمت: تیتر مشکل‌ها", "این‌ها برایت آشناست؟"),
    ("service_deliverables", "خدمت: تیتر کارها", "چه کارهایی انجام می‌دهیم؟"),
    ("service_steps", "خدمت: تیتر مرحله‌ها", "کار قدم به قدم"),
    ("service_button", "خدمت: دکمه", "پیام در تلگرام", 30),
    ("service_free", "خدمت: جملهٔ کنار دکمه دربارهٔ مشاوره (خالی یعنی نباشد)", "مشاورهٔ اولیه رایگان است.", 120),
    ("service_call", "خدمت: نوشتهٔ کنار تلفن", "تماس تلفنی", 30),
    ("service_final", "خدمت: تیتر آخر صفحه، کنار دکمه", "چطور بپرسم؟"),
    ("service_more", "فهرست خدمات: لینک کنار هر خدمت", "بیشتر ببین", 30),
    ("service_others", "پایین هر خدمت: تیتر خدمات دیگر", "خدمات دیگر"),
    ("product_problems", "محصول: تیتر «به درد چه کسی می‌خورد»", "به کار چه کسی می‌آید؟"),
    ("product_deliverables", "محصول: تیتر کارها", "چه کاری انجام می‌دهد؟"),
    ("product_steps", "محصول: تیتر مرحله‌ها", "شروع کار"),
    ("product_button", "محصول: دکمه", "دیدن سایت محصول", 30),
    ("product_final", "محصول: تیتر آخر صفحه، کنار دکمه", "خودت ببین"),
    ("product_label", "بالای نام محصول در فهرست خدمات و صفحهٔ اول", "ساختهٔ خودمان", 40),
    ("project_facts", "پروژه: تیتر مشخصات", "مشخصات پروژه", 40),
    ("project_others", "پایین هر پروژه: تیتر پروژه‌های دیگر", "پروژه‌های دیگر", 40),
    ("landing_questions", "تیتر سؤال‌ها", "سؤال‌های دیگر"),
    ("landing_related", "تیتر مقاله‌های مرتبط", "بیشتر بخوان"),
], "خدمات و محصول", before="account")
