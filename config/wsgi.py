import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["CMS_WEB"] = "1"  # the running site: it loads no extension from a folder that it could write itself (cms_core/ext/runtime.py)
application = get_wsgi_application()
