"""Extensions from the server's terminal, the only way code gets into the site. See docs/arch/07-extensions.md."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from cms_core.ext import package, runtime
from cms_core.packages import gate
from cms_core.models import Extension

WARNING = "An extension can do everything the site can do. Install only what you trust, and take a backup first."


def write(root, name, data):
    """In one step: the site sees the old list or the new one, never half of it."""
    temporary = root / f"{name}.tmp"
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temporary, root / name)


class Command(BaseCommand):
    help = "list | install <zip> | on <id> | off <id> | back | safe on|off"

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["list", "install", "on", "off", "back", "safe", "probe"])
        parser.add_argument("what", nargs="?", default="")

    def handle(self, action, what, **options):
        if not settings.EXTENSIONS_ROOT:
            raise CommandError("EXTENSIONS_ROOT is not set.")
        root = Path(settings.EXTENSIONS_ROOT)
        try:
            data = runtime.read(root)
            if action == "probe":
                return self.probe(what)
            if action == "list":
                return self.show(data)
            if action == "safe":
                if what not in ("on", "off"):
                    raise CommandError("safe on, or safe off")
                write(root, "current.json", {**data, "safe": what == "on"})
            elif action == "back":
                if not (root / "previous.json").exists():
                    raise CommandError("There is no earlier list to go back to.")
                write(root, "current.json", {**runtime.read(root, "previous.json"), "safe": data.get("safe", False)})
            elif action in ("on", "off"):
                self.switch(root, data, what, action == "on")
            else:
                self.install(root, data, what)
        except (OSError, ValueError, package.PackageError, gate.Refused) as error:
            raise CommandError(str(error)) from None
        self.stdout.write("Done. Restart the site so that it takes effect.")

    def show(self, data):
        on = set(Extension.objects.filter(on=True).values_list("ident", flat=True))
        for row in data["extensions"]:
            state = "on" if row.get("enabled", True) and row["id"] in on else "off"
            self.stdout.write(f"{row['id']:20} {row['version']:10} {state}")
        for ident, why in runtime.BROKEN.items():
            self.stdout.write(f"broken: {ident}: {why}")
        if data.get("safe"):
            self.stdout.write("Safe Mode is on.")

    def switch(self, root, data, ident, on):
        row = next((row for row in data["extensions"] if row["id"] == ident), None)
        if not row:
            raise CommandError("Not installed.")
        row["enabled"] = on
        write(root, "current.json", data)
        Extension.objects.update_or_create(ident=ident, defaults={"on": on, "last_error": ""})

    def install(self, root, data, source):
        inner, signed, seen = gate.open_package(Path(source).read_bytes(), "extension", settings.EXTENSION_DEV_MODE)
        info, files = package.check(inner)
        if seen and (info["id"], info["version"]) != (seen["id"], seen["version"]):
            raise CommandError("The package is not the one that was signed.")
        ident, version = info["id"], info["version"]
        old = next((row for row in data["extensions"] if row["id"] == ident), None)
        if old and [int(n) for n in version.split(".")] <= [int(n) for n in old["version"].split(".")]:
            raise CommandError(f"Installed is {old['version']}. A new package needs a higher version.")
        self.stdout.write(WARNING)
        target = root / ident / version
        unpacked = root / ident / f"{version}.tmp"
        shutil.rmtree(unpacked, ignore_errors=True)
        shutil.rmtree(target, ignore_errors=True)  # of an attempt that did not finish: it is in no list
        for path, content in files.items():
            (unpacked / path).parent.mkdir(parents=True, exist_ok=True)
            (unpacked / path).write_bytes(content)
        os.replace(unpacked, target)
        new = {"id": ident, "version": version, "signed": signed, "enabled": True, "routes": info.get("routes", []), "public_tables": info.get("public_tables", [])}
        changed = {**data, "safe": False, "extensions": [*(row for row in data["extensions"] if row["id"] != ident), new]}
        write(root, "candidate.json", changed)
        try:
            # In a process of its own: a broken package breaks only that one.
            self.child(root, "extension", "probe", ident)
            self.child(root, "migrate", "--noinput")
        except CommandError:
            shutil.rmtree(target, ignore_errors=True) if not old or old["version"] != version else None
            raise
        finally:
            (root / "candidate.json").unlink(missing_ok=True)
        write(root, "previous.json", data)
        write(root, "current.json", {**changed, "safe": data.get("safe", False)})  # an install does not end Safe Mode
        Extension.objects.update_or_create(ident=ident, defaults={"on": True, "last_error": ""})
        gate.remember(seen)

    def child(self, root, *command):
        env = {**os.environ, "CMS_EXTENSIONS_STATE": "candidate.json", "CMS_SAFE_MODE": "0"}
        done = subprocess.run([sys.executable, str(settings.BASE_DIR / "manage.py"), *command], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        if done.returncode:
            raise CommandError(f"The package did not pass, nothing was activated:\n{(done.stdout + done.stderr)[-2000:]}")

    def probe(self, ident):
        """Loads the site with the candidate list: does it start, do its addresses load, are its tables its own?"""
        from django.apps import apps
        from django.urls import get_resolver

        if ident not in runtime.LOADED or ident in runtime.BROKEN:
            raise CommandError(f"{ident}: {runtime.BROKEN.get(ident, 'not loaded')}")
        for model in apps.get_app_config(ident).get_models():
            if not model._meta.db_table.startswith(f"{ident}_"):
                raise CommandError(f"the table {model._meta.db_table} must begin with {ident}_")
        get_resolver().url_patterns  # an import error in an address list appears now, not at the first visitor
        call_command("check")
        call_command("makemigrations", ident, check=True, dry_run=True)
