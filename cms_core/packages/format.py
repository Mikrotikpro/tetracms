"""The signed files of tetracms: used by the site to check, and by tools/tetrakey.py on the owner's computer to sign. No Django here.

trust.json   the public root keys, shipped with the program (the only thing a site trusts)
keys.json    signed by a root key: which keys sign releases now, which are withdrawn
index.json   signed by a release key: the packages, each with size and SHA-256
a bundle     (.tetrapkg) one ZIP of keys.json, keys.sig, index.json, index.sig, package.zip: enough for a site without network
"""
import base64
import datetime
import hashlib
import io
import json
import re
import stat
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PARTS = ("keys.json", "keys.sig", "index.json", "index.sig", "package.zip")
MAX_PACKAGE = 5 * 1024 * 1024
MAX_PAPER = 512 * 1024
# How long the two lists are good for. A file that says longer (with a week for clocks) was not made by the tool: whoever holds a stolen key
# must not be able to make it last for ever, or to raise the number so far that no honest list is accepted again.
DAYS = {"keys": 365, "index": 90}
MAX_NUMBER = 1_000_000
ID = re.compile(r"[a-z][a-z0-9_]{2,30}")
VERSION = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,2}")
MANIFESTS = {"theme": "theme.json", "extension": "extension.json"}


class PackageSignatureError(Exception):
    pass


def numbers(version):
    return [int(part) for part in (version.split(".") + ["0", "0"])[:3]]


def context(name):
    """A signature for one kind of file is worth nothing for another (PKG-1)."""
    return f"tetracms-{name}-v1\n".encode()


def signed_by(name, data, signatures, allowed):
    """The public key (hex, one of `allowed`) that signed `data` (the exact bytes, not parsed yet), or ""."""
    try:
        entries = json.loads(signatures.decode("utf-8"))["signatures"]
        for entry in entries:
            key = entry["key"]
            if key not in allowed:
                continue
            try:
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(base64.b64decode(entry["sig"], validate=True), context(name) + data)
                return key
            except InvalidSignature:
                continue
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        pass
    return ""


def read_paper(name, data, signatures, allowed, floor, now):
    """(content, signing key) of keys.json or index.json: signature, then type, number and date. floor(key) is the lowest number."""
    signer = signed_by(name, data, signatures, allowed)
    if not signer:
        raise PackageSignatureError(f"{name}.json is not signed by a key this site trusts")
    try:
        paper = json.loads(data.decode("utf-8"))
        number, expires = paper["number"], datetime.date.fromisoformat(paper["expires"])
        if paper["type"] != name or type(number) is not int or not 0 < number <= MAX_NUMBER:
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise PackageSignatureError(f"{name}.json cannot be read") from None
    lowest = floor(signer)
    if number < lowest:
        raise PackageSignatureError(f"{name}.json is older (number {number}) than one seen before (number {lowest})")
    if expires < now:
        raise PackageSignatureError(f"{name}.json ran out on {expires}. Check the clock of the server, or ask for a new file")
    if expires > now + datetime.timedelta(days=DAYS[name] + 7):
        raise PackageSignatureError(f"{name}.json says it is good for longer than {DAYS[name]} days. Check the clock of the server")
    return paper, signer


def floor_name(key):
    """The highest number of index.json is remembered for each release key: what a withdrawn key has signed does not bind the next one."""
    return f"i-{key[:8]}"


def manifest_of(package, kind):
    """(id, version) as the package itself says."""
    try:
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            entry = archive.getinfo(MANIFESTS[kind])
            if entry.file_size > MAX_PAPER or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError
            with archive.open(entry) as source:
                info = json.loads(source.read(MAX_PAPER + 1).decode("utf-8"))
        ident, version = info["id"], info["version"]
        if not (ID.fullmatch(ident) and VERSION.fullmatch(version)):
            raise ValueError
    except Exception:
        raise PackageSignatureError(f"the package has no readable {MANIFESTS[kind]}") from None
    return ident, version


def is_bundle(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return {"index.json", "package.zip"} <= set(archive.namelist())
    except Exception:
        return False


def read_bundle(data):
    if len(data) > MAX_PACKAGE + 4 * MAX_PAPER:
        raise PackageSignatureError("the file is too large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if sorted(entry.filename for entry in entries) != sorted(PARTS):
                raise ValueError
            found = {}
            for entry in entries:
                limit = MAX_PACKAGE if entry.filename == "package.zip" else MAX_PAPER
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError
                with archive.open(entry) as source:
                    found[entry.filename] = source.read(limit + 1)
                if len(found[entry.filename]) > limit:
                    raise ValueError
    except Exception:
        raise PackageSignatureError("this is not a signed package file") from None
    return found


def check(data, kind, trust, floors, now):
    """(package bytes, id, version, {name: number} to remember) of a bundle, or PackageSignatureError.

    floors: the highest numbers this site has seen, so that a withdrawn key or an old list does not come back.
    """
    roots = trust.get("root", [])
    if not roots:
        raise PackageSignatureError("this site has no public key yet, so no signature can be checked")
    parts = read_bundle(data)
    keys, _ = read_paper("keys", parts["keys.json"], parts["keys.sig"], roots,
                         lambda key: max(floors.get("keys", 0), trust.get("min_keys", 0)), now)
    revoked = set(keys.get("revoked", []))
    releasers = [key for key in keys.get("release", []) if key not in revoked]
    index, signer = read_paper("index", parts["index.json"], parts["index.sig"], releasers,
                               lambda key: max(floors.get(floor_name(key), 0), trust.get("min_index", 0)), now)
    package = parts["package.zip"]
    ident, version = manifest_of(package, kind)
    for entry in index.get("packages", []):
        if (entry.get("kind"), entry.get("id"), entry.get("version")) == (kind, ident, version):
            break
    else:
        raise PackageSignatureError(f"the signed list does not name {kind} {ident} {version}")
    if entry.get("size") != len(package) or entry.get("sha256") != hashlib.sha256(package).hexdigest():
        raise PackageSignatureError("the package is not the one that was signed")
    if entry.get("withdrawn"):
        raise PackageSignatureError(f"this version was withdrawn: {entry['withdrawn']}")
    return package, ident, version, {"keys": keys["number"], floor_name(signer): index["number"]}
