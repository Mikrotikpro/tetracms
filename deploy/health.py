"""Exit code 0 when the site can answer a page that needs the database, or says itself that it is closed for maintenance."""
import os
import urllib.error
import urllib.request

host = os.environ["ALLOWED_HOSTS"].split(",")[0]
request = urllib.request.Request("http://127.0.0.1:8000/blog/", headers={"Host": host, "X-Forwarded-Proto": "https"})
try:
    urllib.request.urlopen(request, timeout=8).read()
except urllib.error.HTTPError as error:
    # Our own answer has the headers of our middleware; it has asked the database whether the site is closed.
    if not (error.code == 503 and error.headers["Retry-After"] and error.headers["Content-Security-Policy"]):
        raise
