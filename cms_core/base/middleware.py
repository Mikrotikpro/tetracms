from django.conf import settings


def policy(style="'self'", image="'self' data:", media="'self'", more=None, frames="", ancestors="'none'"):
    """more: {"script": hosts, "image": hosts, "connect": hosts}, only for a page that carries tools for statistics (cms_core/reach.py).
    Such a page may stay open while the same person logs in elsewhere, so its scripts may not ask our own addresses: connect-src has no 'self'."""
    more = more or {}
    hosts = {kind: "".join(f" {host}" for host in more.get(kind, ())) for kind in ("script", "image", "connect")}
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self'{hosts['script']}",
        f"style-src {style}",
        f"img-src {image}{hosts['image']}",
        "font-src 'self' data:",
        f"media-src {media}",
        f"frame-src {frames} https://www.aparat.com".replace("  ", " "),
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        f"frame-ancestors {ancestors}",
        *([f"connect-src{hosts['connect']}"] if hosts["connect"] else []),
    ])


SITE = policy()
# The article editor writes inline styles while you type, and the upload box reads the length of a video before sending it.
# Scripts stay just as restricted.
PANEL = policy("'self' 'unsafe-inline'", "'self' data: blob:", "'self' blob:")


class SecurityHeaders:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        more = getattr(request, "outside_hosts", None)  # set while the page was written, see cms_core/reach.py
        panel = request.path.startswith(f"/{settings.ADMIN_PATH}/")
        response.headers.setdefault("Content-Security-Policy", PANEL if panel else policy(more=more) if more else SITE)
        if more:  # nor may they read a window that was opened from there, such as the panel
            response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response
