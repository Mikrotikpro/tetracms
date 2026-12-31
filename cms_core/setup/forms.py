import re
import zoneinfo

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

DOMAIN = re.compile(r"[a-z0-9]([a-z0-9.-]{0,250}[a-z0-9])?")


class DomainForm(forms.Form):
    domain = forms.CharField(label="دامنهٔ سایت", max_length=253, help_text="مثل example.com. رکورد DNS آن باید به همین سرور اشاره کند. "
                                                                           "برای آزمایش روی خود سرور: localhost")

    def clean_domain(self):
        value = self.cleaned_data["domain"].strip().lower()
        if not DOMAIN.fullmatch(value) or ".." in value or (value != "localhost" and "." not in value):
            raise forms.ValidationError("فقط نام دامنه، با حروف کوچک انگلیسی، عدد، نقطه و خط تیره (بدون https://).")
        return value


class SiteForm(forms.Form):
    name = forms.CharField(label="نام سایت", max_length=40)
    courses = forms.BooleanField(label="بخش فروش دوره هم نصب شود", required=False)


class AdminForm(forms.Form):
    email = forms.EmailField(label="ایمیل مدیر کل", widget=forms.EmailInput(attrs={"dir": "ltr", "autocomplete": "username"}))
    full_name = forms.CharField(label="نام و نام خانوادگی", max_length=100)
    password = forms.CharField(label="رمز (دست‌کم ۱۲ کاراکتر)", max_length=200, strip=False,
                               widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "dir": "ltr"}))
    again = forms.CharField(label="تکرار رمز", max_length=200, strip=False,
                            widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "dir": "ltr"}))

    def clean(self):
        data = super().clean()
        password = data.get("password")
        if password and data.get("again") != password:
            self.add_error("again", "دو رمز یکی نیستند.")
        elif password:
            user = get_user_model()(email=data.get("email", ""), full_name=data.get("full_name", ""), is_staff=True, is_superuser=True)
            try:
                validate_password(password, user)
            except forms.ValidationError as error:
                self.add_error("password", error)
        return data


class MessagesForm(forms.Form):
    kavenegar_key = forms.CharField(label="کلید کاوه‌نگار", max_length=200, required=False, widget=forms.PasswordInput(attrs={"dir": "ltr"}))
    kavenegar_template = forms.CharField(label="نام الگوی تأیید در کاوه‌نگار", max_length=60, required=False)
    telegram_token = forms.CharField(label="توکن ربات تلگرام", max_length=200, required=False, widget=forms.PasswordInput(attrs={"dir": "ltr"}))
    telegram_chat = forms.CharField(label="شناسهٔ گفتگوی تلگرام", max_length=64, required=False)

    def clean(self):
        data = super().clean()
        for one, other in (("kavenegar_key", "kavenegar_template"), ("telegram_token", "telegram_chat")):
            if bool(data.get(one)) != bool(data.get(other)):
                self.add_error(other if data.get(one) else one, "این دو را با هم پر کنید، یا هر دو را خالی بگذارید.")
        return data


class BackupForm(forms.Form):
    timezone = forms.CharField(label="منطقهٔ زمانی سرور", initial="Asia/Tehran", max_length=60,
                               help_text="بکاپ هر شب ساعت ۰۳:۳۰ به این وقت گرفته می‌شود.", widget=forms.TextInput(attrs={"dir": "ltr"}))

    def clean_timezone(self):
        value = self.cleaned_data["timezone"].strip()
        if not re.fullmatch(r"[A-Za-z0-9_+/-]+", value) or value not in zoneinfo.available_timezones():
            raise forms.ValidationError("چنین منطقه‌ای نیست. مثل Asia/Tehran یا UTC.")
        return value
