"""The few things the operator does to the database server itself, and the child processes. No Django here.

The operator logs in as its own role (CREATEDB, member of the web role, no superuser). What it creates belongs to the web role:
children get `-c role=<web role>`.
"""
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

CODE = Path(__file__).resolve().parent.parent


class Failed(Exception):
    """A job that did not work. `code` picks the Persian message; `detail` goes to the log only."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Server:
    host: str
    port: str
    user: str
    password: str
    site: str  # the database of the site
    web_role: str  # who owns it

    def connect(self, database="postgres", **more):
        return psycopg.connect(host=self.host, port=self.port or None, user=self.user, password=self.password, dbname=database, **more)

    def run(self, *statements):
        """On the maintenance database, one by one."""
        with self.connect(autocommit=True) as connection:
            found = None
            for statement in statements:
                cursor = connection.execute(statement)
                found = cursor.fetchall() if cursor.description else None
        return found

    def databases(self):
        return {row[0] for row in self.run("SELECT datname FROM pg_database")}

    def create(self, name):
        self.drop(name)
        self.run(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(sql.Identifier(name), sql.Identifier(self.web_role)))

    def drop(self, name):
        if name == self.site:
            raise Failed("internal", "never the database of the site")
        # Not WITH (FORCE): that wants the right to end every process inside, also PostgreSQL's own vacuum, which only a superuser
        # has ("permission denied to terminate process", now and then). Without it the server ends the vacuum itself.
        if name in self.databases():
            self.close(name)
        self.run(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))

    def close(self, name):
        """Nobody new gets in, and who is in is thrown out. Autovacuum ends by itself at a rename; a superuser (backup.sh) cannot be
        thrown out by us, which is what the lock is for."""
        self.run(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(name)),
                 sql.SQL("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = {} AND pid <> pg_backend_pid() "
                         "AND backend_type = 'client backend'")
                 .format(sql.Literal(name)))

    def open(self, name):
        self.run(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(sql.Identifier(name)))


def child(server, command, args, *, database=None, env=None, timeout=3600, memory=768 * 2 ** 20):
    """Runs cms_operator.child. database=None: the site."""
    variables = {**os.environ, "DB_NAME": database or server.site, "DB_HOST": server.host, "DB_USER": server.user,
                 "DB_PASSWORD": server.password, "PGOPTIONS": f"-c role={server.web_role}", **(env or {})}
    if server.port:
        variables["PGPORT"] = str(server.port)
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "cms_operator.child", command], cwd=CODE, env=variables, timeout=timeout,
                              input=json.dumps({**args, "memory": memory}), capture_output=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise Failed("time", f"{command} took more than {timeout} s") from None
    result = next((line[7:] for line in reversed(done.stdout.splitlines()) if line.startswith("RESULT ")), None)
    if done.returncode == 0 and result:
        return json.loads(result)
    if done.returncode == 2 and result:
        found = json.loads(result)
        raise Failed({"TooNew": "newer", "NoSpace": "space"}.get(found["error"], "file"), found["detail"])
    raise Failed("internal", f"{command} ended with {done.returncode}: {done.stderr[-3000:]}")
