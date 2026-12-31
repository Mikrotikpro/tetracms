from django.apps import AppConfig


class EducationConfig(AppConfig):
    name = "education"
    verbose_name = "دوره‌ها"

    def ready(self):
        from . import registration  # noqa: F401
