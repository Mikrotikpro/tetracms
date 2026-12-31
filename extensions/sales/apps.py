from django.apps import AppConfig


class SalesConfig(AppConfig):
    name = "sales"
    verbose_name = "فروش"

    def ready(self):
        from . import registration  # noqa: F401
