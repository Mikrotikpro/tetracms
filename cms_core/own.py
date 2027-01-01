"""What the core itself offers, told in the same way as by the other parts of a site (registry.py)."""
from django.db.models import Max
from django.urls import reverse

from cms_core.base import sitemaps
from cms_core.base.models import Article, Category, Page
from cms_core.base.published import published_articles

from . import blocks, contact, landing, logbook, speed, tags  # noqa: F401  blocks and tags join the versions
from django.urls import path

from .models import Invitation, LibraryImage, Message
from .registry import PanelItem as Item
from .registry import apply, register

ALL, WRITE = "view add change delete", "view add change"
own = register("cms")


# ---------- the public site

own.menu_kind("home", "صفحهٔ اول", lambda state: reverse("home"), order=10, typed="/")
own.menu_kind("blog", "آموزش‌ها", lambda state: reverse("blog"), order=30, typed="/blog/")
own.urls([path("blog/tag/<str:slug>/", tags.page, name="blog_tag"), path("contact-form/", contact.page, name="contact_form")])
own.reserve("contact-form")
own.address("blog_tag", tags.look)
own.address("contact_form", contact.look)
own.menu_kind("contact_form", "فرم تماس", contact.address, order=45, typed="/contact-form/")
own.texts("contact", [("contact_heading", "فرم تماس: تیتر صفحه", "تماس با ما"), ("contact_button", "فرم تماس: دکمه", "فرستادن پیام")],
          title="فرم تماس", before="missing")
own.list_page("blog", lambda: published_articles().aggregate(last=Max("updated_at"))["last"], order=30)
own.sitemap("lists", sitemaps.Lists, order=10)
own.sitemap("categories", sitemaps.Categories, order=30)
own.sitemap("articles", sitemaps.Articles, order=40)
own.sitemap("pages", sitemaps.Pages, order=50)


def show_article(item):
    if not Category.objects.filter(pk=item.category_id).exists():
        item.category = Category(name="بدون دسته", slug="-")
    return "academy/article.html", apply("article.context", {"item": item}, item=item)


own.text_model(
    Article, name="مقاله", of="مقالهٔ", show=show_article, stay={"is_published", "published_at"},
    fields=("title", "slug", "category", "summary", "body", "image", "image_alt", "video_url", "is_published", "published_at"))
own.text_model(
    Page, name="صفحه", of="صفحهٔ", show=lambda item: landing.shown_as(item, {"item": item}), stay={"is_published", "order"},
    fields=("title", "slug", "body", "is_published", "order"))


# ---------- roles

LOOK = {"cms.theme": "view change", "cms.text": "view change", "cms.menuitem": ALL, "academy.sitesettings": "view change"}
TEXTS = {"academy.article": ALL, "academy.page": ALL, "academy.category": ALL, "academy.oldaddress": ALL,
         "cms.libraryimage": ALL, "cms.revision": "view", "cms.redirect": ALL, "cms.missing": "view delete", "cms.tag": ALL}
INBOX = {"cms.message": "view change delete", "cms.contactform": "view change"}
own.role("اپراتور", {"cms.message": "view change"})
own.role("مدیر", {**LOOK, **TEXTS, **INBOX, "academy.user": ALL}, what="نوشته‌ها، ظاهر سایت و کاربرها. نه همکارها، نه کلیدها و بکاپ.")
own.role("نویسنده", {}, ["academy.write_article", "academy.write_page", "cms.own_libraryimage", "academy.view_category"],
         what="نوشتن مقاله، صفحه و عکسِ خودش. منتشر نمی‌کند، حذف نمی‌کند و نوشتهٔ دیگران را نمی‌بیند.")

own.own_rows(Article, "author", "academy.write_article", publish="academy.publish_article")
own.own_rows(Page, "author", "academy.write_page", publish="academy.publish_page")
own.own_rows(LibraryImage, "owner", "cms.own_libraryimage")
own.personal(Invitation)  # names and e-mails of people who have no account yet
own.personal(Message)  # names, phone numbers and words of visitors

logbook.WATCHED.update({"academy.article": ("author",), "academy.page": ("author",)})

CONTENT, LOOKS, PEOPLE = "نوشته‌ها و رسانه", "ظاهر و تنظیمات سایت", "کاربران"
own.offer(CONTENT, Article, "همهٔ مقاله‌ها")
own.offer_right(CONTENT, "academy.write_article", "نوشتن مقالهٔ خودش")
own.offer_right(CONTENT, "academy.publish_article", "انتشار مقالهٔ خودش")
own.offer(CONTENT, Page, "همهٔ صفحه‌ها")
own.offer_right(CONTENT, "academy.write_page", "نوشتن صفحهٔ خودش")
own.offer_right(CONTENT, "academy.publish_page", "انتشار صفحهٔ خودش")
own.offer(CONTENT, "academy.category", "دسته‌ها")
own.offer(CONTENT, "academy.oldaddress", "آدرس‌های قدیمی مقاله‌ها")
own.offer(CONTENT, LibraryImage, "همهٔ عکس‌ها")
own.offer_right(CONTENT, "cms.own_libraryimage", "عکس‌های خودش")
own.offer(CONTENT, "cms.revision", "نسخه‌ها و سطل بازیافت", "view")
own.offer(LOOKS, "cms.theme", "رنگ، لوگو و بخش‌ها", "view change")
own.offer(LOOKS, "cms.text", "متن‌های سایت", "view change")
own.offer(LOOKS, "cms.menuitem", "منوها")
own.offer(LOOKS, "academy.sitesettings", "تماس و متن‌های صفحهٔ اول", "view change")
own.offer(LOOKS, "cms.redirect", "آدرس‌های قدیمی سایت")
own.offer(LOOKS, "cms.missing", "صفحه‌های پیدانشده", "view delete")
own.offer(CONTENT, "cms.tag", "برچسب‌ها")
own.offer(PEOPLE, "cms.message", "پیام‌های فرم تماس", "view change delete")
own.offer(LOOKS, "cms.contactform", "تنظیم فرم تماس", "view change")
own.offer(PEOPLE, "academy.user", "کاربران عادی (نه همکاران)")
own.offer_right(PEOPLE, "cms.export_users", "گرفتن خروجی فهرست کاربران")


# ---------- the panel

own.panel_menu("کاربران", [Item("User", "کاربرها"), Item("Message", "پیام‌های فرم تماس", count=contact.waiting)], order=20)
own.panel_menu("نوشته‌ها و صفحه‌ها", [
    Item("Article", "مقاله‌ها"), Item("Category", "دسته‌ها"), Item("Tag", "برچسب‌ها"), Item("Page", "صفحه‌ها"), Item("LibraryImage", "کتابخانهٔ عکس"),
    Item("Revision", "سطل بازیافت")], order=40)
own.panel_menu("ظاهر سایت", [
    Item("MenuItem", "منوها", "look_menus"), Item("Text", "متن‌های سایت", "look_texts"), Item("Theme", "رنگ، لوگو و بخش‌ها", "look_theme")], order=50)
own.panel_menu("تنظیمات", [
    Item("SiteSettings", "تماس و متن‌های صفحهٔ اول"), Item("Services", "پیامک و تلگرام", "services_settings"),
    Item("Reach", "گوگل، آمار و هوش مصنوعی", "reach_page"), Item("ContactForm", "فرم تماس"),
    Item("Redirect", "آدرس‌های قدیمی"), Item("Missing", "صفحه‌های پیدانشده")], order=60)
own.panel_menu("همکارها", [
    Item("Group", "نقش‌ها"), Item("Invitation", "دعوت همکار"), Item("StaffDevice", "ورود دومرحله‌ای همکارها"), Item("LogEntry", "گزارش کارها")],
    order=70)
own.shortcut("افزودن مقاله", "admin:academy_article_add", ("academy.add_article", "academy.write_article"), order=10)
own.shortcut("منوها", "admin:look_menus", "cms.view_menuitem", order=30)
own.shortcut("ظاهر سایت", "admin:look_theme", "cms.view_theme", order=40)
own.shortcut("متن‌های سایت", "admin:look_texts", "cms.view_text", order=50)
own.shortcut("پیامک و تلگرام", "admin:services_settings", None, order=60)


def drafts(request):
    if not request.user.has_perm("academy.view_article"):
        return []
    return [{"title": Article.objects.filter(is_published=False).count(), "text": "مقالهٔ پیش‌نویس",
             "url": reverse("admin:academy_article_changelist") + "?is_published__exact=0"}]


own.tile(drafts, order=30)
own.tile(contact.tiles, order=20)


def the_areas():
    """Each area of areas.py in its place, so that a part of the site can stand between two of them."""
    from .areas import AREAS

    for number, area in enumerate(AREAS):
        own.panel_urls(area.panel_urls)
        own.panel_items(lambda request, area=area: area.menu(request), order=40 + 10 * number)
        own.tile(lambda request, area=area: area.tiles(request), order=40 + 10 * number)

from .ext import pages as extension_pages  # noqa: E402

own.panel_urls(speed.panel_urls)
own.panel_items(speed.panel_items, order=190)
own.panel_urls(extension_pages.panel_urls)

from . import seo_panel  # noqa: E402

own.panel_urls(seo_panel.panel_urls)
own.panel_items(seo_panel.panel_items, order=45)
own.panel_items(extension_pages.panel_items, order=200)
