"""For migrations that take over tables which another app label made. Used by the split of the core, and for tables that stay after its way back."""
from django.db import migrations

WAY_BACK = "Go back with deploy/rollback-split.sql, not with migrate."


class AdoptModel(migrations.CreateModel):
    """CreateModel, unless the table is already there. Refuses a table that lacks a column, and never drops one."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        meta, connection = to_state.apps.get_model(app_label, self.name)._meta, schema_editor.connection
        with connection.cursor() as cursor:
            if meta.db_table not in connection.introspection.table_names(cursor):
                return super().database_forwards(app_label, schema_editor, from_state, to_state)
            there = {column.name for column in connection.introspection.get_table_description(cursor, meta.db_table)}
        missing = {field.column for field in meta.local_concrete_fields} - there
        if missing:
            raise RuntimeError(f"The table {meta.db_table} exists but has no {sorted(missing)}. Nothing was changed.")

    def database_backwards(self, *args):
        raise RuntimeError(WAY_BACK)


class AdoptField(migrations.AddField):
    """AddField, unless the column is there already, from before the way back."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        table, connection = to_state.apps.get_model(app_label, self.model_name)._meta.db_table, schema_editor.connection
        with connection.cursor() as cursor:
            there = {column.name for column in connection.introspection.get_table_description(cursor, table)}
        if self.name not in there:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, *args):
        raise RuntimeError(WAY_BACK)


def carry_over(old, new, *names):
    """The rights of old.<name> become the rights of new.<name> for exactly the same people and roles, and the panel log follows.

    The old rows stay for one release, for the way back. Django would make the new rights only after the last migration,
    when nobody could hold them, so they are made here.
    """

    def forwards(apps, schema_editor):
        db = schema_editor.connection.alias
        Type, Permission = apps.get_model("contenttypes", "ContentType"), apps.get_model("auth", "Permission")
        Log, User = apps.get_model("admin", "LogEntry"), apps.get_model("academy", "User")
        holders = [(apps.get_model("auth", "Group").permissions.through, "group_id"), (User.user_permissions.through, "user_id")]
        for name in names:
            before = Type.objects.using(db).filter(app_label=old, model=name).first()
            if not before:
                continue
            after, _ = Type.objects.using(db).get_or_create(app_label=new, model=name)
            for right in Permission.objects.using(db).filter(content_type=before):
                twin, _ = Permission.objects.using(db).get_or_create(
                    content_type=after, codename=right.codename, defaults={"name": right.name})
                for through, holder in holders:
                    rows = through.objects.using(db)
                    rows.filter(permission_id=twin.pk).delete()  # left from an earlier upgrade; the previous version may have changed it since
                    rows.bulk_create([through(**{holder: pk, "permission_id": twin.pk})
                                      for pk in rows.filter(permission_id=right.pk).values_list(holder, flat=True)])
            Log.objects.using(db).filter(content_type=before).update(content_type=after)

    return migrations.RunPython(forwards, migrations.RunPython.noop)
