"""Settings of the setup wizard: the same database and keys as the site, only the addresses of cms_core/setup."""
from config.settings import *  # noqa: F403
from config.settings import BASE_DIR, env, flag

ROOT_URLCONF = "cms_core.setup.urls"
MIDDLEWARE = [
    "cms_core.setup.views.Guard",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [BASE_DIR / "cms_core" / "setup" / "templates"],
              "APP_DIRS": True, "OPTIONS": {"context_processors": ["django.template.context_processors.request"]}}]

SETUP_CODE = env("CMS_SETUP_CODE")
SETUP_DIR = env("CMS_SETUP_DIR")
SETUP_HTTPS = flag("CMS_SETUP_HTTPS")
SETUP_DOMAIN = env("DOMAIN", "localhost")
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", SETUP_DOMAIN]
# Over HTTPS (a domain) or through an SSH tunnel to this computer's own "localhost"; the Guard refuses anything else.
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SETUP_HTTPS
SESSION_COOKIE_AGE = 4 * 3600
CSRF_COOKIE_HTTPONLY = True
# The admin of the site has no address here, so its wishes for middleware do not apply.
SILENCED_SYSTEM_CHECKS = ["admin.E402", "admin.E404", "admin.E408", "admin.E409", "admin.E410"]
