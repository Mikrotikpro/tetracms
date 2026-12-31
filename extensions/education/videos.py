import re
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse

_signer = signing.TimestampSigner(salt="lesson-video")
CHUNK = 256 * 1024
# The type is never guessed: a page or a script in the video folder must not be shown as one.
TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}


def make_token(user, lesson):
    return _signer.sign(f"{user.pk or 0}:{lesson.pk}")


def token_ok(token, user, lesson):
    try:
        return _signer.unsign(token, max_age=settings.VIDEO_LINK_SECONDS) == f"{user.pk or 0}:{lesson.pk}"
    except signing.BadSignature:
        return False


def _read(path, start, length):
    with open(path, "rb") as f:
        f.seek(start)
        while length > 0 and (data := f.read(min(CHUNK, length))):
            length -= len(data)
            yield data


def is_hidden(path):
    """Unfinished uploads lie in a folder that begins with a dot."""
    return any(part.startswith(".") for part in path.relative_to(settings.PRIVATE_MEDIA_ROOT.resolve()).parts)


def serve(request, path):
    if is_hidden(path):
        raise Http404
    content_type = TYPES.get(path.suffix.lower(), "application/octet-stream")
    if settings.USE_X_ACCEL:
        # Nginx sends the file; Django only decides who may have it.
        relative = path.relative_to(settings.PRIVATE_MEDIA_ROOT.resolve()).as_posix()
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = "/protected-video/" + quote(relative)
    else:
        response = _serve_range(request, path, content_type)
    response["Cache-Control"] = "private, no-store"
    response["Content-Disposition"] = "inline"
    return response


def _serve_range(request, path, content_type):
    size = path.stat().st_size
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("Range", ""))
    if not match or match.groups() == ("", ""):
        response = FileResponse(open(path, "rb"), content_type=content_type)
        response["Accept-Ranges"] = "bytes"
        return response
    first, last = match.groups()
    if first:
        start, end = int(first), min(int(last or size - 1), size - 1)
    else:
        start, end = max(size - int(last), 0), size - 1
    if start > end:
        return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
    response = StreamingHttpResponse(_read(path, start, end - start + 1), status=206, content_type=content_type)
    response["Content-Length"] = end - start + 1
    response["Content-Range"] = f"bytes {start}-{end}/{size}"
    response["Accept-Ranges"] = "bytes"
    return response
