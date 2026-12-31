"""The folders of the operator, and files that are whole or not there at all."""
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, fields
from pathlib import Path

VARIABLES = {"requests": "REQUEST_ROOT", "state": "STATE_ROOT", "private": "PRIVATE_ROOT", "backups": "BACKUP_ROOT", "media": "MEDIA_ROOT",
             "receipts": "RECEIPT_ROOT", "videos": "PRIVATE_MEDIA_ROOT", "lock": "BACKUP_LOCK"}
_points = 0


def point():
    """A power cut may happen here. The tests set CMS_KILL_AT to the number of the point."""
    global _points
    if os.environ.get("CMS_KILL_AT"):
        _points += 1
        if _points == int(os.environ["CMS_KILL_AT"]):
            os._exit(9)


@dataclass(frozen=True)
class Paths:
    requests: Path  # written by web and by us
    state: Path  # written by us, web only reads
    private: Path  # ours alone
    backups: Path  # backups/panel, web only reads
    media: Path
    receipts: Path
    videos: Path
    lock: Path  # shared with backup.sh

    @classmethod
    def from_environment(cls, environment=os.environ):
        return cls(**{name: Path(environment[variable]) for name, variable in VARIABLES.items()})

    def make(self):
        for field in fields(self):
            if field.name != "lock":
                getattr(self, field.name).mkdir(parents=True, exist_ok=True)
        for folder in (self.requests / "incoming", self.state / "status", self.private / "work", self.private / "pending"):
            folder.mkdir(exist_ok=True)


def sync_folder(folder):
    """A new name is only safe on the disk when its folder is. Windows has no such thing."""
    if os.name == "posix":
        handle = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def write_atomic(path, data, mode=0o600):
    """data: bytes, or anything that becomes JSON."""
    path = Path(path)
    if not isinstance(data, bytes):
        data = json.dumps(data, ensure_ascii=False).encode()
    part = path.with_name(path.name + ".tmp")
    part.unlink(missing_ok=True)
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(handle, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.chmod(part, mode)  # the umask of the process does not decide
    point()
    os.replace(part, path)
    sync_folder(path.parent)
    point()


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return default


def remove(path):
    Path(path).unlink(missing_ok=True)


@contextmanager
def locked(path, wait=600):
    """The lock that backup.sh takes too (flock), so that no dump runs while the database changes its name."""
    if os.name != "posix":
        yield
        return
    import fcntl

    with open(path, "rb" if os.path.exists(path) else "wb") as file:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise TimeoutError(f"{path} stays locked") from None
                time.sleep(1)
        yield
