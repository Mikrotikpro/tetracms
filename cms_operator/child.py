"""python -m cms_operator.child <command>: everything that needs Django. The database is the one of the variable DB_NAME.

Reads one JSON object from standard input (passwords never stand in the command), writes one line "RESULT {json}".
Exit code 0, or 2 when the job is refused: then the result says why.
"""
import json
import os
import sys


def _export(args):
    from cms_core.backup_file import export

    manifest = export.export(args["out"], args["password"], site=args["site"], scope=args["scope"], videos=args["videos"],
                             log_n=args["log_n"], limits=_limits(args))
    return {"rows": {name: entry["rows"] for name, entry in manifest["files"].items() if "rows" in entry},
            "files": len(manifest["files"]), "missing": manifest["missing"]}


def _load(args):
    from cms_core.backup_file import load

    return load.load(args["file"], args["password"], media=args["media"], receipts=args["receipts"], parked=args["parked"],
                     site=args["site"], live_db=args.get("live_db", ""), user_id=args.get("user"), videos=args.get("videos"),
                     untrusted=args.get("untrusted", False),
                     limits=_limits(args))


def _inspect(args):
    from cms_core.backup_file import container, inspect

    with container.opened(args["file"], args["password"], _limits(args)) as box:
        return inspect.inspect(box, args["site"], args.get("untrusted", False))


def _check(args):
    from cms_core.backup_file import check

    return {"addresses": check.check()}


def _migrate(args):
    from django.core.management import call_command

    from cms_core.backup_file import wash

    call_command("migrate", verbosity=0, interactive=False)
    wash.extensions()  # going back to an older database opens nothing that was closed since
    return {}


def _auth(args):
    """Is this an active superuser, and (with a proof) is it really them? See OP-3 and OP-4."""
    from django.db import transaction

    from cms_core import security, two_step
    from cms_core.base.models import User

    user = User.objects.filter(pk=args["user"], is_active=True, is_superuser=True).first()
    if not user:
        return {"problem": "person"}
    proof = args.get("proof")
    if proof is not None:
        if not user.check_password(str(proof.get("password", ""))):
            return {"problem": "password"}
        device = security.device_of(user)
        if args.get("second_step") and not device:
            return {"problem": "two_step"}
        if device:
            code = two_step.tidy(str(proof.get("code", "")))
            with transaction.atomic():  # the number is used up in the same step
                if not (two_step.use_number if len(code) == 6 else two_step.use_backup_code)(device, code):
                    return {"problem": "code"}
    return {"problem": "", "email": user.email}


def _limits(args):
    import dataclasses

    from cms_core.backup_file import container

    return dataclasses.replace(container.LIMITS, **args.get("limits", {}))


COMMANDS = {"export": _export, "load": _load, "inspect": _inspect, "check": _check, "auth": _auth, "migrate": _migrate}


def main():
    command = COMMANDS[sys.argv[1]]
    args = json.load(sys.stdin)
    memory = args.pop("memory", 0)
    if memory and os.name == "posix":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    # The operator holds the database role that can do more than the site: it never runs the code of an extension. Their tables go into a
    # full backup like all tables, stay out of one of "content and settings", and are set aside by a restore, which says so.
    os.environ["EXTENSIONS_ROOT"] = ""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from cms_core.backup_file import container

    try:
        result, code = command(args), 0
    except container.Refused as error:
        result, code = {"error": type(error).__name__, "detail": str(error)}, 2
    sys.stdout.write("\nRESULT " + json.dumps(result, default=str) + "\n")
    sys.exit(code)


if __name__ == "__main__":
    main()
