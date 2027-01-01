"""The assistant in the panel: the live score beside the editor, the report, and the check of the whole site.

Everything here answers 404, or is not there at all, while the assistant is off. Nothing here saves anything, and no warning stops a save.
"""
import re
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib import admin
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import escape, format_html
from django.views.decorators.http import require_POST, require_safe

from cms_core import assistants, blocks, features, registry, rights, seo_assist, state, theme
from cms_core.base import seo
from cms_core.base.html import clean_html, first_text
from cms_core.base.models import Article, Page
from cms_core.base.published import published_articles
from cms_core.base.templatetags.fa import fa
from cms_core.models import PageLayout

KINDS = {"article": (Article, "مقاله"), "page": (Page, "صفحه")}

# What the live score takes: cleaning a text costs more than its length when it is made of very many tags.
MOST_POSTED = 1_500_000  # bytes of the whole request
MOST_TAGS = 8000
LAYOUT = ("summary", "problems_title", "problems", "deliverables_title", "deliverables", "steps", "questions", "closing", "image_alt")


def _sees(user, row):
    return rights.may_row(user, "view", row) or rights.may_row(user, "change", row)


def _opens_report(user):
    return any(rights.may_row(user, verb, model) for model, _ in KINDS.values() for verb in ("view", "change"))


# ---------- what other texts already use

def _used(rows):
    """{title as same(): [(model, pk, name)]} and the same for keywords. rows: what may be named to the person."""
    titles, keywords = {}, {}
    for row in rows:
        one = (type(row), row.pk, row.title)
        titles.setdefault(seo_assist.same(row.seo_title or row.title), []).append(one)
        if row.focus_keyword:
            keywords.setdefault(seo_assist.same(row.focus_keyword), []).append(one)
    return titles, keywords


def _others(used, model, pk):
    """[(value, name of the first other text that has it)]"""
    return [[(value, other[0]) for value, found in table.items() if (other := [name for kind, key, name in found if (kind, key) != (model, pk)])]
            for table in used]


def _nameable(user):
    """Only what the person may open, or what every visitor sees: the warning must not tell of a colleague's draft."""
    fields = ("title", "seo_title", "focus_keyword", "author_id", "is_published")
    public = set(published_articles().values_list("pk", flat=True))
    rows = [row for row in Article.objects.only(*fields) if row.pk in public or _sees(user, row)]
    return rows + [row for row in Page.objects.only(*fields) if row.is_published or _sees(user, row)]


# ---------- a draft from a stored row, or from the form

def _parts(layout):
    """The ready-made parts of a page as HTML, to be judged with its text."""
    html = []
    for heading, points in ((layout.problems_title, layout.problem_list), (layout.deliverables_title, layout.deliverable_list), ("", layout.step_list)):
        if points:
            html.append(f"<h2>{escape(heading)}</h2>" if heading else "")
            html.append("<ul>" + "".join(f"<li>{escape(point['title'])} {escape(point['text'])}</li>" for point in points) + "</ul>")
    if layout.closing:
        html.append(f"<p>{escape(layout.closing)}</p>")
    return "".join(html)


def _draft(item, values, html, image, layout=None):
    article = isinstance(item, Article)
    draft = seo_assist.Draft(article=article, html=html, image=image, summary=values.get("summary", "") if article else "",
                             image_alt=values.get("image_alt", ""), noindex=bool(values.get("noindex")),
                             **{name: values.get(name, "") for name in ("title", "seo_title", "seo_description", "focus_keyword", "slug")})
    if layout:
        draft.summary, draft.faq = layout.summary, layout.faq
        draft.html += _parts(layout)
        draft.image, draft.image_alt = bool(layout.image) or bool(values.get("has_layout_image")), layout.image_alt
    return draft


def stored(item):
    fields = ("title", "seo_title", "seo_description", "focus_keyword", "slug", "noindex")
    values = {name: getattr(item, name) for name in fields}
    article = isinstance(item, Article)
    if article:
        values |= {"summary": item.summary, "image_alt": item.image_alt}
    return _draft(item, values, item.body, bool(article and item.image and not item.video_url), None if article else _layout_of(item))


def _layout_of(page):
    return getattr(page, "layout", None) if page.pk else None


def _posted_layout(data, page):
    """The ready-made parts as the form has them now, not yet saved; the stored ones when the form does not show them."""
    if data.get("layout-TOTAL_FORMS") == "0" or data.get("layout-0-DELETE"):
        return None
    old = _layout_of(page)
    if "layout-0-summary" not in data:
        return old
    layout = PageLayout(**{name: _cut(PageLayout, name, data.get(f"layout-0-{name}", "").replace("\r\n", "\n"), 5000) for name in LAYOUT})
    if old and old.image and not data.get("layout-0-image-clear"):
        layout.image = old.image.name
    return layout


def _cut(model, name, value, otherwise=1000):
    """No longer than the field of the model holds; a text without a length of its own gets a generous one."""
    try:
        most = model._meta.get_field(name).max_length or otherwise
    except FieldDoesNotExist:
        most = otherwise
    return value[:most]


def _too_big(data):
    return any(len(text) > seo_assist.MOST_HTML or text.count("<") + text.lower().count("\\u003c") > MOST_TAGS
               for text in (data.get("body", ""), data.get("blocks_json", "")))


def _posted_html(data):
    if data.get("blocks_json"):
        try:
            return blocks.render(blocks.parse(data["blocks_json"]))
        except ValidationError:
            pass
    return clean_html(data.get("body", ""))


def _preview(item, draft, body, layout):
    title = draft.seo_title or draft.title
    brand = seo.brand()
    # As SeoFields.meta_description makes it: a page is described by its text, never by its ready-made parts.
    text = draft.seo_description or first_text(draft.summary if draft.article and draft.summary else re.sub(r"\{\w+\}", "", body), 155)
    picture = item.image if draft.article else layout and layout.image
    image = picture.url if picture else urlsplit(theme.share_image()).path
    return {"url": f"{settings.SITE_URL}/{draft.slug}/", "host": urlsplit(settings.SITE_URL).netloc, "title": f"{title} | {brand}" if brand else title,
            "social": title, "text": text, "image": image}


@require_POST
def score_view(request):
    if not features.on(features.SEO):
        raise Http404
    length = request.META.get("CONTENT_LENGTH") or "0"
    if not length.isdecimal() or int(length) > MOST_POSTED or _too_big(request.POST):
        return JsonResponse({}, status=413)
    data = request.POST
    model = KINDS.get(data.get("kind"), (None,))[0]
    if not model:
        raise Http404
    pk = data.get("pk", "")
    item = model.objects.filter(pk=pk).first() if pk.isdecimal() and len(pk) <= 18 else None
    if pk and not item:
        raise Http404
    if not (_sees(request.user, item) if item else rights.may_row(request.user, "add", model)):
        raise PermissionDenied
    item = item or model()
    names = ("title", "seo_title", "seo_description", "focus_keyword", "slug", "summary", "image_alt", "video_url", "noindex", "has_layout_image")
    values = {name: _cut(model, name, data.get(name, "")) for name in names}
    video = values["video_url"]
    has = bool(data.get("has_image") or item.pk and getattr(item, "image", None) and not data.get("image-clear"))
    body = _posted_html(data)
    layout = None if model is Article else _posted_layout(data, item)
    draft = _draft(item, values, body, bool(model is Article and has and not video), layout)
    checks = seo_assist.analyze(draft, *_others(_used(_nameable(request.user)), model, item.pk))
    number = seo_assist.score(checks)
    return JsonResponse({
        "score": number, "score_text": fa(number), "level": seo_assist.level(number), "preview": _preview(item, draft, body, layout),
        "groups": [{"title": group, "checks": [{"ok": one.ok, "text": one.text} for one in sorted(checks, key=lambda c: (c.ok, -c.weight)) if one.group == group]}
                   for group in seo_assist.GROUPS]})


# ---------- the editor

def editor(request, response):
    """Puts the assistant into the form of an article or page, in place of the small guide."""
    context = getattr(response, "context_data", None)
    if not context or "adminform" not in context or not features.on(features.SEO):
        return response
    form = context["adminform"].form
    if "seo_title" not in form.fields:  # only looking
        return response
    item = form.instance
    kind = next(name for name, (model, _) in KINDS.items() if isinstance(item, model))
    form.fields["seo_title"].widget.attrs.update({
        "data-assist": reverse("admin:seo_score"), "data-kind": kind, "data-pk": item.pk or ""})
    old = context["media"]
    css = {medium: list(files) for medium, files in old._css.items()}
    css.setdefault("all", []).append("panel/seo-assist.css")
    context["media"] = forms.Media(css=css, js=[*(name for name in old._js if name != "panel/seo.js"), "panel/seo-assist.js"])
    return response


# ---------- the report

def _ready(request):
    """[{"ok": True, False or None (the owner has to decide), "title", "text", "url", "button"}] about the whole site."""
    found, user = [], request.user

    def row(ok, title, text, url="", button="", may=True):
        found.append({"ok": ok, "title": title, "text": text, "url": url if may else "", "button": button})

    llms = assistants.llms(request)
    row(llms.status_code == 200 and b"](" in llms.content, "فایل llms.txt",
        "نقشهٔ کوتاه سایت برای دستیارهای هوش مصنوعی ساخته می‌شود." if b"](" in llms.content else "هنوز چیزی برای نوشتن در آن نیست؛ صفحه یا مقاله‌ای منتشر کنید.",
        reverse("llms"), "دیدن فایل")
    decided = state.current().reach.training in ("yes", "no")
    row(True if decided else None, "قانون ربات‌های هوش مصنوعی",
        "دربارهٔ یادگیری ربات‌ها از نوشته‌ها تصمیم گرفته‌اید." if decided else "هنوز تصمیم نگرفته‌اید که ربات‌ها از نوشته‌ها یاد بگیرند یا نه.",
        reverse("admin:reach_page"), "تنظیم", user.is_superuser)
    count = sum(len(list(sitemap().items())) for sitemap in registry.sitemaps().values())
    row(count > 0, "نقشهٔ سایت (sitemap)", f"{fa(count)} آدرس در نقشهٔ سایت هست.", reverse("sitemap"), "دیدن نقشه")
    length = len(seo.site_description())
    row(50 <= length <= 200, "توضیح سایت",
        "توضیح سایت نوشته شده است." if 50 <= length <= 200 else f"توضیح سایت {fa(length)} حرف است؛ بین ۵۰ تا ۲۰۰ حرف بنویسید.",
        reverse("admin:look_texts"), "متن‌های سایت", user.has_perm("cms.view_text"))
    site = state.current().site
    social = any(getattr(site, name, "") for name in ("telegram_url", "youtube_url", "instagram_url", "aparat_url"))
    row(bool(seo.brand()) and social, "اطلاعات سازمان",
        "نام سایت و نشانی صفحه‌های شما در شبکه‌های اجتماعی ثبت است." if social else "نشانی دست‌کم یک شبکهٔ اجتماعی را بنویسید تا موتورها صاحب سایت را بشناسند.",
        reverse("admin:academy_sitesettings_changelist"), "تنظیمات تماس", user.has_perm("academy.view_sitesettings"))
    return found


@require_safe
def report_view(request):
    if not features.on(features.SEO):
        raise Http404
    if not _opens_report(request.user):
        raise PermissionDenied
    everything = [*Article.objects.all(), *Page.objects.select_related("layout")]
    mine = [item for item in everything if _sees(request.user, item)]
    used = _used(_nameable(request.user))
    rows = []
    for item in mine:
        checks = seo_assist.analyze(stored(item), *_others(used, type(item), item.pk))
        number = seo_assist.score(checks)
        rows.append({"title": item.title, "kind": KINDS[type(item).__name__.lower()][1], "published": item.is_published, "score": number,
                     "level": seo_assist.level(number), "problem": seo_assist.main_problem(checks),
                     "edit": reverse(f"admin:{item._meta.app_label}_{item._meta.model_name}_change", args=[item.pk])})
    rows.sort(key=lambda row: (row["score"], row["title"]))
    return TemplateResponse(request, "panel/seo_report.html", {
        **admin.site.each_context(request), "title": "دستیار سئو و هوش مصنوعی", "page": Paginator(rows, 50).get_page(request.GET.get("p")),
        "ready": _ready(request)})


def panel_urls(admin_site):
    return [path("seo/", admin_site.admin_view(report_view), name="seo_report"),
            path("seo/score/", admin_site.admin_view(score_view), name="seo_score")]


def panel_items(request):
    if not features.on(features.SEO) or not _opens_report(request.user):
        return []
    return [{"group": "نوشته‌ها و صفحه‌ها", "title": "دستیار سئو", "url": reverse("admin:seo_report")}]
