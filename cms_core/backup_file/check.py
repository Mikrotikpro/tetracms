"""Does the loaded site answer? Asked in a process whose database and folders are the new ones."""
from django.conf import settings
from django.test import Client
from django.urls import reverse

from cms_core.base.models import Page
from cms_core.base.published import published_articles

from . import container


def addresses():
    found = ["/", reverse("login"), f"/{settings.ADMIN_PATH}/login/"]
    article = published_articles().first()
    page = Page.objects.filter(is_published=True).first()
    return found + [row.get_absolute_url() for row in (article, page) if row]


def check():
    hosts = [host for host in settings.ALLOWED_HOSTS if host != "*"]
    client = Client(HTTP_HOST=hosts[0].lstrip(".") if hosts else "localhost", raise_request_exception=False)
    wrong = []
    for address in addresses():
        response = client.get(address, secure=True, follow=False)
        closed = response.status_code == 503 and response.headers.get("Retry-After")  # the owner's maintenance mode
        if response.status_code not in (200, 302) and not closed:
            wrong.append(f"{address}: {response.status_code}")
    if wrong:
        raise container.Refused("the restored site does not answer: " + ", ".join(wrong))
    return len(addresses())
