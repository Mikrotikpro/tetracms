"""Which extensions are part of this site. Read by config/settings.py before Django starts: plain Python only.

The list is a file (current.json) in a folder that only the host writes, never a row of the database: no restore and no request can put
code into the site. A package that cannot even be imported is left out, so the site still starts.
"""
import importlib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("cms")
ID = re.compile(r"[a-z][a-z0-9_]{2,30}")
VERSION = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,2}")
LOADED = {}  # id -> {"version", "enabled", "routes"}
BROKEN = {}  # id -> why
SAFE = False


def read(root, name="current.json"):
    """{"safe": bool, "extensions": [{"id", "version", "enabled", "routes"}]}. A missing file is an empty list."""
    try:
        data = json.loads((Path(root) / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"safe": False, "extensions": []}
    if not isinstance(data, dict) or not isinstance(data.get("extensions"), list):
        raise ValueError(f"{name} is not a list of extensions")
    return data


# Imports everything the site would import. An error there (models.py, an address list) must not stop the site or the commands that would
# switch the extension off, and Django cannot set itself up a second time in one process: so it is tried in a process of its own first.
PROBE = "import django; django.setup(); from django.urls import get_resolver; get_resolver().url_patterns"


def starts(base):
    """True, or the last lines of why the site does not start with the extensions."""
    if os.environ.get("CMS_EXTENSIONS_PROBE"):
        return True
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", PROBE], cwd=base, env={**os.environ, "CMS_EXTENSIONS_PROBE": "1"},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)
    return True if not done.returncode else done.stderr.strip()[-300:]


def writable(root, rows):
    """Paths of the list that this process could change."""
    paths = [Path(root), Path(root) / "current.json"]
    for row in rows:
        if isinstance(row, dict) and ID.fullmatch(str(row.get("id"))) and VERSION.fullmatch(str(row.get("version"))):
            paths += [Path(root) / row["id"], Path(root) / row["id"] / row["version"] / row["id"]]
    return [str(path) for path in paths if path.exists() and os.access(path, os.W_OK)]


def start(root, name="current.json", safe=False, base=".", web=False, dev=False):
    """Returns the ids for INSTALLED_APPS and puts their folders on the path. web: the running site, not a command of the terminal."""
    global SAFE
    LOADED.clear()
    BROKEN.clear()
    SAFE = safe
    try:
        data = read(root, name)
    except (OSError, ValueError) as error:
        BROKEN["current.json"] = str(error)
        log.error("extensions: %s", error)
        return []
    SAFE = safe or bool(data.get("safe"))
    if SAFE:
        return []
    if not dev:  # without CMS_DEV_MODE only what a signature let in (the terminal writes "signed" after checking it)
        data = {**data, "extensions": [row for row in data["extensions"] if isinstance(row, dict) and row.get("signed") is True]}
    if web and (found := writable(root, data["extensions"])):
        # The whole trust border rests on this: what the web process can write, a hole in the site can turn into code.
        BROKEN["EXTENSIONS_ROOT"] = f"the site itself can write {found[0]}, so no extension is loaded"
        log.error("extensions: %s", BROKEN["EXTENSIONS_ROOT"])
        return []
    if data["extensions"] and (why := starts(base)) is not True:
        SAFE = True
        BROKEN["start"] = f"the site does not start with the extensions (Safe Mode): {why}"
        log.error("extensions: %s", BROKEN["start"])
        return []
    for row in data["extensions"]:
        try:
            ident, version = row["id"], row["version"]
            if not (ID.fullmatch(ident) and VERSION.fullmatch(version)):
                raise ValueError("bad id or version")
            folder = Path(root) / ident / version
            if not (folder / ident / "apps.py").is_file():
                raise ValueError("files are missing")
            sys.path.append(str(folder))  # at the end: a package can never stand in front of the program or a library
            module = importlib.import_module(f"{ident}.apps")
            if Path(module.__file__).resolve().parent != (folder / ident).resolve():
                raise ValueError("another module has this name")
            routes, public = row.get("routes", []), row.get("public_tables", [])
            if not (isinstance(routes, list) and isinstance(public, list) and all(isinstance(word, str) for word in [*routes, *public])):
                raise ValueError("routes and public_tables are lists of words")
            entry = {"version": version, "enabled": bool(row.get("enabled", True)), "routes": routes, "public_tables": public}
        except (Exception, SystemExit) as error:  # whatever a package does at import, the site starts
            BROKEN[str(row.get("id") if isinstance(row, dict) else row)] = f"{type(error).__name__}: {error}"[:300]
            log.error("extension left out: %s", BROKEN)
        else:
            LOADED[ident] = entry
    return list(LOADED)
