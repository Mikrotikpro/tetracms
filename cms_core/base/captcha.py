"""A picture captcha made on our own server, because Google's is unreliable in Iran.

The answer is derived from a random signed key, so nothing is stored until someone answers.
It stops simple bots. Together with the attempt limits in throttle.py it makes guessing pointless.
"""
import hmac
import random
import secrets
from io import BytesIO

from django import forms
from django.core import signing
from django.core.cache import cache
from django.urls import reverse
from django.utils.crypto import salted_hmac
from PIL import Image, ImageDraw, ImageFont

from .text import to_ascii_digits

TTL = 600
_signer = signing.TimestampSigner(salt="captcha")


def new_key():
    return _signer.sign(secrets.token_urlsafe(9))


def answer_for(key):
    """The five digits behind a key, or None when the key is forged or too old."""
    try:
        nonce = _signer.unsign(key, max_age=TTL)
    except signing.BadSignature:
        return None
    return f"{int(salted_hmac('captcha-answer', nonce, algorithm='sha256').hexdigest(), 16) % 100000:05}"


def check(key, answer):
    expected = answer_for(key)
    # add() is atomic: each key can be tried once, right or wrong.
    if expected is None or not cache.add("captcha:" + key, 1, TTL):
        return False
    return hmac.compare_digest(expected, to_ascii_digits(answer).strip())


def draw(text, key):
    # One picture for each key. Many different pictures of the same digits could be laid over each other until the noise is gone.
    rnd = random.Random(salted_hmac("captcha-picture", key, algorithm="sha256").hexdigest())
    picture = Image.new("RGB", (190, 64), "#f7f3ea")
    font = ImageFont.load_default(size=40)
    for i, char in enumerate(text):
        tile = Image.new("RGBA", (52, 60), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((13, 6), char, font=font, fill=rnd.choice(["#0a101c", "#8a4b00", "#1d4e89"]))
        tile = tile.rotate(rnd.uniform(-28, 28), resample=Image.Resampling.BICUBIC)
        picture.paste(tile, (2 + i * 34 + rnd.randint(-3, 3), rnd.randint(-4, 6)), tile)
    pen = ImageDraw.Draw(picture)
    for _ in range(5):
        pen.line([(rnd.randint(0, 60), rnd.randint(0, 64)), (rnd.randint(60, 130), rnd.randint(0, 64)),
                  (rnd.randint(130, 190), rnd.randint(0, 64))], fill=rnd.choice(["#0a101c", "#8a4b00", "#7c8796"]), width=2)
    for _ in range(260):
        pen.point((rnd.randint(0, 189), rnd.randint(0, 63)), fill="#0a101c")
    out = BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


class CaptchaWidget(forms.Widget):
    template_name = "academy/_captcha.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        # A used or wrong key is never shown again: every render gets a new picture.
        context["key"] = new_key()
        context["image"] = reverse("captcha", args=[context["key"]])
        return context

    def value_from_datadict(self, data, files, name):
        return data.get(f"{name}_key", ""), data.get(name, "")


class CaptchaField(forms.Field):
    widget = CaptchaWidget

    def __init__(self, **kwargs):
        super().__init__(label="عددهای داخل تصویر", **kwargs)

    def clean(self, value):
        if not check(*value):
            raise forms.ValidationError("عددها درست نبود. عکس تازه را بنویس.")
        return True
