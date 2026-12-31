"""What of the database goes into a backup."""
from django.apps import apps
from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.utils.crypto import salted_hmac

from cms_core import registry
from cms_core.ext import runtime

SKIP = {"django_session", "cache_table", "django_migrations"}
# Stored encrypted with the SECRET_KEY of the installation. In the file they stand in clear in secrets.jsonl only: the file is encrypted,
# and another installation has another key. (table, column); the primary key of each is "id".
SECRETS = (("cms_services", "kavenegar_key"), ("cms_services", "telegram_token"), ("cms_staffdevice", "secret"))


def key_check():
    """The same on two installations only when their SECRET_KEY is the same. Some digests, such as backup codes, depend on it."""
    return salted_hmac("cms.backup.key", "check", algorithm="sha256").hexdigest()


def models_by_table():
    return {model._meta.db_table: model for model in apps.get_models(include_auto_created=True) if model._meta.managed}


def personal():
    """Tables that a backup of "content and settings" leaves out."""
    user = apps.get_model(settings.AUTH_USER_MODEL)
    found = {user._meta.db_table, user.groups.through._meta.db_table, user.user_permissions.through._meta.db_table,
             LogEntry._meta.db_table, apps.get_model("cms", "StaffDevice")._meta.db_table}
    found |= registry.personal_tables()
    # What an extension keeps may be about people, or be a key of its own: left out unless it says that a table is neither.
    for ident, entry in runtime.LOADED.items():
        found |= {model._meta.db_table for model in apps.get_app_config(ident).get_models(include_auto_created=True)} - set(entry["public_tables"])
    for table, model in models_by_table().items():
        if any(field.related_model is user and not field.null for field in model._meta.local_fields if field.is_relation):
            found.add(table)
    return found


def links_to_people(model):
    user = apps.get_model(settings.AUTH_USER_MODEL)
    return {field.column for field in model._meta.local_fields if field.is_relation and field.related_model is user}


def public_tables(cursor):
    return [row[0] for row in cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").fetchall()]


def columns(cursor, table):
    return [row[0] for row in cursor.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
        "AND is_generated = 'NEVER' ORDER BY ordinal_position", [table]).fetchall()]
