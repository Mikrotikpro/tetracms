from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm, AdminPasswordChangeForm
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password

from cms_core.security import password_problem

from .captcha import CaptchaField
from .models import User, mobile_validator
from .text import clean_mobile, to_ascii_digits


def password_input(autocomplete="new-password"):
    return forms.PasswordInput(attrs={"autocomplete": autocomplete, "dir": "ltr"})


class StaffPasswordLength:
    """One of AUTH_PASSWORD_VALIDATORS."""

    least = 12

    def validate(self, password, user=None):
        if user and (user.is_staff or user.is_superuser) and len(password) < self.least:
            raise forms.ValidationError("رمز همکارها باید دست‌کم ۱۲ کاراکتر باشد.")

    def get_help_text(self):
        return "رمز همکارها باید دست‌کم ۱۲ کاراکتر باشد."


class MobileField(forms.CharField):
    widget = forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel", "dir": "ltr", "placeholder": "09121234567"})

    def clean(self, value):
        value = clean_mobile(super().clean(value))
        mobile_validator(value)
        return value


class RegisterForm(forms.ModelForm):
    mobile = MobileField(label="موبایل", help_text="اگر رمزت را فراموش کنی، کد بازیابی به همین شماره می‌آید.")
    password = forms.CharField(label="رمز عبور", strip=False, help_text="دست‌کم ۱۰ کاراکتر، نه فقط عدد.", widget=password_input())
    captcha = CaptchaField()

    class Meta:
        model = User
        fields = ["full_name", "email"]
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email", "dir": "ltr"}),
        }

    field_order = ["full_name", "email", "mobile", "password", "captcha"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("با این ایمیل قبلاً حساب ساخته‌ای. از صفحهٔ ورود وارد شو.")
        return email

    def clean_mobile(self):
        mobile = self.cleaned_data["mobile"]
        if User.objects.filter(mobile=mobile).exists():
            raise forms.ValidationError("با این شماره قبلاً حساب ساخته شده است.")
        return mobile

    def _post_clean(self):
        super()._post_clean()
        password = self.cleaned_data.get("password")
        if password:
            try:
                validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error("password", error)
        # Without a solved captcha, do not say which emails and numbers are already registered.
        # Last on purpose: model validation above adds its own error for a refused email.
        if "captcha" in self._errors:
            for name in ("email", "mobile"):
                self._errors.pop(name, None)

    def save(self, commit=True):
        user = super().save(commit=False)
        user.mobile = self.cleaned_data["mobile"]
        user.set_password(self.cleaned_data["password"])
        user.save()
        return user


class CaptchaLogin:
    """The password is only looked at after the captcha is right, so a bot learns nothing without it."""

    may_try = None  # set by the view: uses up one try, or says that none is left

    def clean(self):
        if "captcha" in self.errors:
            return self.cleaned_data
        if self.may_try and not self.may_try():
            raise forms.ValidationError("", code="throttled")
        return super().clean()


class LoginForm(CaptchaLogin, AuthenticationForm):
    captcha = CaptchaField()


class PanelLoginForm(CaptchaLogin, AdminAuthenticationForm):
    captcha = CaptchaField()


class PanelPasswordForm(AdminPasswordChangeForm):
    """The present password is checked with the shared limit, or a borrowed session could guess it here for ever."""

    request, status = None, 200

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].help_text = "دست‌کم ۱۲ کاراکتر، نه فقط عدد."

    def clean_old_password(self):
        problem = password_problem(self.request, self.cleaned_data["old_password"])
        if problem:
            self.status = problem.status
            raise forms.ValidationError(problem)
        return self.cleaned_data["old_password"]


class RecoverForm(forms.Form):
    mobile = MobileField(label="موبایل")
    captcha = CaptchaField()


class CodeForm(forms.Form):
    code = forms.CharField(label="کد پیامک‌شده", widget=forms.TextInput(
        attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "dir": "ltr", "maxlength": 6}))
    password = forms.CharField(label="رمز تازه", strip=False, help_text="دست‌کم ۱۰ کاراکتر، نه فقط عدد.", widget=password_input())

    def clean_code(self):
        return to_ascii_digits(self.cleaned_data["code"]).strip()

    def clean_password(self):
        validate_password(self.cleaned_data["password"])
        return self.cleaned_data["password"]


class MobileForm(forms.Form):
    mobile = MobileField(label="موبایل تازه")
    password = forms.CharField(label="رمز فعلی", strip=False, widget=password_input("current-password"))
