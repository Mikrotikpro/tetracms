"""Fills the empty database Django points at, and empty folders, from a .cmsbackup. The site that runs is only read."""
import json
import os
from pathlib import Path

import psycopg
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from psycopg import sql
from psycopg.rows import dict_row

from cms_core.crypto import encrypt

from . import container, tables, wash


class EveryMigration(MigrationLoader):
    """Every migration that was ever written, also those behind a squash: a backup may stand in the middle of them.

    Django's own `replace_migrations=False` keeps both, and then a later migration that depends on the squash would run both.
    """

    def load_disk(self):
        super().load_disk()
        self.squashes = set()
        squashes = {key: migration for key, migration in self.disk_migrations.items() if migration.replaces}
        for key, squash in squashes.items():
            last = tuple(squash.replaces[-1])
            del self.disk_migrations[key]
            self.squashes.add(key)
            for migration in self.disk_migrations.values():
                migration.dependencies = [last if tuple(d) == key else d for d in migration.dependencies]


def schema_targets(made):
    """The last known migration of each app that the backup names, and the apps of the backup that are not installed."""
    loader = EveryMigration(connection, replace_migrations=False)
    installed = {app.label for app in apps.get_app_configs()}
    nodes = {tuple(node) for node in made}
    unknown = sorted(node for node in nodes if node not in loader.disk_migrations and node not in loader.squashes and node[0] in installed)
    if unknown:
        raise container.TooNew(f"made by a newer version, unknown migrations: {unknown[:5]}")
    real = nodes & set(loader.disk_migrations)
    ends = sorted(node for node in real
                  if not any(child.key in real and child.key[0] == node[0] for child in loader.graph.node_map[node].children))
    return ends, sorted({app for app, _ in nodes} - installed)


def build_schema(ends):
    executor = MigrationExecutor(connection)
    executor.loader = EveryMigration(connection, replace_migrations=False)
    executor.migrate(ends)


def _insert(cursor, box, name, table):
    known = set(tables.columns(cursor, table))
    cursor.execute("CREATE TEMP TABLE backup_line (j json)")
    with cursor.copy("COPY backup_line FROM STDIN") as copy:
        for line in box.rows(name):
            row = container.parse_line(line, name, box.limits)
            if set(row) - known:
                raise container.Refused(f"{name} has unknown columns {sorted(set(row) - known)[:5]}")
            copy.write_row((line.decode(),))
    cursor.execute(sql.SQL("INSERT INTO {0} OVERRIDING SYSTEM VALUE SELECT (json_populate_record(null::{0}, j)).* FROM backup_line")
                   .format(sql.Identifier(table)))
    cursor.execute("DROP TABLE backup_line")


def _counters(cursor):
    found = cursor.execute("SELECT table_name, column_name FROM information_schema.columns "
                           "WHERE table_schema = 'public' AND is_identity = 'YES'").fetchall()
    for table, column in found:
        cursor.execute(sql.SQL("SELECT setval(pg_get_serial_sequence({}, {}), coalesce((SELECT max({}) FROM {}), 0) + 1, false)")
                       .format(sql.Literal(table), sql.Literal(column), sql.Identifier(column), sql.Identifier(table)))


def fill(box, parked):
    """All rows in one transaction. Tables of apps that are not installed are written into the folder `parked`."""
    installed = {app.label for app in apps.get_app_configs()}
    set_aside = []
    connection.ensure_connection()
    try:
        with transaction.atomic():
            cursor = connection.connection.cursor()
            have = [table for table in tables.public_tables(cursor) if table not in tables.SKIP]
            cursor.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(map(sql.Identifier, have))))  # rows that migrations wrote
            for name, entry in box.manifest["files"].items():
                match = container.TABLE.fullmatch(name)
                if not match:
                    continue
                table = match[1]
                if table in have:
                    _insert(cursor, box, name, table)
                elif table not in tables.SKIP and entry.get("app", "") not in installed:  # also "": a table that had no model
                    box.extract(name, Path(parked) / name)
                    set_aside.append(table)
                else:
                    raise container.Refused(f"{name} belongs to no table of this site")
            for line in box.rows(container.SECRETS):
                row = container.parse_line(line, container.SECRETS, box.limits)
                if set(row) != {"table", "column", "pk", "value"} or (row["table"], row["column"]) not in tables.SECRETS \
                        or type(row["pk"]) is not int or not isinstance(row["value"], str):
                    raise container.Refused("secrets.jsonl names something that is no secret")
                if row["table"] in have:
                    cursor.execute(sql.SQL("UPDATE {} SET {} = %s WHERE id = %s").format(
                        sql.Identifier(row["table"]), sql.Identifier(row["column"])), [encrypt(row["value"]), row["pk"]])
            _counters(cursor)
    except (DatabaseError, psycopg.Error) as error:
        # A wrong type, a text that is too long, a link to a row that is not there.
        raise container.Refused(f"the database does not take the rows: {type(error).__name__}: {str(error)[:200]}") from None
    return set_aside


def keep_the_way_in(live_db, user_id, foreign):
    """Copies the account of the person who restores from the running site, when the file would not let them in. Returns its id."""
    params = connection.get_connection_params()
    params.pop("cursor_factory", None)
    params.pop("context", None)
    with psycopg.connect(**{**params, "dbname": live_db}, row_factory=dict_row) as live:
        user = live.execute("SELECT * FROM academy_user WHERE id = %s", [user_id]).fetchone()
        device = live.execute("SELECT * FROM cms_staffdevice WHERE user_id = %s", [user_id]).fetchone()
    if not user:
        raise container.Refused("the person who restores is not in the running database")
    from cms_core.base.models import User
    from cms_core.models import StaffDevice

    old = User.objects.filter(email=user["email"]).values_list("pk", flat=True).first()
    if not foreign and User.objects.exists():
        return old  # an own backup with its users: nothing is copied into it
    if user["mobile"] and User.objects.filter(mobile=user["mobile"]).exclude(pk=old).exists():
        user["mobile"] = None
    values = {key: user[key] for key in ("email", "full_name", "mobile", "password", "date_joined", "last_login")}
    values.update(is_active=True, is_staff=True, is_superuser=True)
    if old:
        User.objects.filter(pk=old).update(**values)
    else:
        old = User.objects.create(**values).pk
    StaffDevice.objects.filter(user_id=old).delete()
    if device:
        StaffDevice.objects.create(
            user_id=old, secret=device["secret"], confirmed=device["confirmed"], last_step=device["last_step"],
            # The digests of the codes hold the number of the person.
            backup_codes=device["backup_codes"] if old == user_id else [])
    return old


def load(path, password, *, media, receipts, parked, site, live_db="", user_id=None, videos=None, limits=container.LIMITS, untrusted=False):
    """The whole of steps 2 to 8 of section 4. Returns what the person should know."""
    media, receipts = Path(media), Path(receipts)
    with container.opened(path, password, limits) as box:
        manifest = box.manifest
        ends, absent = schema_targets(manifest["migrations"])
        for folder in (media, receipts):
            folder.mkdir(parents=True, exist_ok=True)
        container.check_space(media, box.unpacked, limits)
        build_schema(ends)
        set_aside = fill(box, parked)
        call_command("migrate", verbosity=0, interactive=False)
        if any(cache["BACKEND"].endswith("DatabaseCache") for cache in settings.CACHES.values()):
            call_command("createcachetable", verbosity=0)
        foreign = untrusted or manifest["site"] != site
        keep = None
        if user_id is not None:
            from cms_core.base.models import User

            keep = keep_the_way_in(live_db, user_id, foreign or not User.objects.exists())
        for name in box.infos:
            if name.startswith("media/"):
                box.extract(name, media / name.removeprefix("media/"))
            elif name.startswith("private/receipts/"):
                box.extract(name, receipts / name.removeprefix("private/receipts/"))
        report = wash.wash(media=media, receipts=receipts, keep=keep, foreign=foreign, other_key=manifest["key"] != tables.key_check())
        # Videos only add files that are not there: nothing that the running site shows changes.
        added, skipped = add_videos(box, videos) if videos else (0, [])
    return {**report, "set_aside": set_aside, "apps_not_installed": absent, "foreign": foreign, "videos_added": added,
            "videos_skipped": skipped}


def add_videos(box, root):
    """Only files that are not there: nothing that the running site shows changes. A folder that the operator may not write is reported."""
    added, skipped = 0, []
    for name in box.infos:
        if name.startswith("private/videos/"):
            target = Path(root) / name.removeprefix("private/videos/")
            part = target.with_name("." + target.name + ".part")
            try:
                if not target.exists():
                    part.unlink(missing_ok=True)
                    box.extract(name, part)
                    os.chmod(part, 0o644)  # Nginx sends it
                    part.rename(target)
                    added += 1
            except OSError:
                skipped.append(name)
    return added, skipped
