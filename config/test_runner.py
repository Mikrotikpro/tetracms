from django.conf import settings
from django.test.runner import DiscoverRunner


class EveryPart(DiscoverRunner):
    """Without a name `manage.py test` looks only into the packages of this folder, and leaves out extensions/ and sites/ without a word."""

    def build_suite(self, test_labels=None, **kwargs):
        return super().build_suite(test_labels or ["cms_core", *settings.PARTS], **kwargs)
