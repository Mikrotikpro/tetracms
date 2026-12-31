"""Puts another database and its folders in the place of the running ones (docs/arch/03, section 5).

One journal file, one commit point (the transaction with two renames). Folders follow the database, never the other way. Killed at any
point, the next start finishes or drops the job: the site is whole, all old or all new.
"""
import logging
import os
from pathlib import Path

from psycopg import sql

from .state import locked, point, read_json, remove, sync_folder, write_atomic

log = logging.getLogger("operator")


def journal_path(paths):
    return paths.private / "journal.json"


def frozen_path(paths):
    """While it is there, web answers 503 to everybody."""
    return paths.state / "frozen"


def old_name(server, mark):
    return f"{server.site}_old_{mark}"


def _visible(folder):
    try:
        return sorted(name for name in os.listdir(folder) if not name.startswith("."))
    except FileNotFoundError:
        return []


def _folders(paths, new, old):
    """For media and receipts: what comes in, and what only goes out."""
    found = []
    for root in (paths.media, paths.receipts):
        coming = _visible(root / new)
        found.append({"live": str(root), "new": new, "old": old, "coming": coming,
                      "going": [name for name in _visible(root) if name not in coming]})
    return found


def start(server, paths, mark, source, new_folders, keep_folders, keep_name=None, verify=None):
    """source: the database that becomes the site. new_folders: the name of the folders inside media and receipts that come in."""
    for root in (paths.media, paths.receipts):
        (root / new_folders).mkdir(parents=True, exist_ok=True)
    write_atomic(frozen_path(paths), mark.encode(), 0o644)
    write_atomic(journal_path(paths), {"job": mark, "state": "switching", "source": source, "keep": keep_name or old_name(server, mark),
                                       "folders": _folders(paths, new_folders, keep_folders)})
    return finish(server, paths, verify)


def _commit(server, journal):
    have = server.databases()
    source, keep = journal["source"], journal["keep"]
    if source in have:  # not committed yet
        server.close(server.site)
        point()
        server.close(source)
        point()
        with server.connect() as connection:  # one transaction: both renames or none
            connection.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(server.site), sql.Identifier(keep)))
            point()
            connection.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(source), sql.Identifier(server.site)))
        point()
    elif keep not in have:
        raise RuntimeError(f"neither {source} nor {keep} exists: the journal does not fit this server")
    server.open(server.site)  # also after a cut right behind the commit
    point()


def _move(folder):
    live = Path(folder["live"])
    new, old = live / folder["new"], live / folder["old"]
    old.mkdir(parents=True, exist_ok=True)
    for name in folder["coming"]:
        if (new / name).exists():  # not moved yet
            if (live / name).exists():
                os.replace(live / name, old / name)
                point()
            os.replace(new / name, live / name)
            point()
    for name in folder["going"]:
        if (live / name).exists() and not (old / name).exists():
            os.replace(live / name, old / name)
            point()
    for place in (live, new, old):
        if place.exists():
            sync_folder(place)


def finish(server, paths, verify=None):
    """Run after start() and at every start of the operator. Safe to repeat.

    Returns "", "done", or "back" when verify() said no to the switched site and the old one was put back: nobody could write meanwhile.
    """
    journal = read_json(journal_path(paths))
    if not journal:
        remove(frozen_path(paths))
        return ""
    write_atomic(frozen_path(paths), journal["job"].encode(), 0o644)
    with locked(paths.lock):
        if journal["state"] == "switching":
            _commit(server, journal)
            for folder in journal["folders"]:
                _move(folder)
            journal = {**journal, "state": "checking"}
            write_atomic(journal_path(paths), journal)
    result = "back" if journal.get("back") else "done"
    if journal["state"] == "checking" and verify and not journal.get("back"):
        try:
            verify()
        except Exception:
            log.exception("the switched site does not answer, going back")
            journal = _turned_round(server, journal)
            write_atomic(journal_path(paths), journal)
            return finish(server, paths)
    for folder in journal["folders"]:  # the now empty folder that the new files came in
        try:
            (Path(folder["live"]) / folder["new"]).rmdir()
        except OSError:
            pass
    remove(frozen_path(paths))
    point()
    remove(journal_path(paths))
    point()
    return result


def _turned_round(server, journal):
    mark = journal["job"]
    folders = [{"live": f["live"], "new": f["old"], "old": f".failed-{mark}", "coming": _visible(Path(f["live"]) / f["old"]),
                "going": [name for name in _visible(f["live"]) if name not in _visible(Path(f["live"]) / f["old"])]}
               for f in journal["folders"]]
    return {"job": mark, "state": "switching", "back": True, "source": journal["keep"], "keep": f"{server.site}_failed_{mark}", "folders": folders}
