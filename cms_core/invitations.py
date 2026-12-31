"""A colleague is invited with a link that works once, for two days.

The link holds 256 random bits and the database only their digest. It is shown once, to the superuser who made it, who sends it by any
way they like. It makes a new account with the chosen roles; it never touches an account that exists, so a link that leaked cannot take
one over, and it never makes a superuser. What it may give is asked again when it is used.
"""
import hashlib
import secrets
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.db import IntegrityError, transaction
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from cms_core.base import throttle
from cms_core.base.forms import MobileField, password_input
from cms_core.base.models import User

from . import roles
from .models import Invitation
from .security import record

HOURS = 48
GONE = "این دعوت‌نامه دیگر کار نمی‌کند. از کسی که آن را فرستاده، لینک تازه بخواهید."


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def prepare(invitation):
    """Gives a new invitation its secret and its end. Returns the link; it cannot be made again."""
    token = secrets.token_urlsafe(32)
    invitation.digest, invitation.expires_at = digest(token), timezone.now() + timedelta(hours=HOURS)
    return settings.SITE_URL + reverse("invite", args=[token])


def role_groups(invitation):
    """The groups of the invitation, or None when one of them is gone."""
    found = list(Group.objects.filter(pk__in=invitation.roles))
    return found if found and len(found) == len(set(invitation.roles)) else None


def problem_of(invitation):
    if not invitation or invitation.used_at:
        return "used"
    if invitation.expires_at <= timezone.now():
        return "expired"
    if not roles.may_give(invitation.invited_by):
        return "inviter"
    if role_groups(invitation) is None:
        return "roles"
    if User.objects.filter(email=invitation.email).exists():
        return "account"
    return ""


class AcceptForm(forms.Form):
    mobile = MobileField(label="موبایل", help_text="برای بازیابی رمز، اگر فراموشش کنید.")
    password = forms.CharField(label="رمز تازه", strip=False, widget=password_input(), help_text="دست‌کم ۱۲ کاراکتر، نه فقط عدد.")
    again = forms.CharField(label="تکرار رمز", strip=False, widget=password_input())

    def __init__(self, invitation, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.invitation = invitation

    def clean_mobile(self):
        mobile = self.cleaned_data["mobile"]
        if User.objects.filter(mobile=mobile).exists():
            raise forms.ValidationError("با این شماره قبلاً حساب ساخته شده است.")
        return mobile

    def clean(self):
        data = super().clean()
        password = data.get("password")
        if password and data.get("again") != password:
            self.add_error("again", "دو رمز یکسان نیستند.")
        elif password:
            person = User(email=self.invitation.email, full_name=self.invitation.full_name, mobile=data.get("mobile"), is_staff=True)
            try:
                validate_password(password, person)
            except forms.ValidationError as error:
                self.add_error("password", error)
        return data


@transaction.atomic
def accept(request, pk, mobile, password):
    """Makes the account, or returns None when the link stopped working a moment ago."""
    invitation = Invitation.objects.select_for_update().filter(pk=pk).first()
    if problem_of(invitation):
        return None
    groups = role_groups(invitation)
    person = User.objects.create_user(invitation.email, password, full_name=invitation.full_name, mobile=mobile, is_staff=True)
    person.groups.set(groups)
    invitation.used_at = timezone.now()
    invitation.save(update_fields=["used_at"])
    record(request, person, "با دعوت‌نامه ساخته شد. نقش‌ها: " + "، ".join(group.name for group in groups), invitation.invited_by)
    return person


@never_cache
@sensitive_post_parameters("password", "again")
@require_http_methods(["GET", "POST"])
def page(request, token):
    invitation = Invitation.objects.filter(digest=digest(token)).select_related("invited_by").first()
    form, person, status = None, None, 200
    if problem_of(invitation):
        status = 410  # not 404: the link must not land in the list of addresses that were not found
    elif request.method == "POST":
        if not throttle.take(20, "invite", throttle.client_ip(request)):
            form, status = AcceptForm(invitation), 429
        else:
            form = AcceptForm(invitation, request.POST)
            if form.is_valid():
                try:
                    person = accept(request, invitation.pk, form.cleaned_data["mobile"], form.cleaned_data["password"])
                except IntegrityError:  # the same email or number, a moment earlier
                    person = None
                if not person:
                    form, status = None, 410
    else:
        form = AcceptForm(invitation)
    response = render(request, "panel/invite.html", {
        "form": form, "invitation": invitation if form or person else None, "done": bool(person), "gone": GONE, "busy": status == 429,
        "login": reverse("admin:login")}, status=status)
    # Not "no-referrer": with it a browser posts the form with "Origin: null" and Django refuses it.
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Robots-Tag"] = "noindex"
    return response
