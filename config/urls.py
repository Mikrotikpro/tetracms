from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path(f"{settings.ADMIN_PATH}/", admin.site.urls),
    path("", include("cms_core.urls")),  # first, because the next line takes any single word at the root
    path("", include("cms_core.base.urls")),
]
handler404 = "cms_core.base.views.not_found"
