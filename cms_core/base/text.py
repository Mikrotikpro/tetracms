import re

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def to_ascii_digits(value):
    return (value or "").translate(_DIGITS)


def clean_mobile(value):
    """Turn +98 912..., 0098912..., 912... and Persian digits into 0912..."""
    digits = re.sub(r"\D", "", to_ascii_digits(value))
    return re.sub(r"^(0098|98|0)?(?=9\d{9}$)", "0", digits)


def card_is_valid(digits):
    """Luhn check: catches a mistyped card number before a buyer sends money to a stranger."""
    if len(digits) != 16:
        return False
    total = 0
    for i, char in enumerate(digits):
        n = int(char) * (2 if i % 2 == 0 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0
