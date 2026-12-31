import re

from django import forms

from cms_core.api import to_ascii_digits, to_webp

from .models import Order


class CouponForm(forms.Form):
    code = forms.CharField(label="کد تخفیف", max_length=30, widget=forms.TextInput(attrs={"dir": "ltr"}))


class ReceiptForm(forms.Form):
    tracking = forms.CharField(label="کد پیگیری یا شمارهٔ ارجاع", max_length=40,
                               widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    payer_card = forms.CharField(label="۴ رقم آخر کارتی که با آن واریز کردی", max_length=4,
                                 widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    receipt = forms.FileField(label="عکس رسید", required=False, help_text="اختیاری، ولی تأیید را سریع‌تر می‌کند. تا ۵ مگابایت.",
                              widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))

    def clean_tracking(self):
        value = re.sub(r"\D", "", to_ascii_digits(self.cleaned_data["tracking"]))
        if len(value) < 4:
            raise forms.ValidationError("کد پیگیری روی رسید بانک است و فقط عدد دارد.")
        if Order.objects.filter(tracking=value, status__in=["review", "paid"]).exists():
            raise forms.ValidationError("این کد پیگیری قبلاً ثبت شده است.")
        return value

    def clean_payer_card(self):
        value = to_ascii_digits(self.cleaned_data["payer_card"])
        if not re.fullmatch(r"\d{4}", value):
            raise forms.ValidationError("فقط ۴ رقم آخر کارت را بنویس.")
        return value

    def clean_receipt(self):
        upload = self.cleaned_data["receipt"]
        if self._errors:  # the form comes back anyway, so do not spend memory on the picture
            return None
        return to_webp(upload, 1800) if upload else None
