"""What the panel knows about backups. It reads one folder and leaves one flag; the work is done by deploy/backup.sh."""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

NAME = re.compile(r"panel-\d{4}-\d{2}-\d{2}-\d{6}-(night|hand|asked)\.tar\.gz")
KINDS = {"night": "خودکار", "hand": "هنگام به‌روزرسانی سایت", "asked": "به درخواست شما"}
STATES = {"ok", "failed", "running"}
HOUR = 3600


def request_folder():
    """The only place where the site may write something that the backup container looks at."""
    return Path(getattr(settings, "REQUEST_ROOT", None) or os.environ.get("REQUEST_ROOT") or settings.BACKUP_ROOT / "requests")


def copies():
    """The copies that may be downloaded, newest first. A name that is not in this list does not exist for the panel."""
    found = []
    try:
        entries = list(os.scandir(settings.BACKUP_ROOT))
    except OSError:
        return found
    for entry in entries:
        match = NAME.fullmatch(entry.name)
        if match and entry.is_file(follow_symlinks=False):
            state = entry.stat(follow_symlinks=False)
            found.append({"name": entry.name, "kind": KINDS[match[1]], "size": state.st_size, "path": entry.path,
                          "made": datetime.fromtimestamp(state.st_mtime, timezone.utc)})
    return sorted(found, key=lambda copy: copy["name"], reverse=True)


def status():
    """{"state": ok, failed, running or "", "reason", "made"} of the last run. Never fails, whatever the file holds."""
    try:
        data = json.loads((settings.BACKUP_ROOT / "status.json").read_text(encoding="utf-8")[:1000])
        state, made = data["state"], datetime.fromtimestamp(int(data["time"]), timezone.utc)
        if state not in STATES:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {"state": "", "reason": "", "made": None}
    if state == "running" and time.time() - made.timestamp() > 3 * HOUR:
        state = "failed"
    return {"state": state, "reason": str(data.get("reason", "")), "made": made}


def waiting():
    return os.path.lexists(request_folder() / "backup")


def ask():
    """Leaves the flag. False when one is waiting or the last request is less than an hour old."""
    folder = request_folder()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = folder / "last"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < HOUR:
        return False
    try:
        with open(folder / "backup", "xb"):
            pass
    except FileExistsError:
        return False
    stamp.touch()
    return True
