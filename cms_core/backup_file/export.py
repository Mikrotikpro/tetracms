"""Makes a .cmsbackup of the database Django points at, and of the folders with its files."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.db import connection
from psycopg import sql

from cms_core.crypto import decrypt

from . import agefile, container, tables


def files_below(root):
    """[(name, path)] of the normal files. Hidden ones are the workshop of the site, links are not followed."""
    found = []
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if not name.startswith(".") and not os.path.islink(os.path.join(folder, name)))
        for name in sorted(names):
            path = Path(folder) / name
            if not name.startswith(".") and not path.is_symlink() and path.is_file():
                found.append((path.relative_to(root).as_posix(), path))
    return found


def trees(videos, scope):
    found = [("media/", settings.MEDIA_ROOT)]
    if scope == "full":
        found.append(("private/receipts/", settings.RECEIPT_ROOT))
    if videos:
        found.append(("private/videos/", settings.PRIVATE_MEDIA_ROOT))
    return found


def needed_space(videos, scope):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        size = cursor.fetchone()[0]
    return size + sum(path.stat().st_size for _, root in trees(videos, scope) for _, path in files_below(root))


def _rows(cursor, table, model, scope, secrets):
    """The lines of one table as PostgreSQL's row_to_json writes them."""
    columns = tables.columns(cursor, table)
    empty = tables.links_to_people(model) if scope == "content" and model else set()
    hidden = [column for name, column in tables.SECRETS if name == table and column in columns]
    for column in hidden:
        query = sql.SQL("SELECT id, {0} FROM {1} WHERE {0} <> '' ORDER BY id").format(sql.Identifier(column), sql.Identifier(table))
        for pk, value in cursor.execute(query).fetchall():
            secrets.append({"table": table, "column": column, "pk": pk, "value": decrypt(value)})
    chosen = sql.SQL(", ").join(
        sql.SQL("NULL AS {}").format(sql.Identifier(c)) if c in empty
        else sql.SQL("''::text AS {}").format(sql.Identifier(c)) if c in hidden
        else sql.Identifier(c) for c in columns)
    query = sql.SQL("COPY (SELECT row_to_json(x) FROM (SELECT {} FROM {}) x) TO STDOUT").format(chosen, sql.Identifier(table))
    with cursor.copy(query) as copy:
        for (line,) in copy.rows():
            yield line.encode() + b"\n"


def export(out_path, password, *, site, scope="full", videos=False, log_n=agefile.LOG_N, limits=container.LIMITS, between=lambda: None):
    """Returns the manifest. The file appears under its name only when it is whole. `between` is for the tests."""
    out_path = Path(out_path)
    part = out_path.with_name(out_path.name + ".part")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    container.check_space(out_path.parent, needed_space(videos, scope), limits)
    connection.ensure_connection()
    pg = connection.connection
    models = tables.models_by_table()
    left_out = tables.SKIP | (tables.personal() if scope == "content" else set())
    secrets, missing = [], []
    try:
        with open(part, "wb") as out, container.Maker(out, password, log_n) as maker:
            os.chmod(part, 0o644)
            cursor = pg.cursor()
            # One moment of the database for all tables: what a visitor writes meanwhile does not show.
            cursor.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            try:
                migrations = cursor.execute("SELECT app, name FROM django_migrations ORDER BY id").fetchall()
                for number, table in enumerate(tables.public_tables(cursor)):
                    model = models.get(table)
                    # A table without a model may belong to a removed extension, and nobody knows what stands in it.
                    if table in left_out or (scope == "content" and not model):
                        continue
                    if number == 5:
                        between()
                    maker.add(f"data/{table}.jsonl", _rows(cursor, table, model, scope, secrets), rows=0,
                              app=model._meta.app_label if model else "")
            finally:
                cursor.execute("ROLLBACK")
            maker.add(container.SECRETS, [json.dumps(row).encode() + b"\n" for row in secrets], rows=0)
            # Files after the data. The site never uses a name twice, so a file added meanwhile does no harm.
            for prefix, root in trees(videos, scope):
                for name, path in files_below(root):
                    try:
                        container.check_name(prefix + name, limits)
                        maker.add_file(prefix + name, path, compress=False)
                    except (container.Refused, FileNotFoundError):
                        missing.append(prefix + name)
            manifest = maker.finish({
                "site": site, "key": tables.key_check(), "version": "1", "scope": scope, "videos": videos, "missing": missing,
                "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "migrations": [list(row) for row in migrations], "extensions": {part_name: "" for part_name in settings.PARTS},
            })
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, out_path)
    finally:
        if part.exists():
            part.unlink()
    return manifest
