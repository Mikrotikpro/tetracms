"""Who may watch a course, and which course an article leads to."""
from cms_core.api import may

from .models import ArticleCourse, Course, Lesson

COURSE = ArticleCourse._meta.get_field("course")  # what the form of an article asks for


def may_watch(request, course):
    """Whoever has the course, its teacher, and colleagues whose role includes the lessons. Being a colleague alone opens nothing."""
    return course.is_open_to(request.user) or may(request, "view", Lesson) \
        or course.teacher_id == request.user.pk and may(request, "education.teach_course")


def course_of(article):
    """The course that is shown under the article, or None. A version that is only looked at brings its own."""
    if hasattr(article, "chosen_course"):
        return article.chosen_course
    try:
        return article.course_link.course
    except (ArticleCourse.DoesNotExist, Course.DoesNotExist):  # the second: an older version of the site deleted the course
        return None


def set_course(article, course):
    if course:
        ArticleCourse.objects.update_or_create(article=article, defaults={"course": course})
    else:
        ArticleCourse.objects.filter(article=article).delete()
    article._state.fields_cache.pop("course_link", None)


def about(course):
    """A filter for articles that lead to this course."""
    return {"course_link__course": course}


def with_course(articles):
    return articles.select_related("course_link__course")
