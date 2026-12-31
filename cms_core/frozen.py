"""503 for everybody, staff too, while the operator switches the database (docs/arch/03, section 5). Asks the database nothing."""
import os

from django.conf import settings
from django.http import HttpResponse

PAGE = ('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><title>لطفاً کمی بعد برگردید</title>'
        '<p>سایت چند لحظه برای به‌روزرسانی بسته است.</p></html>')


class FrozenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.STATE_ROOT and os.path.exists(os.path.join(settings.STATE_ROOT, "frozen")):
            # deploy/health.py takes a 503 with these two headers for a site that knows it is closed.
            return HttpResponse(PAGE, status=503, headers={"Retry-After": "60", "Cache-Control": "no-store",
                                                          "Content-Security-Policy": "default-src 'none'"})
        return self.get_response(request)
