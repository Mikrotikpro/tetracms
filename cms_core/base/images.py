"""Every uploaded picture is decoded and saved again, so nothing but pixels survives."""
import secrets
import threading
from io import BytesIO

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
# A small file can hold a huge picture, and each decoded pixel takes several bytes of the 1 GB that the site has.
MAX_PIXELS = 25_000_000
_one_at_a_time = threading.Semaphore(1)


def to_webp(upload, max_side):
    if upload.size > MAX_BYTES:
        raise ValidationError("حجم عکس باید کمتر از ۵ مگابایت باشد.")
    with _one_at_a_time:
        return _to_webp(upload, max_side)


def _to_webp(upload, max_side):
    try:
        picture = Image.open(upload, formats=["JPEG", "PNG", "WEBP"])
        if picture.width * picture.height > MAX_PIXELS:
            raise ValidationError("ابعاد عکس خیلی بزرگ است.")
        picture = ImageOps.exif_transpose(picture)
        picture.thumbnail((max_side, max_side))
        out = BytesIO()
        picture.convert("RGBA" if "A" in picture.getbands() else "RGB").save(out, "WEBP", quality=82)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("این فایل عکس سالمی نیست. JPG، PNG یا WebP بفرست.")
    return secrets.token_hex(16) + ".webp", out.getvalue(), picture.size
