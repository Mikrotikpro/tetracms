"""The warning on the owner's phone. Its token is in private/, set on the server with `cms notice`; nothing of it comes from web."""
import json
import logging
import re
import urllib.error
import urllib.request

from .state import read_json

log = logging.getLogger("operator")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def configured(paths):
    data = read_json(paths.private / "notice.json") or {}
    token, chat = str(data.get("token", "")), str(data.get("chat", ""))
    good = re.fullmatch(r"\d{3,20}:[A-Za-z0-9_-]{20,100}", token) and re.fullmatch(r"-?\d{1,20}|@\w{4,64}", chat)
    return (token, chat) if good else None


def send(paths, text):
    """True when Telegram took it. A job never fails because of this."""
    found = configured(paths)
    if not found:
        return False
    token, chat = found
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", json.dumps({"chat_id": chat, "text": text}).encode(),
                                     {"Content-Type": "application/json"})
    try:
        urllib.request.build_opener(_NoRedirect).open(request, timeout=10).read(10_000)
    except (urllib.error.URLError, OSError, ValueError) as error:
        log.warning("the notice was not sent: %s", type(error).__name__)  # the message of the error would hold the token
        return False
    return True
