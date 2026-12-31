"""What a restore of this file would change, for the page and the terminal that ask "are you sure" (RES-6, RES-8). Changes nothing."""
from django.apps import apps
from django.db import connection
from psycopg import sql

from . import container, load, tables

# What somebody would plant in a file: (table, the columns that are compared, the word in the report).
WATCHED = (("academy_sitesettings", ("card_number", "card_owner", "card_bank", "support_url", "service_phone"), "card_and_contact"),
           ("cms_theme", ("custom_css",), "custom_css"),
           ("cms_menuitem", ("url",), "menu_links"),
           ("cms_redirect", ("path", "target"), "redirects"),
           ("cms_reach", ("google_code", "bing_code", "yandex_code", "ga4_id", "gtm_id", "clarity_id"), "tracking_codes"),
           ("cms_services", ("telegram_enabled", "telegram_chat", "kavenegar_template"), "telegram_and_sms"))
# A made-up file must not hide what it plants behind a cut: the limits are high, and whatever is left out is counted and said.
MOST = 500


def _rows(box, table):
    name = f"data/{table}.jsonl"
    if name in box.manifest["files"]:
        for line in box.rows(name):
            yield container.parse_line(line, name, box.limits)


def _short(value):
    return value if not isinstance(value, str) or len(value) <= 300 else value[:300] + "…"


def inspect(box, site, untrusted=False):
    manifest = box.manifest
    _, absent = load.schema_targets(manifest["migrations"])
    connection.ensure_connection()
    cursor = connection.connection.cursor()
    here = [table for table in tables.public_tables(cursor) if table not in tables.SKIP]
    counts = {}
    for name, entry in manifest["files"].items():
        match = container.TABLE.fullmatch(name)
        if match:
            table = match[1]
            now = cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0] if table in here else 0
            counts[table] = [entry["rows"], now]
    lost = {}
    for table, word in (("academy_user", "users"), ("academy_order", "orders")):
        if table in here:
            inside = {str(row.get("id")) for row in _rows(box, table)}
            now = [str(row[0]) for row in cursor.execute(sql.SQL("SELECT id FROM {}").format(sql.Identifier(table))).fetchall()]
            lost[word] = sum(1 for pk in now if pk not in inside)
    staff = [{"email": str(row.get("email"))[:254], "superuser": bool(row.get("is_superuser"))}
             for row in _rows(box, "academy_user") if row.get("is_staff") or row.get("is_superuser")]
    staff.sort(key=lambda person: not person["superuser"])
    differences, more = {}, {}
    for table, columns, word in WATCHED:
        if table not in here or f"data/{table}.jsonl" not in manifest["files"]:
            continue
        have = set(tables.columns(cursor, table))
        columns = [c for c in columns if c in have]
        query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table))
        now = {tuple(str(value or "") for value in row) for row in cursor.execute(query).fetchall()}
        new = {tuple(str(row.get(c) or "") for c in columns) for row in _rows(box, table)} - now
        new = sorted(values for values in new if any(values))
        if new:
            differences[word] = [{c: _short(v) for c, v in zip(columns, values) if v} for values in new[:MOST]]
            if len(new) > MOST:
                more[word] = len(new) - MOST
    foreign = untrusted or manifest["site"] != site
    themes = sorted(f"{row.get('slug')}@{row.get('version')}"[:80] for row in _rows(box, "cms_themepackage"))[:MOST] if foreign else []
    return {"themes_removed": themes, "created": manifest["created"], "scope": manifest["scope"], "videos": manifest["videos"], "foreign": foreign,
            "counts": counts, "lost": lost, "staff": staff[:MOST], "staff_more": max(0, len(staff) - MOST), "differences": differences, "more": more, "apps_not_installed": absent}
