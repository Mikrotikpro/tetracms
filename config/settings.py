import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from cms_core.ext import runtime

BASE_DIR = Path(__file__).resolve().parent.parent

sys.path[:0] = [str(BASE_DIR / "extensions"), str(BASE_DIR / "sites")]
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        if _line.strip() and not _line.lstrip().startswith("#") and "=" in _line:
            _key, _value = _line.split("=", 1)
            os.environ.setdefault(_key.strip(), _value.strip())


def env(name, default=""):
    return os.environ.get(name, default)


def flag(name, default="0"):
    return env(name, default) == "1"


# Off unless asked for, so a forgotten setting can never expose debug pages.
DEBUG = flag("DEBUG")
SECRET_KEY = env("SECRET_KEY") or ("dev-only-key" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("SECRET_KEY is required")
ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else "").split(",") if h]
SITE_URL = env("SITE_URL", "http://127.0.0.1:8766").rstrip("/")
ADMIN_PATH = env("ADMIN_PATH", "panel").strip("/")

INSTALLED_APPS = [
    "config.admin_app.PanelConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django.forms",
    "cms_core.base",
    "cms_core",
    "cms_core.packages.apps.PackagesConfig",
]
# What stands on the core, in this order: a part may only need parts before it. Empty: the core alone.
# This is no switch to turn a part off: once its tables exist it must stay, or deleting a person or an article fails in the database.
# `migrate` refuses that, see cms_core/checks.py.
KNOWN_PARTS = "education sales"
PARTS = env("CMS_PARTS", KNOWN_PARTS).split()
INSTALLED_APPS += PARTS
# Extensions (cms_core/ext). Code is added only from a folder that the host writes; unsigned code only while the owner has set CMS_DEV_MODE
# on the server. CMS_SAFE_MODE=1 starts the site without them.
EXTENSIONS_ROOT = env("EXTENSIONS_ROOT")
EXTENSIONS = []
if EXTENSIONS_ROOT:
    EXTENSIONS = runtime.start(EXTENSIONS_ROOT, env("CMS_EXTENSIONS_STATE") or "current.json", flag("CMS_SAFE_MODE"), BASE_DIR,
                               web=flag("CMS_WEB") and not DEBUG, dev=flag("CMS_DEV_MODE"))
    INSTALLED_APPS += EXTENSIONS
    if EXTENSIONS:
        INSTALLED_APPS += ["cms_core.ext.apps.ExtensionsConfig"]
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"
MIDDLEWARE = [
    # First: while a restore changes the database under the site, nothing below may run.
    "cms_core.frozen.FrozenMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "cms_core.base.middleware.SecurityHeaders",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Last: it needs request.user, and its own answers still get every header above.
    "cms_core.middleware.CmsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "cms_core.base.context.site",
    ]},
}]

if env("DB_NAME"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST", "127.0.0.1"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,  # a restore ends the sessions of the database; without this each worker answers one error
        "TEST": {"CHARSET": "UTF8", "TEMPLATE": "template0"},
    }}
elif DEBUG:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    raise ImproperlyConfigured("DB_NAME is required when DEBUG is off")

# Login throttling must be shared by every worker, so production keeps it in the database.
CACHES = {"default": (
    {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"} if DEBUG
    else {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "cache_table",
          "TIMEOUT": 900, "OPTIONS": {"MAX_ENTRIES": 100_000}}
),
    # Kept public pages (cms_core/speed.py), a minute at most. In the memory of each worker, apart from the counters above.
    "pages": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pages", "TIMEOUT": 60, "OPTIONS": {"MAX_ENTRIES": 200}},
}

AUTH_USER_MODEL = "academy.User"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
     "OPTIONS": {"user_attributes": ("email", "full_name", "mobile")}},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "cms_core.base.forms.StaffPasswordLength"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "account"
LOGOUT_REDIRECT_URL = "home"

LANGUAGE_CODE = "fa"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_TZ = True

STATIC_URL = "/static/"
# The site first: its pictures replace those of the core.
STATICFILES_DIRS = [folder for part in PARTS if (folder := BASE_DIR / "sites" / part / "static").is_dir()] + [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }

PRIVATE_MEDIA_ROOT = Path(env("PRIVATE_MEDIA_ROOT") or BASE_DIR / "private_media")
USE_X_ACCEL = flag("USE_X_ACCEL")
# Unsigned theme packages can be installed only when the owner sets this on the server (packages get signatures in a later stage).
THEME_DEV_MODE = flag("CMS_DEV_MODE")
EXTENSION_DEV_MODE = flag("CMS_DEV_MODE")
# The public keys that signed packages are checked against. A file of the program; the server may name another one (tests do).
TRUST_FILE = Path(env("CMS_TRUST_FILE") or BASE_DIR / "cms_core" / "packages" / "trust.json")
THEME_RAISE = False  # tests: an error of a theme is raised, not hidden behind the built-in look
VIDEO_LINK_SECONDS = 6 * 3600

# Pictures for articles and courses. Public, unlike PRIVATE_MEDIA_ROOT.
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT") or BASE_DIR / "media")
# Payment receipts show bank details, so they live outside every public folder.
RECEIPT_ROOT = Path(env("RECEIPT_ROOT") or BASE_DIR / "private_receipts")
# Copies of the backups that the panel may offer for download. The site only ever reads them.
BACKUP_ROOT = Path(env("BACKUP_ROOT") or BASE_DIR / "private_backups")
# The largest discount, in percent, that staff may give who cannot set prices themselves (the role «فروشنده»).
STAFF_COUPON_MAX = int(env("STAFF_COUPON_MAX") or 20)
# Their other two ceilings: how often such a code may be used, and for how many days it may last. 0 means no ceiling.
STAFF_COUPON_MAX_USES = int(env("STAFF_COUPON_MAX_USES") or 0)
STAFF_COUPON_MAX_DAYS = int(env("STAFF_COUPON_MAX_DAYS") or 0)
# Written by the operator only (docs/arch/03): status of its jobs and the file "frozen". Empty: there is no operator.
STATE_ROOT = env("STATE_ROOT")
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# Dotted path of a function send(mobile, code). Empty means password recovery is switched off.
# A server that was set up before the split still has the former path in its .env.
SMS_BACKEND = env("SMS_BACKEND", "cms_core.base.sms.print_to_console" if DEBUG else "").replace("academy.sms.", "cms_core.base.sms.")
if not DEBUG and SMS_BACKEND.endswith("print_to_console"):
    raise ImproperlyConfigured("Recovery codes must not be written to the log in production")
# Recovery messages a day for the whole site; one number gets at most ten.
SMS_DAILY_LIMIT = int(env("SMS_DAILY_LIMIT") or 200)
KAVENEGAR_API_KEY = env("KAVENEGAR_API_KEY", "")
KAVENEGAR_TEMPLATE = env("KAVENEGAR_TEMPLATE", "")
if SMS_BACKEND.endswith("kavenegar") and not (KAVENEGAR_API_KEY and KAVENEGAR_TEMPLATE):
    raise ImproperlyConfigured("KAVENEGAR_API_KEY and KAVENEGAR_TEMPLATE are required")

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
BEHIND_PROXY = flag("BEHIND_PROXY")
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Start with one day; raise it once HTTPS has proved stable on the server.
    SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "86400"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "academy": {"handlers": ["console"], "level": "INFO"},
        "cms": {"handlers": ["console"], "level": "INFO"},
        **{part: {"handlers": ["console"], "level": "INFO"} for part in [*PARTS, *EXTENSIONS]},
        "django.dispatch": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}
TEST_RUNNER = "config.test_runner.EveryPart"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
