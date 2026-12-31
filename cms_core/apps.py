from django.apps import AppConfig


class CmsConfig(AppConfig):
    name = "cms_core"
    label = "cms"
    verbose_name = "مدیریت سایت"

    def ready(self):
        from . import checks  # noqa: F401
        from .areas import AREAS
        from .own import the_areas

        for area in AREAS:
            area.ready()
        the_areas()
