from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth
from django.contrib.sitemaps.views import sitemap
from django.urls import path

from cms_core import registry

from . import views

urlpatterns = registry.urls() + [
    path("", views.home, name="home"),
    path("account/", views.account, name="account"),
    path("account/register/", views.register, name="register"),
    path("account/login/", views.ThrottledLoginView.as_view(), name="login"),
    path("account/logout/", auth.LogoutView.as_view(), name="logout"),
    path("account/mobile/", views.change_mobile, name="change_mobile"),
    path("account/recover/", views.recover, name="recover"),
    path("account/recover/code/", views.recover_code, name="recover_code"),
    path("captcha/new/", views.captcha_new, name="captcha_new"),
    path("captcha/<str:key>.png", views.captcha_image, name="captcha"),
    path("blog/", views.blog, name="blog"),
    path("blog/<slug:category>/", views.blog, name="blog_category"),
    path("sitemap.xml", sitemap, {"sitemaps": registry.sitemaps()}, name="sitemap"),
    path("robots.txt", views.robots),
]
if settings.DEBUG:  # Nginx serves uploaded pictures in production
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
# Last, because it takes any single word: old and new articles live at the root of the site.
urlpatterns.append(path("<slug:slug>/", views.article, name="article"))
