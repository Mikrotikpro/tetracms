from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_safe

from cms_core.api import apply, published_articles, render_page, seo, settings

from . import videos
from .access import about, may_watch
from .models import Course, Lesson
from .seo import course as course_data


@require_safe
def course_list(request):
    courses, site = list(Course.objects.filter(is_published=True)), settings()
    ld = seo.script(seo.item_list(courses) if courses else None, seo.organization(site), seo.person(site),
                    seo.breadcrumb((seo.brand(), "/"), ("دوره‌ها", reverse("courses"))))
    return render_page(request, None, "academy/course_list.html", {"courses": courses, "ld": ld})


@require_safe
def course_detail(request, slug):
    course = get_object_or_404(Course.objects.prefetch_related("sections__lessons"), slug=slug, is_published=True)
    # Whoever sells courses adds "offer", the template of the box with the button, and "on_sale".
    context = apply("course.context", {
        "course": course, "owned": may_watch(request, course),
        "articles": published_articles().filter(**about(course))[:6],
        "others": Course.objects.filter(is_published=True, noindex=False).exclude(pk=course.pk),
        "audience": [line for line in course.audience.splitlines() if line.strip()],
    }, course=course, request=request)
    site = settings()
    context["ld"] = seo.script(course_data(course, context.get("on_sale", False)), seo.organization(site), seo.person(site), seo.breadcrumb(
        (seo.brand(), "/"), ("دوره‌ها", reverse("courses")), (course.title, course.get_absolute_url())))
    return render_page(request, None, "academy/course.html", context)


def account_courses(request):
    return {"enrollments": request.user.enrollments.select_related("course")}


@login_required
def learn(request, slug):
    course = get_object_or_404(Course, slug=slug)
    if not may_watch(request, course):
        return redirect(course)
    lesson = Lesson.objects.filter(section__course=course).first()
    if not lesson:
        messages.info(request, "درس‌های این دوره هنوز بارگذاری نشده است.")
        return redirect("account")
    return redirect(lesson)


@never_cache
@require_GET
def lesson(request, slug, pk):
    item = get_object_or_404(Lesson.objects.select_related("section__course"), pk=pk, section__course__slug=slug)
    course = item.section.course
    owned = may_watch(request, course)
    if not owned and not (item.is_free and course.is_published):
        return redirect(course) if course.is_published else redirect("home")
    lessons = list(Lesson.objects.filter(section__course=course).select_related("section"))
    here = lessons.index(item)
    return render(request, "academy/lesson.html", {
        "course": course, "lesson": item, "lessons": lessons, "owned": owned,
        "token": videos.make_token(request.user, item) if item.video_path else "",
        "previous": lessons[here - 1] if here else None,
        "following": lessons[here + 1] if here + 1 < len(lessons) else None,
    })


@require_GET
def lesson_video(request, pk):
    item = get_object_or_404(Lesson.objects.select_related("section__course"), pk=pk)
    course = item.section.course
    allowed = may_watch(request, course) or (item.is_free and course.is_published)
    if not allowed or not videos.token_ok(request.GET.get("t", ""), request.user, item):
        raise Http404
    path = item.video_path
    if not path:
        raise Http404
    return videos.serve(request, path)
