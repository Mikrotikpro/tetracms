"""Large files that arrive in pieces and can continue after a lost connection. Knows nothing about videos.

A store is one folder. While a file is on its way, `.parts/` holds <id>.part (the bytes) and <id>.json (whose it is);
the finished file is <year-month>/<id>.<extension>. The .json stays as long as the file, for the name the person gave it.
Nothing in the .json ever changes, so a crash cannot leave a wrong state: the length of the part is the offset.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from django.core.files import locks

CHUNK = 4 * 1024 * 1024
SAMPLE = 64 * 1024
KEY = re.compile(r"[0-9a-f]{32}")
OWN_FILE = re.compile(r"([0-9a-f]{32})\.(part|json|lock)")


class Refused(Exception):
    """`code` is for the program, `status` for the answer; `offset` tells where to go on."""

    def __init__(self, code, status, offset=None):
        super().__init__(code)
        self.code, self.status, self.offset = code, status, offset


class Store:
    def __init__(self, root, extensions, max_size, keep_free, per_person=2, in_total=4, hours=48):
        self.root, self.parts = Path(root), Path(root) / ".parts"
        self.extensions, self.max_size, self.keep_free = extensions, max_size, keep_free
        self.per_person, self.in_total, self.seconds = per_person, in_total, hours * 3600

    # ---------- small pieces

    @contextmanager
    def _lock(self, name):
        """Holds for all workers, not only for the threads of this one."""
        with open(self.parts / f"{name}.lock", "ab") as file:
            locks.lock(file, locks.LOCK_EX)
            try:
                yield
            finally:
                locks.unlock(file)

    def _part(self, key):
        return self.parts / f"{key}.part"

    def _final(self, info):
        return self.root / info["month"] / f"{info['key']}.{info['extension']}"

    def info(self, key):
        """What was noted at the start, or None. The only door from a key that came from outside to a path."""
        if not KEY.fullmatch(key):
            return None
        try:
            return json.loads((self.parts / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _own(self, key, person):
        info = self.info(key)
        if not info or info["person"] != person:
            raise Refused("unknown", 404)
        return info

    def _offset(self, key):
        try:
            return self._part(key).stat().st_size
        except FileNotFoundError:
            raise Refused("unknown", 404) from None

    def _forget(self, key):
        for kind in ("part", "json", "lock"):
            try:
                (self.parts / f"{key}.{kind}").unlink(missing_ok=True)
            except PermissionError:  # Windows: somebody holds the lock file; the next cleaning takes it
                pass

    def running(self, person=None):
        """Unfinished uploads, newest first: what was noted at the start, with "offset" and "touched"."""
        found = []
        if self.parts.is_dir():
            for file in self.parts.glob("*.part"):
                info = self.info(file.stem)
                try:
                    state = file.lstat()
                except FileNotFoundError:
                    continue
                if info and stat.S_ISREG(state.st_mode) and person in (None, info["person"]):
                    found.append({**info, "offset": state.st_size, "touched": state.st_mtime})
        return sorted(found, key=lambda info: -info["touched"])

    def free(self):
        folder = self.root
        while not folder.exists():
            folder = folder.parent
        return shutil.disk_usage(folder).free

    def _check_space(self, needed, but=None):
        others = sum(info["size"] - info["offset"] for info in self.running() if info["key"] != but)
        if self.free() - others - needed < self.keep_free:
            raise Refused("space", 507)

    def _clean(self):
        """Removes what nobody has continued for two days. Only files with names of our own pattern, never through a link."""
        oldest, ages = time.time() - self.seconds, {}
        for file in self.parts.iterdir():
            match = OWN_FILE.fullmatch(file.name)
            try:
                state = file.lstat()
            except FileNotFoundError:
                continue
            if match and stat.S_ISREG(state.st_mode):
                ages.setdefault(match[1], {})[match[2]] = state.st_mtime
        for key, files in ages.items():
            info = self.info(key)
            if files.get("part", max(files.values())) < oldest:
                if info and self._final(info).exists():
                    self._part(key).unlink(missing_ok=True)
                else:
                    self._forget(key)

    # ---------- the steps of an upload

    def start(self, person, name, size, **notes):
        extension = name.rpartition(".")[2].lower()
        if "." not in name or extension not in self.extensions:
            raise Refused("type", 400)
        if not 0 < size <= self.max_size:
            raise Refused("size", 400)
        self.parts.mkdir(parents=True, exist_ok=True)
        with self._lock("start"):
            self._clean()
            running = self.running()
            if sum(info["person"] == person for info in running) >= self.per_person:
                raise Refused("yours", 429)
            if len(running) >= self.in_total:
                raise Refused("all", 429)
            self._check_space(size)
            key = secrets.token_hex(16)
            info = {"key": key, "person": person, "name": name[:200], "size": size, "extension": extension,
                    "month": time.strftime("%Y-%m"), **notes}
            (self.parts / f"{key}.json").write_text(json.dumps(info), encoding="utf-8")
            with open(self._part(key), "xb"):
                pass
        return {**info, "offset": 0}

    def state(self, key, person):
        """Also a fingerprint of the beginning and the end of what is here, so the page can see that it holds the same file."""
        info, offset = self._own(key, person), self._offset(key)
        digest = hashlib.sha256()
        with open(self._part(key), "rb") as file:
            digest.update(file.read(min(SAMPLE, offset)))
            file.seek(max(offset - SAMPLE, 0))
            digest.update(file.read(min(SAMPLE, offset)))
        return {**info, "offset": offset, "sample": digest.hexdigest()}

    def add(self, key, person, offset, data):
        """Writes one piece at the end of the part and returns the new length."""
        info = self._own(key, person)
        self._offset(key)
        if len(data) > CHUNK:
            raise Refused("chunk", 413)
        with self._lock(key):
            here = self._offset(key)
            if offset != here:
                raise Refused("offset", 409, here)
            if not data or here + len(data) > info["size"]:
                raise Refused("length", 400, here)
            self._check_space(info["size"] - here, but=key)
            with open(self._part(key), "r+b", buffering=0) as file:
                file.seek(here)
                try:
                    rest = memoryview(data)
                    while rest:
                        rest = rest[file.write(rest):]
                    os.fsync(file.fileno())
                except OSError:  # the disk is full after all
                    file.truncate(here)
                    raise Refused("space", 507) from None
            return here + len(data)

    def finish(self, key, person, is_valid):
        """Gives the part its final name and returns the path. Asked twice, it answers the same."""
        info = self._own(key, person)
        final = self._final(info)
        if final.exists() and not self._part(key).exists():
            return final
        self._offset(key)
        with self._lock(key):
            if not final.exists():
                here = self._offset(key)
                if here != info["size"]:
                    raise Refused("offset", 409, here)
                with open(self._part(key), "rb") as file:
                    good = is_valid(file.read(4096), info["extension"])
                if good:
                    final.parent.mkdir(exist_ok=True)
                    final.parent.chmod(0o755)
                    self._part(key).chmod(0o644)  # Nginx runs as another user
                    os.link(self._part(key), final)  # unlike a rename it never replaces a file
                else:
                    self._part(key).unlink()
            self._part(key).unlink(missing_ok=True)
        if not final.exists():
            self._forget(key)
            raise Refused("broken", 422)
        return final

    def cancel(self, key, person):
        info = self._own(key, person)
        if self._final(info).exists():
            raise Refused("finished", 409)
        with self._lock(key):
            self._part(key).unlink(missing_ok=True)
        self._forget(key)

    # ---------- finished files

    def file(self, name):
        """Path of a finished file from its name inside the store, or None for anything else."""
        match = re.fullmatch(r"\d{4}-\d{2}/[0-9a-f]{32}\.([a-z0-9]+)", name)
        path = self.root / name
        if match and match[1] in self.extensions and path.is_file() and not path.is_symlink():
            return path
        return None

    def delete(self, path):
        path.unlink()
        self._forget(path.stem)
