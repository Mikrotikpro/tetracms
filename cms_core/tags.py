"""Tags of articles: their public pages, the field in the form of an article, and their place in versions."""
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render
from django.utils.text import slugify
from django.views.decorators.http import require_safe

from cms_core.base.models import Article
from cms_core.base.published import published_articles

from . import registry, themes
from .models import ArticleTag, Tag

MOST = 30  # on one article


def of(item):
    """The names of the tags of an article, sorted."""
    if not item.pk:
        return []
    return sorted(Tag.objects.filter(links__article=item.pk).values_list("name", flat=True))


def shown(item):
    """[Tag] to show on the article. A version that is looked at has its own."""
    if hasattr(item, "chosen_tags"):
        return [Tag.objects.filter(name=name).first() or Tag(name=name, slug=address(name)) for name in item.chosen_tags]
    return list(Tag.objects.filter(links__article=item.pk)) if item.pk else []


def address(name):
    return slugify(name, allow_unicode=True)[:55] or "tag"


def named(name):
    """The tag with this name, made when there is none."""
    name = " ".join(name.split())[:40]
    if found := Tag.objects.filter(name__iexact=name).first():
        return found
    base = slug = address(name)
    number = 2
    while Tag.objects.filter(slug=slug).exists():
        slug, number = f"{base}-{number}", number + 1
    return Tag.objects.create(name=name, slug=slug)


def put(item, tags):
    """Exactly these tags on the article."""
    tags = list(tags)[:MOST]
    ArticleTag.objects.filter(article=item.pk).exclude(tag__in=tags).delete()
    have = set(ArticleTag.objects.filter(article=item.pk).values_list("tag_id", flat=True))
    ArticleTag.objects.bulk_create([ArticleTag(article_id=item.pk, tag=tag) for tag in tags if tag.pk not in have])


def look(slug):
    return published_articles().filter(tag_links__tag__slug=slug).exists()


@require_safe
def page(request, slug):
    tag = Tag.objects.filter(slug=slug).first()
    articles = published_articles().filter(tag_links__tag=tag) if tag else None
    if not articles or not articles.exists():
        raise Http404
    rows = Paginator(articles, 12).get_page(request.GET.get("page"))
    return themes.render(request, "tag", "academy/tag.html", {"tag": tag, "page": rows})


@registry.on("article.context")
def tags_of_the_article(context, item):
    return {**context, "tags": shown(item)}


@registry.on("version.stored")
def keep_the_tags(stored, item):
    # A version being brought back has its own tags: comparing it with the present one must see them.
    if isinstance(item, Article) and (names := sorted(item.chosen_tags) if hasattr(item, "chosen_tags") else of(item)):
        (row,), _ = stored
        row["fields"]["tags"] = names
    return stored


@registry.on("version.fill")
def bring_the_tags(notes, item, stored):
    if isinstance(item, Article):
        names = stored.get("tags", [])
        item.chosen_tags = [name for name in names if isinstance(name, str) and name.strip()] if isinstance(names, list) else []
    return notes


@registry.on("version.restored")
def store_the_tags(item, stored):
    if isinstance(item, Article) and hasattr(item, "chosen_tags"):
        names, item.chosen_tags = item.chosen_tags, None
        del item.chosen_tags
        put(item, [named(name) for name in names])
    return item
