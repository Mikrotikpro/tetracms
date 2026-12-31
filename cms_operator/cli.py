"""python -m cms_operator.cli <command>, in the operator container; on the server: `cms <command>` (deploy/cms).

Whoever can type this has the server, so nothing here asks for a password. Web cannot reach any of it.
"""
import getpass
import json
import sys
import time

from . import notice, switch
from .__main__ import log_to_console, operator_from
from .state import read_json, remove, write_atomic

KIND = {"backup.restore": "restore a backup", "backup.back": "go back to the state before a restore"}


def show(report, out):
    if not report:
        return
    out(f"   made {report['created']}, scope {report['scope']}" + (", FROM ANOTHER INSTALLATION" if report["foreign"] else ""))
    out(f"   would be lost: {report['lost'].get('users', 0)} users, {report['lost'].get('orders', 0)} orders made since")
    for table, (inside, now) in sorted(report["counts"].items()):
        if inside != now:
            out(f"   {table}: {now} rows now, {inside} in the file")
    if report.get("themes_removed"):
        out("   installed themes of the file are NOT restored (install them again): " + ", ".join(map(str, report["themes_removed"])))
    out("   can enter the panel in the file: " + (", ".join(
        person["email"] + (" (superuser)" if person["superuser"] else "") for person in report["staff"]) or "nobody"))
    if report.get("staff_more"):
        out(f"   AND {report['staff_more']} MORE who can enter the panel, not shown")
    for word, rows in report["differences"].items():
        out(f"   DIFFERENT {word.replace('_', ' ')}:")
        for row in rows:
            out(f"      {json.dumps(row, ensure_ascii=False)}")
        if report.get("more", {}).get(word):
            out(f"      AND {report['more'][word]} MORE, not shown")


def confirm(operator, ask, out):
    waiting = operator.waiting_jobs()
    if not waiting:
        out("Nothing waits for a confirmation.")
    for job in waiting:
        # repr and json: nothing that came with the file may move the cursor of the terminal.
        out(f"\n{KIND[job['kind']]}: {job['target']!r}   SHA-256 {job['sha256'][:12]}")
        show(job["report"], lambda line: out(_printable(line)))
        if ask("Type YES to do this now: ") == "YES":
            write_atomic(operator.paths.private / "confirm" / job["id"], job["sha256"].encode())
            out("Confirmed. It starts within a few seconds; see `cms status`.")
        else:
            out("Not confirmed.")


def _printable(line):
    return "".join(c if c.isprintable() or c == "\u200c" else "?" for c in line)


def status(operator, ask, out):
    alive = operator.paths.state / "alive"
    out(f"operator: last sign of life {int(time.time() - int(alive.read_text()))} s ago" if alive.exists() else "operator: never ran")
    if switch.frozen_path(operator.paths).exists():
        out("THE SITE IS FROZEN: a switch is running or was cut off; the operator finishes it at its start.")
    for job in operator.waiting_jobs():
        left = "waits for `cms confirm`" if job["terminal"] else f"starts in {max(0, int(job['due'] - time.time()))} s"
        out(f"waiting: {KIND[job['kind']]} {job['target']!r}, {left}")
    for entry in (read_json(operator.paths.state / "backups.json") or [])[:5]:
        out(f"backup {entry['id']}  {entry['size'] / 2 ** 20:.1f} MB  trial restore: {entry['trial'] or '-'}")
    if (operator.paths.state / "night_failed").exists():
        out("THE LAST NIGHTLY BACKUP FAILED: docker compose logs operator")
    if not notice.configured(operator.paths):
        out("No notice is set: nobody will be warned before a restore (cms notice).")


def back(operator, ask, out):
    history = operator.history()
    if not history:
        out("There is nothing to go back to (the state from before a restore is kept for seven days).")
        return
    entry = history[-1]
    out(f"Back to the site as it was before the switch of {time.strftime('%Y-%m-%d %H:%M', time.localtime(entry['time']))}.")
    out("What was written or bought since then will not be on the site.")
    if ask("Type YES: ") == "YES":
        write_atomic(operator.paths.private / "orders" / f"{entry['mark']}.json", {"mark": entry["mark"]})
        out("It starts within a few seconds; see `cms status`.")
    else:
        out("Nothing was done.")


def show_backup_key(operator, ask, out):
    out("This opens every backup file in the folder of the server. Keep it where you keep your passwords.")
    out(operator.backup_key)


def set_notice(operator, ask, out, secret=getpass.getpass):
    token = secret("Token of the Telegram bot (empty: no notices): ").strip()
    if not token:
        remove(operator.paths.private / "notice.json")
    else:
        write_atomic(operator.paths.private / "notice.json", {"token": token, "chat": ask("Chat id: ").strip()})
        out("Sent." if notice.send(operator.paths, "پیام آزمایشی: هشدارهای بازگردانی به همین‌جا می‌آید.") else "Telegram did not take it. Check both.")
    operator.tell_info()


COMMANDS = {"confirm": confirm, "status": status, "back": back, "show-backup-key": show_backup_key, "notice": set_notice}


def main():
    log_to_console()
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit("cms " + " | ".join(COMMANDS))
    operator = operator_from()
    operator.prepare()
    COMMANDS[sys.argv[1]](operator, input, print)


if __name__ == "__main__":
    main()
