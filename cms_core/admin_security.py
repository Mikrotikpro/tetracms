"""Colleagues: their roles, their two-step login and the log. For superusers only."""
import cms_core.base.admin.people  # noqa: F401  it takes Django's own page for groups away first
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.views.decorators.http import require_http_methods

from cms_core.base.forms import password_input
from cms_core.base.models import User
from cms_core.base.templatetags.fa import fa

from . import invitations, logbook, roles, security
from .admin_base import ReadOnly, SuperuserOnly
from .models import Invitation, StaffDevice, TwoStepRule


class Untouchable(SuperuserOnly, ReadOnly):
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StaffDevice)
class StaffDeviceAdmin(Untouchable, admin.ModelAdmin):
    """Only to see. Switching it off here would skip the password and the code."""

    list_display = fields = ("user", "confirmed")
    list_select_related = ("user",)


class OwnPasswordForm(forms.ModelForm):
    """"Type your password again" for a form of the panel. The admin class hands the request to the form."""

    request = None
    my_password = forms.CharField(label="رمز حساب خودتان", strip=False, required=False, widget=password_input("current-password"),
                                  help_text="چون این تغییر راهی به پنل باز می‌کند یا می‌بندد.")

    def clean(self):
        data = super().clean()
        if not self.errors:  # a try is only counted when everything else is right
            typed = data.get("my_password")
            if not typed:
                self.add_error("my_password", "رمز حساب خودتان را هم بنویسید.")
            elif problem := security.password_problem(self.request, typed):
                self.add_error("my_password", problem)
                self.request.refused_with = problem.status
        return data


class AsksPassword:
    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        return type(form.__name__, (form,), {"__module__": form.__module__, "request": request})

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        response = super().changeform_view(request, object_id, form_url, extra_context)
        if response.status_code == 200:
            response.status_code = getattr(request, "refused_with", 200)
        return response


class RoleForm(OwnPasswordForm):
    rights = forms.MultipleChoiceField(label="دسترسی‌ها", required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Group
        fields = ("name",)
        labels = {"name": "نام نقش"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].help_text = ""
        present = {f"{row.content_type.app_label}.{row.codename}" for row in roles.permissions(roles.CATALOGUE)}
        sections = {}
        for right, (section, words) in roles.CATALOGUE.items():
            if right in present:
                sections.setdefault(section, []).append((right, words))
        self.fields["rights"].choices = list(sections.items())
        if self.instance.pk:
            self.fields["rights"].initial = [right for right in roles.names_of(self.instance) if right in present]
        if self.instance.pk and self.instance.name in roles.ROLES:
            self.fields["name"].disabled = True

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not self.instance.pk and name in (*roles.ROLES, "مدیر کل", "دانشجو"):
            raise forms.ValidationError("این نام برای نقش‌های آماده است.")
        return name


# Django calls them groups. Only for what is shown: its migrations read the options as they were declared.
Group._meta.verbose_name, Group._meta.verbose_name_plural = "نقش", "نقش‌ها"


@admin.register(Group)
class RoleAdmin(SuperuserOnly, AsksPassword, admin.ModelAdmin):
    """Ready-made roles and the owner's own. For superusers only: a role is a set of rights."""

    form = RoleForm
    list_display = ("name", "what", "people")
    fields = ("name", "what", "rights", "my_password")
    readonly_fields = ("what",)
    actions = None

    def get_fields(self, request, obj=None):
        return ("name", "what", "rights", "my_password") if obj else ("name", "rights", "my_password")

    @admin.display(description="چه کارهایی می‌کند")
    def what(self, group):
        return roles.describe(group) or "نقش ساخت خودتان"

    @admin.display(description="چه کسانی")
    def people(self, group):
        return "، ".join(group.user_set.values_list("full_name", flat=True)) or "هنوز کسی"

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and not (obj and (obj.name in roles.ROLES or obj.user_set.exists()))

    def delete_model(self, request, obj):
        TwoStepRule.objects.filter(role=obj.pk).delete()
        super().delete_model(request, obj)

    def save_model(self, request, obj, form, change):
        form.had = roles.names_of(obj) if change else set()
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        group, wanted = form.instance, set(form.cleaned_data["rights"])
        # Rights that no form offers stay as they are.
        wanted |= form.had - set(roles.CATALOGUE)
        group.permissions.set(roles.permissions(wanted))
        words = lambda found: "، ".join(sorted(roles.CATALOGUE.get(right, ("", right))[1] for right in found))
        changes = [f"{title}: {words(found)}" for title, found in (("اضافه شد", wanted - form.had), ("برداشته شد", form.had - wanted)) if found]
        if changes:
            security.record(request, group, f"دسترسی‌های نقش «{group.name}» عوض شد. " + "؛ ".join(changes))


class InvitationForm(OwnPasswordForm):
    roles = forms.ModelMultipleChoiceField(Group.objects.order_by("id"), label="نقش‌ها", widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Invitation
        fields = ("email", "full_name")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("با این ایمیل حساب هست. نقش را در صفحهٔ همان کاربر بدهید.")
        return email

    def clean_roles(self):
        return [group.pk for group in self.cleaned_data["roles"]]


@admin.register(Invitation)
class InvitationAdmin(SuperuserOnly, AsksPassword, admin.ModelAdmin):
    """A link that makes the account of a new colleague. Deleting the row takes the link back."""

    form = InvitationForm
    list_display = ("email", "full_name", "given", "state")
    actions = None

    def get_fields(self, request, obj=None):
        return ("email", "full_name", "given", "state") if obj else ("email", "full_name", "roles", "my_password")

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj) if obj else ()

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="نقش‌ها")
    def given(self, obj):
        return "، ".join(Group.objects.filter(pk__in=obj.roles).values_list("name", flat=True)) or "-"

    @admin.display(description="وضعیت")
    def state(self, obj):
        if obj.used_at:
            return "پذیرفته شد"
        if invitations.problem_of(obj):
            return "دیگر کار نمی‌کند"
        return format_html("باز تا {}", logbook.when(obj.expires_at))

    def save_model(self, request, obj, form, change):
        obj.invited_by, obj.roles = request.user, form.cleaned_data["roles"]
        obj.link = invitations.prepare(obj)
        Invitation.objects.filter(email=obj.email, used_at=None).delete()  # one open link for a person
        super().save_model(request, obj, form, change)
        security.record(request, obj, f"دعوت‌نامه ساخته شد. نقش‌ها: {self.given(obj)}")

    def response_add(self, request, obj, post_url_continue=None):
        """The link is shown here once, and kept nowhere."""
        response = TemplateResponse(request, "panel/security_invitation.html", {
            **self.admin_site.each_context(request), "title": "لینک دعوت", "invitation": obj, "link": obj.link, "hours": fa(invitations.HOURS)})
        response.headers["Cache-Control"] = "private, no-store"
        return response


@require_http_methods(["GET", "POST"])
def two_step_rules(request):
    """For which roles the second step of the login is not a choice."""
    if not request.user.is_superuser:
        raise PermissionDenied
    every = [(TwoStepRule.SUPERUSERS, "مدیر کل"), *Group.objects.order_by("id").values_list("pk", "name")]
    on, problem = set(TwoStepRule.objects.values_list("role", flat=True)), ""
    if request.method == "POST":
        problem = security.password_problem(request, request.POST.get("password"))
        if not problem:
            chosen = {key for key, _ in every if str(key) in request.POST.getlist("roles")}
            names = dict(every)
            for key in chosen - on:
                TwoStepRule.objects.get_or_create(role=key)
                security.record(request, TwoStepRule, f"ورود دومرحله‌ای برای «{names[key]}» اجباری شد.")
            for key in (on & set(names)) - chosen:
                TwoStepRule.objects.filter(role=key).delete()
                security.record(request, TwoStepRule, f"اجبار ورود دومرحله‌ای برای «{names[key]}» برداشته شد.")
            messages.success(request, "ذخیره شد.")
            return HttpResponseRedirect(reverse("admin:security_two_step_rules"))
    return render(request, "panel/security_two_step_rules.html", {
        **admin.site.each_context(request), "title": "اجباری کردن ورود دومرحله‌ای", "problem": problem,
        "roles": [(key, name, key in on) for key, name in every]}, status=getattr(problem, "status", 200))


@admin.register(LogEntry)
class LogAdmin(Untouchable, admin.ModelAdmin):
    list_display = ("when", "who", "about", "what", "address")
    list_display_links = None
    list_filter = ("action_time", ("user", admin.RelatedOnlyFieldListFilter))
    list_select_related = ("user", "content_type")
    search_fields = ("object_repr", "change_message", "user__full_name", "user__email")
    ordering = ("-action_time", "-id")
    list_per_page = 50
    fields = ("when", "who", "about", "what", "address")

    @admin.display(description="زمان", ordering="action_time")
    def when(self, row):
        return logbook.when(row.action_time)

    @admin.display(description="همکار", ordering="user__full_name")
    def who(self, row):
        return row.user.full_name or row.user.email

    @admin.display(description="دربارهٔ")
    def about(self, row):
        kind = row.content_type and row.content_type.model_class()
        return format_html("{}<br><bdi>{}</bdi>", kind._meta.verbose_name if kind else "", row.object_repr) \
            if row.object_id else row.object_repr

    @admin.display(description="چه شد")
    def what(self, row):
        return format_html_join("\n", "<div>{}</div>", ((line,) for line in logbook.read(row)[0]))

    @admin.display(description="نشانی اینترنتی")
    def address(self, row):
        return format_html('<span class="ui-ltr ui-num">{}</span>', logbook.read(row)[1] or "-")
