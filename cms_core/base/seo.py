"""Structured data for search engines. Only facts that the page itself shows."""
import json
import re

from django.conf import settings
from django.urls import reverse
from django.utils.safestring import mark_safe

from cms_core import registry, state, texts, theme


def brand():
    return state.current().texts["brand"]


def teacher():
    return state.current().texts["teacher"]


def site_description():
    return texts.SLOT.sub(teacher(), state.current().texts["site_description"])


def absolute(path):
    return settings.SITE_URL + path


def person_id():
    """The home page has a part with this id. It must never change: search engines know the person by it."""
    return absolute("/#" + registry.home().person)


def script(*graph):
    text = json.dumps({"@context": "https://schema.org", "@graph": [g for g in graph if g]}, ensure_ascii=False)
    return mark_safe(f'<script type="application/ld+json">{text.replace("<", chr(92) + "u003c")}</script>')


def organization(site):
    return registry.apply("seo.organization", {
        "@type": "Organization", "@id": absolute("/#org"), "name": brand(), "url": absolute("/"),
        "logo": theme.search_logo(),
        **({"alternateName": state.current().texts["brand_latin"]} if state.current().texts["brand_latin"] else {}),
        "sameAs": [u for u in (site.telegram_url, site.youtube_url, site.instagram_url, site.aparat_url) if u],
        "founder": {"@id": person_id()},
    })


def person(site):
    return registry.apply("seo.person", {
        "@type": "Person", "@id": person_id(), "name": teacher(), "jobTitle": state.current().texts["teacher_job"], "url": absolute("/"),
        **({"image": absolute(site.about_image.url)} if site.about_image else {}),
    })


def website():
    latin = state.current().texts["brand_latin"]
    return {"@type": "WebSite", "@id": absolute("/#site"), "name": brand(), **({"alternateName": latin} if latin else {}),
            "url": absolute("/"), "inLanguage": "fa", "publisher": {"@id": absolute("/#org")}}


def breadcrumb(*steps):
    """Each step is (name, path)."""
    return {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": name, "item": absolute(path)} for i, (name, path) in enumerate(steps, 1)]}


def faq_page(pairs):
    """[(question, answer)] as the page shows them, or None. Of a link only its words are told."""
    rows = [(question, re.sub(r"\[([^\[\]]+)\]\([^()\s]+\)", r"\1", answer).strip()) for question, answer in pairs]
    return {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": question, "acceptedAnswer": {"@type": "Answer", "text": answer}}
                                               for question, answer in rows]} if rows else None


def item_list(items):
    return {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i, "url": absolute(item.get_absolute_url())} for i, item in enumerate(items, 1)]}


def web_page(item, kind="WebPage"):
    """A page as the page itself names it: nothing is said here that it does not show."""
    url = absolute(item.get_absolute_url())
    return {"@type": kind, "@id": url, "url": url, "name": item.title, "inLanguage": "fa",
            **({"description": item.meta_description} if item.meta_description else {})}


def fixed_page(item, site):
    """For a fixed page that no part of the site says anything about. The page to write to us also names who is written to."""
    steps = breadcrumb((brand(), "/"), (item.title, item.get_absolute_url()))
    if item.slug != "contact":
        return script(web_page(item), steps)
    return script({**web_page(item, "ContactPage"), "mainEntity": {"@id": absolute("/#org")}}, organization(site), person(site), steps)


def listing(name, path, items):
    """A list of articles, or None while it is empty."""
    return {"@type": "CollectionPage", "@id": absolute(path), "name": name, "inLanguage": "fa", "mainEntity": item_list(items)} if items else None


def article(item):
    url = absolute(item.get_absolute_url())
    return {
        "@type": "BlogPosting", "@id": url + "#article", "headline": item.title, "description": item.meta_description,
        "inLanguage": "fa", "mainEntityOfPage": url, "articleSection": item.category.name,
        "dateModified": item.updated_at.isoformat(),
        **({"datePublished": item.published_at.isoformat()} if item.published_at else {}),
        "author": {"@id": person_id()}, "publisher": {"@id": absolute("/#org")},
        "image": absolute(item.image.url) if item.image else theme.share_image(),
    }


def blog_crumbs(category=None):
    steps = [(brand(), "/"), (state.current().texts["blog_crumb"], reverse("blog"))]
    return steps + [(category.name, reverse("blog_category", args=[category.slug]))] if category else steps
