from django.apps import AppConfig


class ExtensionsConfig(AppConfig):
    name = "cms_core.ext"
    label = "cms_ext"
    verbose_name = "افزونه‌ها"

    def ready(self):
        from . import api

        api.register_all()  # last of all apps, so that an extension sees the finished core and cannot stand in front of it
