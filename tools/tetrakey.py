"""The owner's key and signing tool. Runs on the owner's computer (Windows too), never on the server. Needs: pip install cryptography

    python tools/tetrakey.py init      KEYS                 two root keys and a release key, with two different passwords
    python tools/tetrakey.py sign      KEYS PACKAGE.zip OUT  signs a theme or extension
    python tools/tetrakey.py renew     KEYS OUT              a new end date for the list (also after rotate)
    python tools/tetrakey.py withdraw  KEYS OUT ID VERSION "reason"
    python tools/tetrakey.py rotate    KEYS --root FILE      a new release key, the old one withdrawn (asks for a root key)

KEYS is a folder that only you hold (a USB stick). It must not be inside a Git folder. KEYS/trust.json is public: it goes into the program
as cms_core/packages/trust.json. The list of your packages (KEYS/index.json) and a copy of each (KEYS/packages) live in KEYS too.

OUT only receives: sign, renew and withdraw write the list and every <id>-<version>.tetrapkg there again, and never read anything from it,
so whoever can change OUT (a web server) cannot get something signed.
"""
import argparse
import base64
import datetime
import getpass
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from cms_core.packages import format as signed  # noqa: E402



def ask(prompt):
    return getpass.getpass(prompt).encode()


def new_password(what, other=None):
    while True:
        first = ask(f"New password for the {what} (at least 12 characters): ")
        if len(first) >= 12 and first != other and first == ask(f"The {what} password again: "):
            return first
        print("Too short, the two differ, or it is the password of the other key.")


def save_key(path, password):
    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.BestAvailableEncryption(password)))
    return public(key)


def load_key(path, password):
    try:
        return serialization.load_pem_private_key(path.read_bytes(), password)
    except (ValueError, TypeError):
        sys.exit(f"Wrong password, or {path.name} is damaged.")


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def write_paper(folder, name, paper, key):
    data = json.dumps(paper, indent=1, sort_keys=True).encode()
    signature = base64.b64encode(key.sign(signed.context(name) + data)).decode()
    (folder / f"{name}.json").write_bytes(data)
    (folder / f"{name}.sig").write_text(json.dumps({"signatures": [{"key": public(key), "sig": signature}]}), encoding="utf-8")


def read(folder, name, default):
    path = folder / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def days(name):
    return (datetime.date.today() + datetime.timedelta(days=signed.DAYS[name])).isoformat()


def init(args):
    keys = args.keys
    if any((parent / ".git").exists() for parent in (keys.resolve(), *keys.resolve().parents)):
        sys.exit("Choose a folder outside any Git folder: private keys must never be committed.")
    keys.mkdir(parents=True, exist_ok=True)
    if any(keys.glob("*.key")):
        sys.exit("There are keys here already. Nothing was changed.")
    root_password = new_password("root keys")
    release_password = new_password("release key", root_password)
    roots = [save_key(keys / f"root-{n}.key", root_password) for n in "ab"]
    release = save_key(keys / "release.key", release_password)
    write_paper(keys, "keys", {"type": "keys", "number": 1, "expires": days("keys"), "release": [release], "revoked": []},
                load_key(keys / "root-a.key", root_password))
    (keys / "trust.json").write_text(json.dumps({"root": roots, "min_keys": 0, "min_index": 0}, indent=1), encoding="utf-8")
    print(f"""Done, in {keys}.
NOW MOVE BOTH root keys out of this folder: root-a.key to one stick, root-b.key to another, kept in another place.
Signing needs only the release key, so the root keys are never plugged in with it.
trust.json is public and goes into the program.""")


def stored(keys, entry):
    return keys / "packages" / f"{entry['kind']}-{entry['id']}-{entry['version']}.zip"


def publish(keys, out, packages, new=None):
    """A new signed list in KEYS, then OUT written from KEYS alone. new: the bytes of the package that `packages` ends with."""
    contents = {}
    for entry in packages:
        name = (entry["kind"], entry["id"], entry["version"])
        if new is not None and entry is packages[-1]:
            contents[name] = new
        else:
            path = stored(keys, entry)
            contents[name] = path.read_bytes() if path.exists() else b""
        if hashlib.sha256(contents[name]).hexdigest() != entry["sha256"]:
            sys.exit(f"{stored(keys, entry)} is missing or is not the package that was signed.")
        print(f"  {entry['kind']:9} {entry['id']} {entry['version']}" + (f"  WITHDRAWN: {entry['withdrawn']}" if entry["withdrawn"] else ""))
    print("These will be signed. Stop with Ctrl+C if one of them is not yours.")
    release = load_key(keys / "release.key", ask("Password of the release key: "))
    number = read(keys, "index", {"number": 0})["number"] + 1
    if new is not None:
        (keys / "packages").mkdir(exist_ok=True)
        stored(keys, packages[-1]).write_bytes(new)
    write_paper(keys, "index", {"type": "index", "number": number, "expires": days("index"), "packages": packages}, release)
    out.mkdir(parents=True, exist_ok=True)
    papers = ("keys.json", "keys.sig", "index.json", "index.sig")
    for name in papers:
        (out / name).write_bytes((keys / name).read_bytes())
    for (_, ident, version), package in contents.items():  # every bundle carries the list of today
        with zipfile.ZipFile(out / f"{ident}-{version}.tetrapkg", "w", zipfile.ZIP_DEFLATED) as archive:
            for name in papers:
                archive.write(keys / name, name)
            archive.writestr("package.zip", package)
    print(f"Written again, in {out}: {len(contents)} .tetrapkg files.")


def listed(keys):
    return read(keys, "index", {"packages": []})["packages"]


def sign(args):
    package = args.package.read_bytes()
    if len(package) > signed.MAX_PACKAGE:
        sys.exit("The package is too large.")
    with zipfile.ZipFile(args.package) as archive:
        names = archive.namelist()
    kind = next((kind for kind, name in signed.MANIFESTS.items() if name in names), None)
    if not kind:
        sys.exit("There is no theme.json or extension.json at the top of the ZIP.")
    ident, version = signed.manifest_of(package, kind)
    old = listed(args.keys)
    same = [p for p in old if p["id"] == ident]
    if any(p["kind"] != kind for p in same):
        sys.exit(f"{ident} is the id of a {same[0]['kind']} already. Choose another id.")
    if any(signed.numbers(p["version"]) >= signed.numbers(version) for p in same):
        sys.exit(f"{ident} has version {max((p['version'] for p in same), key=signed.numbers)} already. Raise the version number.")
    print(f"Signing the {kind} {ident} {version}. Look at its code first: it runs on every site that installs it.")
    entry = {"kind": kind, "id": ident, "version": version, "size": len(package), "sha256": hashlib.sha256(package).hexdigest(), "withdrawn": None}
    publish(args.keys, args.out, [*old, entry], package)


def renew(args):
    publish(args.keys, args.out, listed(args.keys))


def withdraw(args):
    packages = listed(args.keys)
    found = [p for p in packages if (p["id"], p["version"]) == (args.id, args.version)]
    if not found:
        sys.exit("Not in the list.")
    for p in found:
        p["withdrawn"] = args.reason[:200]
    publish(args.keys, args.out, packages)
    print(f"""Withdrawn. A SITE HEARS OF IT ONLY when it installs a .tetrapkg made now: send the new files to every site, the one of
{args.id} {args.version} too (the site refuses it and says why). An installed copy is not switched off.""")


def rotate(args):
    keys = args.keys
    paper = read(keys, "keys", None)
    if not paper:
        sys.exit("No keys.json here.")
    source = args.root or keys / "root-a.key"
    if not source.exists():
        sys.exit(f"{source} is not there. Plug in a stick with a root key and name the file: --root E:\\root-a.key")
    password = ask("Password of the root key: ")
    root = load_key(source, password)
    release = save_key(keys / "release.key.new", new_password("release key", password))
    write_paper(keys, "keys", {"type": "keys", "number": paper["number"] + 1, "expires": days("keys"), "release": [release],
                               "revoked": sorted({*paper["revoked"], *paper["release"]})}, root)
    (keys / "release.key.new").replace(keys / "release.key")
    print("New release key. Now run: tetrakey.py renew KEYS OUT, and send the new .tetrapkg files to the sites.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function, extra in (("init", init, ()), ("sign", sign, ("package", "out")), ("renew", renew, ("out",)),
                                  ("withdraw", withdraw, ("out", "id", "version", "reason")), ("rotate", rotate, ())):
        command = commands.add_parser(name)
        command.add_argument("keys", type=Path)
        for word in extra:
            command.add_argument(word, type=Path if word in ("package", "out") else str)
        if name == "rotate":
            command.add_argument("--root", type=Path)
        command.set_defaults(function=function)
    args = parser.parse_args(argv)
    args.function(args)


if __name__ == "__main__":
    main()
