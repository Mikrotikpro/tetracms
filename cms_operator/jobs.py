"""The fixed list of jobs, the check of a request and one job at a time (docs/arch/03, sections 1, 3, 4).

Web asks, the operator decides: everything in a request is checked here again, and a request names no path, command or address.
"""
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from cms_core.backup_file import agefile, container, seal

from . import db, notice, switch
from .messages import TEXTS
from .state import read_json, remove, write_atomic

log = logging.getLogger("operator")

KEYS = {"v", "id", "kind", "target", "options", "user", "created", "proof"}
TARGET = re.compile(r"[a-z0-9-]{1,64}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
# kind: (does it need password and code, the options it may have)
KINDS = {
    "backup.create": (False, {"videos", "scope"}),
    "backup.check": (False, {"password"}),
    "backup.stop": (False, set()),
    "backup.prepare": (True, {"password"}),
    "backup.delete": (True, set()),
    "backup.restore": (True, {"password"}),
    "backup.back": (True, set()),
}
FRESH = 600  # a request is good for ten minutes
HOURLY = 20
WRONG, WRONG_TIME = 5, 900
DAY = 24 * 3600
KEEP_OLD = 7 * DAY  # the database and folders from before a restore
KEEP_NIGHT, KEEP_SUNDAYS, KEEP_ASKED = 14, 4, 5


class Refused(db.Failed):
    pass


class Operator:
    def __init__(self, server, paths, *, site_url="", wait=600, confirm_all=False, log_n=agefile.LOG_N, limits=None, child_env=None,
                 now=time.time, timeout=4 * 3600, memory=1536 * 2 ** 20):
        self.server, self.paths, self.now = server, paths, now
        self.site_name = urlsplit(site_url).hostname or ""
        self.wait, self.confirm_all, self.log_n = wait, confirm_all, log_n
        self.limit_changes = limits or {}
        self.limits = container.Limits(**self.limit_changes)
        self.child_env, self.timeout, self.memory = child_env or {}, timeout, memory
        self.looked = None
        self.stopping = False

    # ---------- what stays

    def prepare(self):
        """Keys and folders. Also the command `cms` calls this, so it starts no job."""
        self.paths.make()
        for name, make in (("seal.key", lambda: X25519PrivateKey.generate().private_bytes_raw()),
                           ("backup.key", lambda: secrets.token_hex(32).encode()), ("site_id", lambda: str(uuid.uuid4()).encode())):
            if not (self.paths.private / name).exists():
                write_atomic(self.paths.private / name, make())
        self.key = X25519PrivateKey.from_private_bytes((self.paths.private / "seal.key").read_bytes())
        self.backup_key = (self.paths.private / "backup.key").read_text()
        self.site_id = (self.paths.private / "site_id").read_text()
        for folder in ("seen", "confirm", "orders", "parked"):
            (self.paths.private / folder).mkdir(exist_ok=True)

    def start(self):
        """At every start: finish the journal, throw away half-done work."""
        self.prepare()
        write_atomic(self.paths.state / "operator.pub", self.key.public_key().public_bytes_raw(), 0o644)
        self.tell_info()
        self.finish_switch()
        for name in (f"{self.server.site}_new", f"{self.server.site}_check"):
            self.server.drop(name)
        self.clear_work()
        for path in (self.paths.state / "status").glob("*.json"):
            found = read_json(path) or {}
            if found.get("state") == "running":
                self.status(found["id"], found["kind"], "failed", "interrupted")
        self.clean()
        self.publish()

    def finish_switch(self):
        """A switch that was cut off, at the start or by an error of the database server: the site stays closed until it is finished."""
        if not switch.journal_path(self.paths).exists():
            remove(switch.frozen_path(self.paths))
            return
        if switch.finish(self.server, self.paths, self.verify_live) == "back":
            self.turned_back()
        self.publish()

    def clear_work(self):
        shutil.rmtree(self.paths.private / "work", True)
        (self.paths.private / "work").mkdir(exist_ok=True)
        for root in (self.paths.media, self.paths.receipts):
            for folder in [*root.glob(".new-*"), *root.glob(".failed-*")]:
                shutil.rmtree(folder, True)

    def tell_info(self):
        write_atomic(self.paths.state / "info.json", {"notice": notice.configured(self.paths) is not None, "confirm_all": self.confirm_all}, 0o644)

    def status(self, job, kind, state, text="", result=None, step=""):
        write_atomic(self.paths.state / "status" / f"{job}.json", {
            "id": job, "kind": kind, "state": state, "step": step, "percent": 100 if state == "done" else 0,
            "text": TEXTS.get(text or state, TEXTS["internal"]), "result": result or {}, "updated": int(self.now())}, 0o644)

    def made(self):
        return read_json(self.paths.private / "made.json") or {}

    def remember(self, made):
        write_atomic(self.paths.private / "made.json", made)
        self.publish()

    def backup_path(self, name):
        return self.paths.backups / f"{name}.cmsbackup"

    def history(self):
        """The states from before a restore that can still be gone back to, newest last."""
        return read_json(self.paths.private / "history.json") or []

    def publish(self):
        """What web may know about the backups and the last switch."""
        have = self.server.databases()
        made = self.made()
        listed = [{"id": name, **{k: v for k, v in entry.items() if k != "sha256"}} for name, entry in made.items()
                  if self.backup_path(name).exists()]
        write_atomic(self.paths.state / "backups.json", sorted(listed, key=lambda e: e["id"], reverse=True), 0o644)
        history = [e for e in self.history() if switch.old_name(self.server, e["mark"]) in have]
        write_atomic(self.paths.state / "current.json", {"back": history[-1] if history else None}, 0o644)

    # ---------- one round

    def tick(self):
        write_atomic(self.paths.state / "alive", str(int(self.now())).encode(), 0o644)
        self.finish_switch()
        self.orders()
        self.requests()
        self.pending()
        self.nightly()
        self.clean()

    # ---------- requests

    def requests(self):
        began = self.now()
        looked = self.looked if self.looked is not None else began
        found = []
        for path in self.paths.requests.glob("*.json"):
            try:
                found.append((path.lstat().st_mtime, path.name, path))
            except OSError:
                pass
        for _, _, path in sorted(found):
            if self.stopping:
                return
            self.one_request(path, looked)
        self.looked = began  # not the end: a request may arrive while a long job of this round runs

    def read_request(self, path):
        """The request, or None when it is not even that. The file is gone afterwards, whatever it held."""
        try:
            with _open_plain(path) as file:
                raw = file.read(16 * 1024 + 1)
            if len(raw) > 16 * 1024:
                raise ValueError("not a small file")
            data = json.loads(raw)
        except (OSError, ValueError, RecursionError) as error:
            log.warning("request %s is not readable: %s", path.name[:60], type(error).__name__)
            data = None
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, True)
            else:
                path.unlink()
        except OSError:
            log.warning("request %s cannot be removed", path.name[:60])
            return None
        return data

    def one_request(self, path, looked):
        name = path.stem
        data = self.read_request(path)
        if not UUID.fullmatch(name):
            return
        if (self.paths.private / "seen" / name).exists():
            log.warning("request %s came twice", name)
            return
        kind = data.get("kind") if isinstance(data, dict) and isinstance(data.get("kind"), str) else ""
        try:
            self.check_shape(name, data)
            # Written down before anything is done: after a power cut it does not run a second time.
            write_atomic(self.paths.private / "seen" / name, b"stop" if kind == "backup.stop" else b"")
            self.check_time(data, looked)
            self.run(data)
        except db.Failed as error:
            log.warning("request %s (%s) refused: %s %s", name, kind, error.code, error.detail)
            self.status(name, kind if kind in KINDS else "", "refused" if isinstance(error, Refused) else "failed", error.code)
        except Exception:
            log.exception("request %s (%s)", name, kind)
            self.status(name, kind if kind in KINDS else "", "failed", "internal")

    def check_shape(self, name, data):
        def no(why):
            raise Refused("request", why)

        if not isinstance(data, dict) or set(data) != KEYS:
            no("keys")
        if data["v"] != 1 or data["id"] != name:
            no("version or id")
        if data["kind"] not in KINDS:
            no("kind")
        proof, options = KINDS[data["kind"]]
        if not isinstance(data["options"], dict) or set(data["options"]) - options:
            no("options")
        for key, value in data["options"].items():
            if not (isinstance(value, bool) if key == "videos" else value in ("full", "content") if key == "scope" else isinstance(value, str)):
                no(f"option {key}")
        if type(data["user"]) is not int or not isinstance(data["created"], str) or not isinstance(data["proof"], str):
            no("kinds of values")
        target = data["target"]
        if not isinstance(target, str) or (target != "" if data["kind"] == "backup.create" else not TARGET.fullmatch(target)):
            no("target")
        if bool(data["proof"]) != proof:
            no("proof")

    def check_time(self, data, looked):
        try:
            created = datetime.strptime(data["created"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            raise Refused("request", "created") from None
        # The way out never grows old and is never used up: not by the person, not by whoever filled the hour, not by an operator
        # that stood still. It can only stop a job that waits.
        if data["kind"] == "backup.stop":
            return
        # Measured from the last look: what arrived while a long job ran has not grown old.
        if not looked - FRESH <= created <= self.now() + 120:
            raise Refused("old")
        recent = [p for p in (self.paths.private / "seen").iterdir() if p.stat().st_mtime > self.now() - 3600 and not p.stat().st_size]
        if len(recent) > HOURLY:
            raise Refused("often")

    def child(self, command, args, **more):
        env = {**self.child_env, **more.pop("env", {}), "STATE_ROOT": ""}  # a child must answer although the site is frozen
        return db.child(self.server, command, {**args, **({"limits": self.limit_changes} if command in ("export", "load", "inspect") else {})},
                        env=env, timeout=self.timeout, memory=self.memory, **more)

    def open_sealed(self, data, token, what):
        try:
            return seal.unseal(self.key, token, data["id"], data["kind"], data["target"], what)
        except seal.BadSeal as error:
            raise Refused("request", str(error)) from None

    def check_person(self, data):
        """Class A: active and superuser, asked in the database. Class B: also password and code."""
        args = {"user": data["user"]}
        if KINDS[data["kind"]][0]:
            wrong = [at for at in read_json(self.paths.private / "wrong.json", []) if at > self.now() - WRONG_TIME]
            if len(wrong) >= WRONG:
                raise Refused("locked")
            proof = self.open_sealed(data, data["proof"], "proof")
            if not isinstance(proof, dict) or not all(isinstance(v, str) for v in proof.values()):
                raise Refused("request", "proof")
            if data["kind"] in ("backup.restore", "backup.back") and proof.get("site", "").strip().lower() != self.site_name:
                raise Refused("name")
            args["proof"] = {"password": proof.get("password", ""), "code": proof.get("code", "")}
            args["second_step"] = data["kind"] == "backup.prepare"  # the data leaves the server: a password alone is not enough
        found = self.child("auth", args)
        if found["problem"]:
            if found["problem"] in ("password", "code"):
                write_atomic(self.paths.private / "wrong.json", [*wrong, self.now()])
            raise Refused(found["problem"])

    def run(self, data):
        self.check_person(data)
        job, kind = data["id"], data["kind"]
        self.status(job, kind, "running")  # looking at a large file takes long; a restore says "waiting" afterwards
        handler = getattr(self, "do_" + kind.split(".")[1])
        result = handler(data)
        if result is not None:
            self.status(job, kind, "done", result=result)

    # ---------- backups

    def backup_of(self, target):
        entry = self.made().get(target)
        if not entry or not self.backup_path(target).is_file():
            raise Refused("target")
        return entry

    def make(self, kind, scope="full", videos=False):
        stamp = datetime.fromtimestamp(self.now()).strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}-{kind}"
        while self.backup_path(name).exists():
            name += "-2"
        path = self.backup_path(name)
        result = self.child("export", {"out": str(path), "password": self.backup_key, "site": self.site_id, "scope": scope,
                                       "videos": videos, "log_n": self.log_n})
        made = self.made()
        made[name] = {"kind": kind, "made": int(self.now()), "size": path.stat().st_size, "sha256": _hash(path), "scope": scope,
                      "videos": videos, "trial": "", "missing": len(result["missing"])}
        self.remember(made)
        return name

    def do_create(self, data):
        options = data["options"]
        return {"backup": self.make("asked", options.get("scope", "full"), options.get("videos", False))}

    def do_delete(self, data):
        self.backup_of(data["target"])
        made = self.made()
        del made[data["target"]]
        remove(self.backup_path(data["target"]))
        remove(self.backup_path(data["target"] + "-download"))
        self.remember(made)
        return {}

    def do_prepare(self, data):
        """A copy with the password that the person chose; the body stays as it is."""
        entry = self.backup_of(data["target"])
        password = self.open_sealed(data, data["options"].get("password", ""), "password")
        if not isinstance(password, str) or len(password) < 12:
            raise Refused("short")
        container.check_space(self.paths.backups, entry["size"], self.limits)
        out = self.backup_path(data["target"] + "-download")
        part = out.with_suffix(".part")
        try:
            with open(self.backup_path(data["target"]), "rb") as source, open(part, "wb") as target:
                agefile.rewrap(source, self.backup_key, target, password, self.log_n)
            os.replace(part, out)
            os.utime(out, (self.now(), self.now()))
        finally:
            remove(part)
        # Remembered for good: this very file, sent back, is ours. Anything else that is uploaded counts as from elsewhere.
        write_atomic(self.paths.private / "given.json", [*read_json(self.paths.private / "given.json", []), _hash(out)])
        return {"file": out.name}

    def upload(self, data, work):
        """Copies an uploaded file into the work folder and locks it with our key. Returns the path and the hash of what was uploaded."""
        source = self.paths.requests / "incoming" / f"{data['target']}.part"
        try:
            if not stat.S_ISREG(source.lstat().st_mode):
                raise Refused("target")
        except OSError:
            raise Refused("target") from None
        password = self.open_sealed(data, data["options"].get("password", ""), "password") if data["options"].get("password") else ""
        size = source.stat().st_size
        if size > self.limits.total:
            raise Refused("file", "too large")
        container.check_space(work, 2 * size, self.limits)
        copy, ours = work / "uploaded", work / "source"
        sha = _copy(source, copy, self.limits.total)
        try:
            with open(copy, "rb") as file, open(ours, "wb") as out:
                agefile.rewrap(file, str(password), out, self.backup_key, self.log_n)
        except agefile.BadFile as error:
            raise db.Failed("file", str(error)) from None
        finally:
            copy.unlink()
        return ours, sha

    def untrusted(self, sha):
        """Is this not byte for byte a file that we made or gave out? What a file says about itself proves nothing."""
        return sha not in {entry["sha256"] for entry in self.made().values()} | set(read_json(self.paths.private / "given.json", []))

    def inspect(self, path, sha):
        return self.child("inspect", {"file": str(path), "password": self.backup_key, "site": self.site_id, "untrusted": self.untrusted(sha)})

    def work_folder(self, job):
        folder = self.paths.private / "work" / job
        shutil.rmtree(folder, True)
        folder.mkdir(parents=True)
        return folder

    def source(self, data, work):
        """The file that a request is about, copied into the work folder: one of our own backups, else an upload. Path and hash."""
        target = data["target"]
        if target not in self.made():
            return self.upload(data, work)
        entry = self.backup_of(target)
        container.check_space(work, entry["size"], self.limits)
        path = work / "source"
        sha = _copy(self.backup_path(target), path, self.limits.total)
        if sha != entry["sha256"]:
            raise db.Failed("file", "our own backup has changed on the disk")
        return path, sha

    def do_check(self, data):
        work = self.work_folder(data["id"])
        try:
            path, sha = self.source(data, work)
            return {"report": self.inspect(path, sha), "sha256": sha[:12]}
        finally:
            shutil.rmtree(work, True)

    # ---------- restore

    def waiting_jobs(self):
        return [found for path in sorted((self.paths.private / "pending").glob("*.json")) if (found := read_json(path))]

    def do_restore(self, data):
        """Looks at the file and then waits: ten minutes for our own, the terminal for a file from outside."""
        if self.waiting_jobs():
            raise Refused("busy")
        target, job = data["target"], data["id"]
        own = target in self.made()
        work = self.work_folder(job)
        try:
            path, sha = self.source(data, work)
            report = self.inspect(path, sha)
        except BaseException:
            shutil.rmtree(work, True)
            raise
        self.wait_for(job, "backup.restore", data["user"], terminal=not own or self.confirm_all, target=target, sha256=sha, report=report,
                      untrusted=self.untrusted(sha))

    def do_back(self, data):
        mark = self.find_old(data["target"])["mark"]
        if self.waiting_jobs():
            raise Refused("busy")
        self.wait_for(data["id"], "backup.back", data["user"], terminal=self.confirm_all, target=mark,
                      sha256=hashlib.sha256(mark.encode()).hexdigest(), report={})

    def wait_for(self, job, kind, user, *, terminal, **more):
        pending = {"id": job, "kind": kind, "user": user, "terminal": terminal, "due": None if terminal else self.now() + self.wait,
                   "expires": self.now() + DAY, **more}
        write_atomic(self.paths.private / "pending" / f"{job}.json", pending)
        state = "confirm" if terminal else "waiting"
        self.status(job, kind, state, result={"report": pending["report"], "due": pending["due"], "sha256": pending["sha256"][:12]})
        what = "بازگشت به حالت پیش از بازگردانی" if kind == "backup.back" else "بازگردانی بکاپ"
        when = "روی سرور باید با «cms confirm» تأیید شود." if terminal else f"تا {self.wait // 60} دقیقهٔ دیگر انجام می‌شود."
        notice.send(self.paths, f"{self.site_name}: {what} خواسته شد. {when} اگر شما نخواسته‌اید، در پنل متوقفش کنید.")

    def forget(self, job):
        remove(self.paths.private / "pending" / f"{job}.json")
        remove(self.paths.private / "confirm" / job)
        shutil.rmtree(self.paths.private / "work" / job, True)

    def do_stop(self, data):
        found = next((p for p in self.waiting_jobs() if p["id"] == data["target"]), None)
        if not found:
            raise Refused("target")
        self.forget(found["id"])
        self.status(found["id"], found["kind"], "refused", "stopped")
        return {}

    def pending(self):
        for job in self.waiting_jobs():
            self.stops()  # what ran before this may have taken long, and "stop" may have been pressed meanwhile
            if not (self.paths.private / "pending" / f"{job['id']}.json").exists():
                continue
            confirmed = self.paths.private / "confirm" / job["id"]
            # A yes is bound to the file that was shown.
            yes = confirmed.exists() and confirmed.read_text() == job["sha256"]
            if self.now() > job["expires"]:  # first: after days of standing still nothing old starts
                self.forget(job["id"])
                self.status(job["id"], job["kind"], "refused", "expired")
            elif job["kind"] == "backup.restore" and not (self.paths.private / "work" / job["id"] / "source").is_file():
                self.forget(job["id"])  # a restart threw the looked-at file away
                self.status(job["id"], job["kind"], "failed", "interrupted")
            elif yes or (not job["terminal"] and self.now() >= job["due"]):
                try:
                    # Ten minutes have passed: is the person still who they were?
                    if job["user"] is not None and self.child("auth", {"user": job["user"]})["problem"]:
                        raise Refused("person")
                    result = (self.restore if job["kind"] == "backup.restore" else self.back)(job)
                    self.status(job["id"], job["kind"], "done", result=result)
                except db.Failed as error:
                    log.error("%s %s failed: %s %s", job["kind"], job["id"], error.code, error.detail)
                    self.status(job["id"], job["kind"], "failed", error.code)
                    notice.send(self.paths, f"{self.site_name}: {TEXTS.get(error.code, TEXTS['internal'])}")
                except Exception:
                    log.exception("%s %s", job["kind"], job["id"])
                    self.status(job["id"], job["kind"], "failed", "internal")
                finally:
                    self.forget(job["id"])

    def stops(self):
        """Carries out the stop requests that lie there now; the others stay for the next round."""
        for path in self.paths.requests.glob("*.json"):
            try:
                with _open_plain(path) as file:
                    data = json.loads(file.read(16 * 1024 + 1))
            except (OSError, ValueError, RecursionError):
                continue
            if isinstance(data, dict) and data.get("kind") == "backup.stop":
                self.one_request(path, self.looked if self.looked is not None else self.now())

    def verify_live(self):
        self.child("check", {})

    def restore(self, job):
        self.status(job["id"], job["kind"], "running", step="load")
        mark, site = secrets.token_hex(6), self.server.site
        new, folder = f"{site}_new", f".new-{mark}"
        media, receipts = self.paths.media / folder, self.paths.receipts / folder
        try:
            self.server.create(new)
            report = self.child("load", {
                "file": str(self.paths.private / "work" / job["id"] / "source"), "password": self.backup_key, "site": self.site_id,
                "media": str(media), "receipts": str(receipts), "videos": str(self.paths.videos), "live_db": site, "user": job["user"],
                "parked": str(self.paths.private / "parked" / job["id"]), "untrusted": job.get("untrusted", True)}, database=new)
            self.status(job["id"], job["kind"], "running", step="check")
            self.child("check", {}, database=new, env={"MEDIA_ROOT": str(media), "RECEIPT_ROOT": str(receipts)})
            self.status(job["id"], job["kind"], "running", step="switch")
            self.switch_to(mark, job["id"], new, folder, self.history())
        finally:
            # After a switch nothing of these is left; a journal that is still there needs them at the next start.
            if not switch.journal_path(self.paths).exists():
                self.server.drop(new)
                for path in (media, receipts):
                    shutil.rmtree(path, True)
        notice.send(self.paths, f"{self.site_name}: بازگردانی انجام شد.")
        return report

    def find_old(self, job):
        found = next((entry for entry in self.history() if job in (entry["job"], entry["mark"])), None)
        if not found or switch.old_name(self.server, found["mark"]) not in self.server.databases():
            raise Refused("target")
        return found

    def back(self, job):
        entry = self.find_old(job["target"])
        self.status(job["id"], job["kind"], "running", step="switch")
        old, mark = switch.old_name(self.server, entry["mark"]), secrets.token_hex(6)
        # The site may have been updated since: the old database is brought up to this code first.
        self.server.open(old)
        try:
            self.child("migrate", {}, database=old)
            self.switch_to(mark, job["id"], old, f".old-{entry['mark']}", [e for e in self.history() if e["mark"] != entry["mark"]])
        finally:
            if old in self.server.databases() and not switch.journal_path(self.paths).exists():
                self.server.close(old)
        notice.send(self.paths, f"{self.site_name}: سایت به حالت پیش از بازگردانی برگشت.")
        return {}

    def switch_to(self, mark, job, source, folders, history):
        """The switch, with the way back written down before it: a power cut in the middle must not lose it."""
        before = self.history()
        write_atomic(self.paths.private / "history.json", [*history, {"mark": mark, "job": job, "time": int(self.now())}])
        try:
            result = switch.start(self.server, self.paths, mark, source, folders, f".old-{mark}", verify=self.verify_live)
        except BaseException:
            if not switch.journal_path(self.paths).exists():  # never begun
                write_atomic(self.paths.private / "history.json", before)
            raise
        if result == "back":
            self.turned_back()
            raise db.Failed("back", "the switched site did not answer")
        self.publish()

    def turned_back(self):
        """The old site is there again. What was tried is removed after seven days."""
        history = self.history()
        if history:
            write_atomic(self.paths.private / "failed.json", [*(read_json(self.paths.private / "failed.json") or []), history[-1]])
            write_atomic(self.paths.private / "history.json", history[:-1])
        self.publish()

    # ---------- the terminal

    def orders(self):
        """Left by `cms back` on the server: trusted, no password and no waiting."""
        for path in sorted((self.paths.private / "orders").glob("*.json")):
            order = read_json(path) or {}
            path.unlink()
            job = str(uuid.uuid4())
            try:
                self.back({"id": job, "kind": "backup.back", "target": str(order.get("mark", "")), "user": None})
                self.status(job, "backup.back", "done")
            except db.Failed as error:
                log.error("cms back: %s %s", error.code, error.detail)
                self.status(job, "backup.back", "failed", error.code)
            except Exception:
                log.exception("cms back")
                self.status(job, "backup.back", "failed", "internal")

    # ---------- the schedule

    def due_tonight(self):
        """The date whose 03:30 backup is still to be made, or ""."""
        now = datetime.fromtimestamp(self.now())
        at = now.replace(hour=3, minute=30, second=0, microsecond=0)
        day = (at if now >= at else at - timedelta(days=1)).date().isoformat()
        stored = read_json(self.paths.private / "schedule.json")
        if stored is None:  # a new installation waits for its first night
            write_atomic(self.paths.private / "schedule.json", {"done": day})
            return ""
        return day if stored.get("done", "") < day else ""

    def nightly(self):
        day = self.due_tonight()
        if not day:
            return
        write_atomic(self.paths.private / "schedule.json", {"done": day})  # one try a night
        try:
            name = self.make("night")
            made = self.made()
            made[name]["trial"] = "ok" if self.trial(name) else "failed"
            self.remember(made)
            if made[name]["trial"] == "failed":
                notice.send(self.paths, f"{self.site_name}: بکاپ شبانه ساخته شد ولی در آزمایشِ برگرداندن سالم نبود.")
        except Exception:
            log.exception("the nightly backup")
            write_atomic(self.paths.state / "night_failed", day.encode(), 0o644)
            notice.send(self.paths, f"{self.site_name}: بکاپ شبانه انجام نشد.")
        else:
            remove(self.paths.state / "night_failed")
        self.thin_out()

    def trial(self, name):
        """A backup that was never restored is only a hope."""
        check, work = f"{self.server.site}_check", self.work_folder("trial")
        try:
            self.server.create(check)
            self.child("load", {"file": str(self.backup_path(name)), "password": self.backup_key, "site": self.site_id,
                                "media": str(work / "media"), "receipts": str(work / "receipts"), "parked": str(work / "parked")},
                       database=check)
            return True
        except db.Failed as error:
            log.error("trial restore of %s: %s %s", name, error.code, error.detail)
            return False
        finally:
            self.server.drop(check)
            shutil.rmtree(work, True)

    def thin_out(self):
        made = self.made()
        nights = sorted((n for n, e in made.items() if e["kind"] == "night"), reverse=True)
        sundays = [n for n in nights if datetime.strptime(n[:8], "%Y%m%d").weekday() == 6]
        keep = set(nights[:KEEP_NIGHT]) | set(sundays[:KEEP_SUNDAYS]) \
            | set(sorted((n for n, e in made.items() if e["kind"] != "night"), reverse=True)[:KEEP_ASKED])
        for name in set(made) - keep:
            remove(self.backup_path(name))
            remove(self.backup_path(name + "-download"))
            del made[name]
        self.remember(made)

    # ---------- cleaning up

    def clean(self):
        now = self.now()

        def older(path, seconds):
            try:
                return path.lstat().st_mtime < now - seconds
            except OSError:
                return False

        for folder, pattern, age in ((self.paths.private / "seen", "*", DAY), (self.paths.state / "status", "*.json", KEEP_OLD),
                                     (self.paths.backups, "*-download.cmsbackup", DAY), (self.paths.requests / "incoming", "*.part", 2 * DAY)):
            for path in folder.glob(pattern):
                if older(path, age):
                    remove(path)
        history = self.history()
        gone = [entry for entry in history if entry["time"] < now - KEEP_OLD]
        failed = read_json(self.paths.private / "failed.json") or []
        old_failed = [entry for entry in failed if entry["time"] < now - KEEP_OLD]
        for entry in gone:
            self.server.drop(switch.old_name(self.server, entry["mark"]))
        for entry in old_failed:
            self.server.drop(f"{self.server.site}_failed_{entry['mark']}")
        for entry in [*gone, *old_failed]:
            for root in (self.paths.media, self.paths.receipts):
                for name in (f".old-{entry['mark']}", f".failed-{entry['mark']}"):
                    shutil.rmtree(root / name, True)
        if gone:
            write_atomic(self.paths.private / "history.json", [e for e in history if e not in gone])
            self.publish()
        if old_failed:
            write_atomic(self.paths.private / "failed.json", [e for e in failed if e not in old_failed])


def _open_plain(path):
    """Opens a normal file that web wrote. A link or a pipe, also one swapped in after it was looked at, neither opens nor blocks."""
    handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    if not stat.S_ISREG(os.fstat(handle).st_mode):
        os.close(handle)
        raise OSError("not a normal file")
    return os.fdopen(handle, "rb")


def _copy(source, target, most):
    """Copies and hashes what was copied: only the copy is used from here."""
    digest, size = hashlib.sha256(), 0
    with _open_plain(source) as file, open(target, "xb") as out:
        while piece := file.read(1 << 20):
            size += len(piece)
            if size > most:
                raise db.Failed("file", "too large")
            digest.update(piece)
            out.write(piece)
    return digest.hexdigest()


def _hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while piece := file.read(1 << 20):
            digest.update(piece)
    return digest.hexdigest()
