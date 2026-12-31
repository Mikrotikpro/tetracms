"""Checks a draft of the code editor in a process of its own, with a limit of time and memory, so that a template that never
ends stops there and not in the web server.

    python -m cms_core.theming.sandbox < {"files": {path: base64}, "parent": {path: base64}}

Answers one line of JSON: {"error": ""} when the theme may be saved. The memory and processor limits exist on Linux only; the time
limit of the parent process holds everywhere.
"""
import base64
import json
import logging
import os
import subprocess
import sys

log = logging.getLogger("cms")
SECONDS, MEMORY = 5, 256 * 1024 * 1024
WALL = 20  # also the start of the process
ENDLESS = "بررسی قالب بیش از حد طول کشید. حلقه‌ها و includeها را کم کنید."


def pack(files):
    return {name: base64.b64encode(data).decode() for name, data in files.items()}


def problem(files, parent):
    """Why this child theme may not be saved, or "". files and parent: {path: bytes}."""
    from django.conf import settings

    # The same settings and import paths as this process, however it was started.
    env = {"DJANGO_SETTINGS_MODULE": "config.settings", **os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
           "PYTHONUTF8": "1"}
    done = None
    try:
        done = subprocess.run([sys.executable, "-m", "cms_core.theming.sandbox"], cwd=settings.BASE_DIR, env=env, timeout=WALL,
                              input=json.dumps({"files": pack(files), "parent": pack(parent)}).encode(), capture_output=True)
        return str(json.loads(done.stdout.splitlines()[-1])["error"])
    except subprocess.TimeoutExpired:
        return ENDLESS
    except (ValueError, IndexError, KeyError, OSError) as error:  # killed for its memory or time, or it could not start
        log.error("the check of a theme did not finish: %s %s", error, done.stderr[-1500:] if done else "")
        return "بررسی قالب ناتمام ماند (زمان یا حافظهٔ زیاد). قالب ذخیره نشد."


def limit():
    try:
        import resource
        import signal

        now = int(open("/proc/self/statm").read().split()[0]) * resource.getpagesize()
        resource.setrlimit(resource.RLIMIT_AS, (now + MEMORY, now + MEMORY))
        signal.alarm(SECONDS)  # the default of the signal ends the process
    except (ImportError, OSError, ValueError, AttributeError):
        pass


def main():
    import django

    django.setup()
    from cms_core.theming import engine, package

    asked = json.load(sys.stdin)
    files, parent = ({name: base64.b64decode(data) for name, data in asked[key].items()} for key in ("files", "parent"))
    limit()
    try:
        package.check(files, (package.manifest(parent, installed_from_zip=False), parent), installed_from_zip=False)
        error = ""
    except engine.ThemeError as found:
        error = str(found)
    except Exception as found:  # the message of whatever else went wrong, never a traceback
        error = f"{type(found).__name__}: {str(found)[:200]}"
    print(json.dumps({"error": error}))


if __name__ == "__main__":
    main()
