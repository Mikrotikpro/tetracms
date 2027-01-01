"""What this extension tells the core. Read once, when the site starts."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.urls import path, reverse

from cms_core.api import Article, Map, PanelItem, absolute, may, on, register, right_name
from cms_core.api.panel import page_name, panel_address

from . import texts, uploads, views
from .access import about, course_of, set_course, with_course
from .models import Course, Enrollment, Lesson, Section

ALL = "view add change delete"
education = register("education")
education.personal(Enrollment)


def open_courses():
    return Course.objects.filter(is_published=True)


# ---------- addresses

education.urls([
    path("courses/", views.course_list, name="courses"),
    path("courses/<slug:slug>/", views.course_detail, name="course"),
    path("learn/video/<int:pk>/", views.lesson_video, name="lesson_video"),
    path("learn/<slug:slug>/", views.learn, name="learn"),
    path("learn/<slug:slug>/<int:pk>/", views.lesson, name="lesson"),
])
education.reserve("courses", "learn")


def course_at(slug):
    if open_courses().filter(slug=slug).exists():
        return True
    return None if Course.objects.filter(slug=slug).exists() else False


education.address("course", course_at, live=lambda: set(open_courses().values_list("slug", flat=True)))
education.address("learn", course_at)
education.address("lesson", lambda slug, pk: Lesson.objects.filter(pk=pk, section__course__slug=slug, section__course__is_published=True).exists())
education.menu_kind("courses", "دوره‌ها", lambda state: reverse("courses"), order=20, typed="/courses/")
education.list_page("courses", lambda: open_courses().aggregate(last=Max("updated_at"))["last"], order=20)


class Courses(Map):
    def items(self):
        return open_courses().filter(noindex=False)


education.sitemap("courses", Courses, order=20)


@on("robots.private")
def not_for_search_engines(addresses):
    return [addresses[0], "/learn/", *addresses[1:]]


@on("theme.samples")
def pages_to_try(found):
    """For the editors of themes: one address of each kind of page of this part."""
    from .models import Course

    course = Course.objects.filter(is_published=True).order_by("pk").first()
    return [*found, ("دوره‌ها", reverse("courses")), *([("یک دوره", course.get_absolute_url())] if course else [])]


@on("layout.cta")
def button(address, request):
    """The button on top of every page."""
    return reverse("courses")


@on("measure.pages")
def pages_for_statistics(names):
    return names | {"courses", "course"}


@on("speed.pages")
def pages_to_keep(names):
    """The same for every visitor without a session, see cms_core/speed.py. Lessons are not among them."""
    return names | {"courses", "course"}


@on("llms.sections")
def courses_for_assistants(sections):
    """Before the articles."""
    return [sections[0], ("دوره‌ها", [(item.title, absolute(item.get_absolute_url()), item.meta_description) for item in open_courses().filter(noindex=False)]),
            *sections[1:]]


education.account_section("academy/_account_courses.html", views.account_courses, order=10)
education.texts("frame", texts.BUTTON, after="")
education.texts("frame", texts.CURRENCY, after="skip")
education.texts("courses", texts.COURSES, "دوره‌ها", before="account")
education.texts("account", texts.ACCOUNT, after="account_hello")
education.texts("lessons", texts.LESSONS, "درس‌ها", before="blog")
education.texts("blog", texts.ARTICLE, after="article_video")


# ---------- the text of a course: versions, preview, links, pictures

education.text_model(
    Course, name="دوره", of="دورهٔ", stays="، آدرس، ترتیب و قیمت",
    fields=("title", "slug", "summary", "description", "image", "audience", "hours", "lesson_count", "price", "old_price", "is_published", "is_featured", "order"),
    stay={"slug", "price", "old_price", "is_published", "is_featured", "order"},
    show=lambda item: ("academy/course.html", {"course": item, "audience": [line for line in item.audience.splitlines() if line.strip()]}),
    labels={"course": "دورهٔ مرتبط", "description": "توضیح کامل", "audience": "مناسب چه کسی", "hours": "ساعت ویدیو", "lesson_count": "تعداد جلسه",
            "price": "قیمت", "old_price": "قیمت قبلی", "is_featured": "دورهٔ اصلی"})


# ---------- the course under an article

@on("article.rows")
def together(articles):
    return with_course(articles)


@on("article.context")
def course_box(context, item):
    course = course_of(item)
    if not course or not course.is_published:
        return context
    return {**context, "course": course, "parts": [*context.get("parts", []), "academy/_article_course.html"]}


@on("article.related")
def of_the_same_course(related, item, others):
    course = course_of(item)
    if len(related) >= 4 or not course:
        return related
    return related + list(others.filter(**about(course)).exclude(pk__in=[other.pk for other in related])[:4 - len(related)])


# ---------- a course on a page that offers something

@on("landing.choices")
def courses_to_choose(groups):
    courses = [(f"course-{pk}", title) for pk, title in open_courses().values_list("pk", "title")]
    return [*groups, ("دوره‌ها", courses)] if courses else groups


@on("landing.context")
def course_of_the_page(context, layout):
    numbers = [key.removeprefix("course-") for key in layout.related or [] if isinstance(key, str) and key.startswith("course-")]
    course = open_courses().filter(pk__in=[number for number in numbers if number.isdecimal()]).first()
    return {**context, "course": course, "parts": [*context.get("parts", []), "academy/_article_course.html"]} if course else context


@on("version.stored")
def keep_the_course(stored, item):
    """Versions hold the course as they did when it was a column of the article. Older versions of the site read them too."""
    if isinstance(item, Article):
        (row,), extra = stored
        course = course_of(item)
        row["fields"]["course"] = course.pk if course else None
        extra["course"] = course.title if course else ""
    return stored


@on("version.fill")
def bring_the_course(notes, item, stored):
    if not isinstance(item, Article) or "course" not in stored:
        return notes
    number, item.chosen_course = stored["course"], None
    if number is not None:
        try:
            item.chosen_course = Course.objects.filter(pk=number).first()
        except (TypeError, ValueError):
            raise ValidationError({"course": "مقدار ذخیره‌شده خواندنی نیست."})
        if not item.chosen_course:
            notes.append("«دورهٔ مرتبط» این نسخه دیگر وجود ندارد.")
    return notes


@on("version.restored")
def store_the_course(item, stored):
    if hasattr(item, "chosen_course"):
        set_course(item, item.chosen_course)
        del item.chosen_course
    return item


# ---------- the panel

education.role("مدیر", {Course: ALL, Section: ALL, Lesson: ALL, Enrollment: ALL}, what="نوشته‌ها، ظاهر سایت، دوره‌ها و دانشجوها. نه همکارها، نه کلیدها و بکاپ.")
education.watch(Course, "price", "old_price", "teacher")
education.role("مدرس", {}, ["education.teach_course", "cms.own_libraryimage"],
               what="درس‌ها و متن دوره‌هایی که به او سپرده شده. قیمت و انتشار دوره را عوض نمی‌کند؛ دوره‌های دیگران و سفارش‌ها را نمی‌بیند.")
education.own_rows(Course, "teacher", "education.teach_course", "view change")
education.own_rows(Section, "course__teacher", "education.teach_course", "view add change delete")
education.own_rows(Lesson, "section__course__teacher", "education.teach_course", "view add change delete")

SCHOOL = "دوره‌ها و دانشجوها"
education.offer(SCHOOL, Course, "همهٔ دوره‌ها (از جمله قیمت و انتشار)")
education.offer(SCHOOL, Section, "فصل‌های همهٔ دوره‌ها")
education.offer(SCHOOL, Lesson, "درس‌ها و ویدیوهای همهٔ دوره‌ها")
education.offer_right(SCHOOL, "education.teach_course", "تدریس: دوره‌هایی که به او سپرده شده")
education.offer(SCHOOL, Enrollment, "دسترسی دانشجوها به دوره‌ها")
education.panel_menu("دانشجوها", [PanelItem(get_user_model().__name__, "فهرست دانشجوها"), PanelItem("Enrollment", "دوره‌های باز هر دانشجو")], order=20)
education.panel_menu("دوره‌ها", [PanelItem("Course", "دوره‌ها"), PanelItem("Section", "فصل‌ها"), PanelItem("Lesson", "درس‌ها و ویدیوها")], order=30)
education.shortcut("افزودن دوره", page_name(Course, "add"), right_name("add", Course), order=20)
education.panel_urls(uploads.panel_urls)
education.panel_items(uploads.panel_items, order=45)
education.tile(uploads.tiles, order=45)


def open_for_students(request):
    if not may(request.user, "view", Enrollment):
        return []
    return [{"title": Enrollment.objects.count(), "text": "دورهٔ باز برای دانشجوها", "url": panel_address(Enrollment, "changelist")}]


education.tile(open_for_students, order=20)
