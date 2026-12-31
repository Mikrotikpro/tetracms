"""The loop of the operator container: finish the journal, look for requests, the nightly backup, clean up."""
import logging
import os
import signal
import sys
import time

from . import db
from .jobs import Operator
from .state import Paths

ROUND = 5  # seconds


class Secrets(logging.Formatter):
    """No password or key of this installation in the log, also not inside the text of an error (OP-8)."""

    def __init__(self, environment):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.hidden = sorted((value for name, value in environment.items()
                              if len(value) >= 6 and any(word in name for word in ("PASSWORD", "SECRET", "KEY", "TOKEN"))), key=len, reverse=True)

    def format(self, record):
        text = super().format(record)
        for value in self.hidden:
            text = text.replace(value, "***")
        return text


def operator_from(environment=os.environ, **more):
    if not environment.get("DB_NAME"):
        sys.exit("The operator needs PostgreSQL: DB_NAME is empty.")
    server = db.Server(environment.get("DB_HOST", "127.0.0.1"), environment.get("PGPORT", ""), environment["DB_USER"],
                       environment.get("DB_PASSWORD", ""), environment["DB_NAME"], environment["SITE_DB_USER"])
    return Operator(server, Paths.from_environment(environment), site_url=environment.get("SITE_URL", ""),
                    confirm_all=environment.get("CMS_CONFIRM") == "all", **more)


def log_to_console():
    handler = logging.StreamHandler()
    handler.setFormatter(Secrets(os.environ))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def main():
    log_to_console()
    log = logging.getLogger("operator")
    operator = operator_from()
    for name in (signal.SIGTERM, signal.SIGINT):
        # The job that runs is finished first; compose waits for it (stop_grace_period).
        signal.signal(name, lambda *args: setattr(operator, "stopping", True))
    operator.paths.make()
    alone = None
    if os.name == "posix":
        import fcntl

        alone = open(operator.paths.private / "running", "wb")
        fcntl.flock(alone, fcntl.LOCK_EX | fcntl.LOCK_NB)  # two loops would run two jobs at once
    started = False
    while not operator.stopping:
        try:
            if not started:
                operator.start()
                started = True
            operator.tick()
        except Exception:
            log.exception("round failed")
            time.sleep(30)  # the database may not be up yet
        time.sleep(ROUND)


if __name__ == "__main__":
    main()
