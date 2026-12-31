"""What is inside a backup: a ZIP with a manifest. The names, the limits and the check of a file that may be hostile.

Nothing is believed from the ZIP list: sizes are counted while reading, names are checked as they stand in the file.
"""
import hashlib
import io
import json
import re
import shutil
import stat
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import agefile

FORMAT = 1
MANIFEST = "manifest.json"
SECRETS = "secrets.jsonl"
# "packages.json" is allowed for stage 7, nothing reads it yet.
PLAIN = {MANIFEST, SECRETS, "packages.json"}
TABLE = re.compile(r"data/([a-z_][a-z0-9_]{0,62})\.jsonl")
TREES = ("media/", "private/receipts/", "private/videos/")
METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"{kind}{n}" for kind in ("COM", "LPT") for n in range(1, 10))}


class Refused(Exception):
    """A file that is not taken. The text says why, in English, for the log."""


class TooNew(Refused):
    pass


class NoSpace(Refused):
    pass


@dataclass(frozen=True)
class Limits:
    files: int = 200_000
    total: int = 50 * 2 ** 30
    one: int = 8 * 2 ** 30
    ratio: int = 200
    ratio_from: int = 10 * 2 ** 20  # smaller ones may compress as well as they like
    line: int = 20 * 2 ** 20
    depth: int = 20
    manifest: int = 64 * 2 ** 20
    name: int = 200
    keep_free: int = 10 * 2 ** 30


LIMITS = Limits()


def check_name(name, limits=LIMITS):
    """A name that may stand in a backup. It is used as a path below a folder of ours."""
    if not name or len(name) > limits.name:
        raise Refused(f"name too long or empty: {name[:80]!r}")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") and c != "\u200c" for c in name):
        raise Refused(f"control character in a name: {name!r}")
    parts = name.split("/")
    if "\\" in name or ":" in name or name.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise Refused(f"not a plain relative name: {name!r}")
    if len(parts) > limits.depth:
        raise Refused(f"too deep: {name!r}")
    if any(part.endswith((".", " ")) or part.split(".")[0].upper() in DEVICES or len(part.encode()) > 255 for part in parts):
        raise Refused(f"a name that is not the same on every system: {name!r}")
    if name in PLAIN or TABLE.fullmatch(name):
        return
    tree = next((tree for tree in TREES if name.startswith(tree)), None)
    if not tree:
        raise Refused(f"a file that does not belong into a backup: {name!r}")
    # Hidden names are the workshop of the site (.parts, .old-…), never content.
    if any(part.startswith(".") for part in name[len(tree):].split("/")):
        raise Refused(f"hidden name: {name!r}")


def folded(name):
    return unicodedata.normalize("NFC", name).casefold()


def _check_entry(info, limits):
    if info.orig_filename != info.filename:
        raise Refused(f"a name that is not what it seems: {info.orig_filename!r}")
    check_name(info.filename, limits)
    kind = stat.S_IFMT(info.external_attr >> 16)
    if info.is_dir() or (kind and kind != stat.S_IFREG):
        raise Refused(f"not a normal file: {info.filename!r}")
    if info.flag_bits & 0x1:
        raise Refused(f"encrypted inside: {info.filename!r}")
    if info.compress_type not in METHODS:
        raise Refused(f"unknown compression: {info.filename!r}")


class Hashed:
    """Reads one entry and counts what really comes out."""

    def __init__(self, source, name, most):
        self.source, self.name, self.most = source, name, most
        self.size, self.digest = 0, hashlib.sha256()

    def read(self, n=1 << 16):
        try:
            data = self.source.read(min(n, 1 << 20) if n >= 0 else 1 << 20)
        except (zipfile.BadZipFile, zlib.error, EOFError, ValueError) as error:
            raise Refused(f"damaged entry {self.name}: {type(error).__name__}") from None
        self.size += len(data)
        if self.size > self.most:
            raise Refused(f"{self.name} unpacks to more than the list says or the limit allows")
        self.digest.update(data)
        return data


def lines(stream, name, limit):
    """The lines of a .jsonl entry, without ever holding more than one in memory."""
    rest = bytearray()
    while piece := stream.read(1 << 16):
        rest += piece
        start = 0
        while (end := rest.find(b"\n", start)) >= 0:
            if end - start > limit:
                raise Refused(f"a line of {name} is too long")
            yield bytes(rest[start:end])
            start = end + 1
        del rest[:start]
        if len(rest) > limit:
            raise Refused(f"a line of {name} is too long")
    if rest:
        raise Refused(f"{name} does not end with a whole line")


def depth_of(line):
    """How deep the brackets of one JSON line go. Counted without parsing: a parser may die of a very deep one."""
    depth = most = 0
    for match in re.finditer(rb'"(?:[^"\\]|\\.)*"|[\[{]|[\]}]', line):
        token = match[0]
        if token in (b"[", b"{"):
            depth += 1
            most = max(most, depth)
        elif token in (b"]", b"}"):
            depth -= 1
    return most


def parse_line(line, name, limits=LIMITS):
    # The fast count can only be too high (brackets inside strings), so the slow one is needed only for suspicious lines.
    if line.count(b"{") + line.count(b"[") > limits.depth and depth_of(line) > limits.depth:
        raise Refused(f"a line of {name} is nested too deeply")
    try:
        value = json.loads(line.decode("utf-8"), object_pairs_hook=_no_twice)
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        raise Refused(f"a line of {name} is not JSON: {type(error).__name__}") from None
    if not isinstance(value, dict):
        raise Refused(f"a line of {name} is not an object")
    return value


def _no_twice(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("the same key twice")
    return found


SHA = re.compile(r"[0-9a-f]{64}")


def check_manifest(data):
    """The shape of the manifest. Whether its words are true is checked against the database and the files."""
    def fail(why):
        raise Refused(f"manifest: {why}")

    if not isinstance(data, dict):
        fail("not an object")
    number = data.get("format")
    if type(number) is not int or number < 1:
        fail("no format")
    if number > FORMAT:
        raise TooNew(f"made by a newer version (format {number})")
    wanted = {"format": int, "site": str, "key": str, "version": str, "created": str, "scope": str, "videos": bool,
              "migrations": list, "extensions": dict, "files": dict, "missing": list}
    if set(data) != set(wanted) or any(type(data[key]) is not kind for key, kind in wanted.items()):
        fail("unexpected keys or kinds")
    if data["scope"] not in ("full", "content"):
        fail("unknown scope")
    if not all(isinstance(m, list) and len(m) == 2 and all(isinstance(word, str) and re.fullmatch(r"\w{1,100}", word) for word in m)
               for m in data["migrations"]):
        fail("migrations")
    if not all(isinstance(name, str) for name in data["missing"]):
        fail("missing")
    for name, entry in data["files"].items():
        if not isinstance(entry, dict) or not {"size", "sha256"} <= set(entry) or set(entry) - {"size", "sha256", "rows", "app"}:
            fail(f"entry of {name!r}")
        if type(entry["size"]) is not int or entry["size"] < 0 or not isinstance(entry["sha256"], str) or not SHA.fullmatch(entry["sha256"]):
            fail(f"size or hash of {name!r}")
        counted = name == SECRETS or bool(TABLE.fullmatch(name))
        if counted != (type(entry.get("rows")) is int and entry.get("rows", -1) >= 0):
            fail(f"rows of {name!r}")
        if not isinstance(entry.get("app", ""), str):
            fail(f"app of {name!r}")
    return data


class Box:
    """An opened ZIP that has passed all checks of RES-1 to RES-3. Only `verify` makes it so; use opened()."""

    def __init__(self, source, limits, size):
        self.limits = limits
        try:
            self._check_count(source)
            self.zip = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, NotImplementedError, KeyError, EOFError) as error:
            raise Refused(f"not a ZIP: {type(error).__name__}") from None
        self.source, self.size = source, size
        self.infos = self._check_list()
        self.manifest = self._read_manifest()

    def _check_count(self, source):
        """Before zipfile builds the list in memory: how long does the file say that it is?"""
        end = zipfile._EndRecData(source)
        if not end:
            raise zipfile.BadZipFile("no end")
        if end[zipfile._ECD_ENTRIES_TOTAL] > self.limits.files or end[zipfile._ECD_SIZE] > self.limits.files * 400:
            raise Refused("too many files")
        source.seek(0)

    def _check_list(self):
        infos, seen, total = {}, set(), 0
        listed = self.zip.infolist()
        if len(listed) > self.limits.files:
            raise Refused("too many files")
        for info in listed:
            _check_entry(info, self.limits)
            key = folded(info.filename)
            if key in seen:
                raise Refused(f"the same name twice: {info.filename!r}")
            seen.add(key)
            if info.file_size > self.limits.one:
                raise Refused(f"too large: {info.filename!r}")
            if info.file_size > self.limits.ratio_from and info.file_size > self.limits.ratio * max(info.compress_size, 1):
                raise Refused(f"compressed too well to be real: {info.filename!r}")
            total += info.file_size
            infos[info.filename] = info
        if total > self.limits.total:
            raise Refused("too large altogether")
        if total > self.limits.ratio_from and total > self.limits.ratio * max(self.size, 1):
            raise Refused("compressed too well to be real")
        # A file may not be both a folder and a file.
        folders = {folded("/".join(parts[:n])) for name in infos for parts in [name.split("/")] for n in range(1, len(parts))}
        if folders & seen:
            raise Refused("a name is a file and a folder")
        self._check_overlap(listed)
        return infos

    def _check_overlap(self, listed):
        """Two entries that share their bytes make a small file unpack to a huge one."""
        end = 0
        for info in sorted(listed, key=lambda info: info.header_offset):
            if info.header_offset < end:
                raise Refused("entries overlap")
            end = info.header_offset + 30 + len(info.orig_filename.encode()) + info.compress_size

    @contextmanager
    def open(self, name, most=None):
        info = self.infos[name]
        try:
            source = self.zip.open(info)
        except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError, EOFError, RuntimeError) as error:
            raise Refused(f"damaged entry {name}: {type(error).__name__}") from None
        with source:
            yield Hashed(source, name, info.file_size if most is None else min(most, info.file_size))

    def _read_manifest(self):
        if MANIFEST not in self.infos:
            raise Refused("no manifest")
        if self.infos[MANIFEST].file_size > self.limits.manifest:
            raise Refused("manifest too large")
        with self.open(MANIFEST) as stream:
            data = bytearray()
            while piece := stream.read():
                data += piece
        try:
            found = json.loads(data.decode("utf-8"), object_pairs_hook=_no_twice)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise Refused("manifest is not JSON") from None
        return check_manifest(found)

    @property
    def unpacked(self):
        return sum(info.file_size for info in self.infos.values())

    def verify(self):
        """Every byte of every entry: size, hash, rows, the length and depth of lines."""
        listed = self.manifest["files"]
        if set(listed) != set(self.infos) - {MANIFEST, "packages.json"}:
            raise Refused("the manifest and the ZIP list do not name the same files")
        for name, entry in listed.items():
            with self.open(name) as stream:
                rows = None
                if "rows" in entry:
                    rows = 0
                    for line in lines(stream, name, self.limits.line):
                        parse_line(line, name, self.limits)
                        rows += 1
                while stream.read():
                    pass
            if (stream.size, stream.digest.hexdigest(), rows) != (entry["size"], entry["sha256"], entry.get("rows")):
                raise Refused(f"{name} is not what the manifest says")
        return self

    def rows(self, name):
        with self.open(name) as stream:
            for line in lines(stream, name, self.limits.line):
                yield line

    def extract(self, name, target):
        """The only way a file of the backup reaches the disk. `target` is a new file below a folder of ours."""
        check_name(name, self.limits)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self.open(name) as stream, open(target, "xb") as out:
            while piece := stream.read():
                out.write(piece)


def check_space(folder, needed, limits=LIMITS):
    """Room for `needed` bytes, and the reserve of the shared disk stays free."""
    free = shutil.disk_usage(folder).free
    if free < needed + limits.keep_free:
        raise NoSpace(f"not enough free space: {free} bytes free, {needed + limits.keep_free} needed")


@contextmanager
def opened(path, password, limits=LIMITS, verify=True):
    """The order of RES-1: size of the file, header, decryption, ZIP list, manifest, hashes. Data only after all of them."""
    path = Path(path)
    with open(path, "rb") as file:
        size = file.seek(0, 2)
        if size > limits.total:
            raise Refused("the file is too large")
        try:
            plain = agefile.Reader(file, password)
            plain.check_all()
            box = Box(io.BufferedReader(plain, 1 << 16), limits, size)
            if verify:
                box.verify()
        except agefile.BadFile as error:
            raise Refused(str(error)) from None
        yield box


class Maker:
    """Writes a backup: entries first, the manifest last. Only finish() makes a file that opens."""

    def __init__(self, out, password, log_n=agefile.LOG_N):
        self.sealed = agefile.Writer(out, password, log_n)
        self.zip = zipfile.ZipFile(self.sealed, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
        self.files, self.seen = {}, set()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        """After a failure nothing more is written: the file stays one that does not open."""
        if not self.sealed.finished:
            self.zip.fp = None

    def _info(self, name, compress):
        check_name(name)
        if folded(name) in self.seen:
            raise Refused(f"the same name twice: {name!r}")
        self.seen.add(folded(name))
        info = zipfile.ZipInfo(name, (2000, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        return info

    def add(self, name, pieces, compress=True, **more):
        """pieces: an iterable of bytes. With rows=0 in `more` the pieces are lines, and are counted."""
        digest, size, count = hashlib.sha256(), 0, 0
        with self.zip.open(self._info(name, compress), "w", force_zip64=True) as out:
            for piece in pieces:
                out.write(piece)
                digest.update(piece)
                size += len(piece)
                count += 1
        self.files[name] = {"size": size, "sha256": digest.hexdigest(), **more, **({"rows": count} if "rows" in more else {})}

    def add_file(self, name, path, compress=False):
        with open(path, "rb") as source:
            self.add(name, iter(lambda: source.read(1 << 20), b""), compress)

    def finish(self, manifest):
        manifest = {**manifest, "format": FORMAT, "files": self.files}
        check_manifest(manifest)
        with self.zip.open(self._info(MANIFEST, True), "w") as out:
            out.write(json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode())
        self.zip.close()
        self.sealed.finish()
        return manifest
