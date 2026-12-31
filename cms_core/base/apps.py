from django.apps import AppConfig


class BaseConfig(AppConfig):
    name = "cms_core.base"
    label = "academy"  # in every database since the first site, see docs/arch/02-core-split.md
    verbose_name = "آکادمی"
