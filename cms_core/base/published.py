"""What visitors may see of the articles."""
from django.utils import timezone

from .models import Article, Category


def published_articles():
    return Article.objects.filter(is_published=True, published_at__lte=timezone.now()).select_related("category")


def filled_categories():
    return Category.objects.filter(articles__in=published_articles()).distinct()
