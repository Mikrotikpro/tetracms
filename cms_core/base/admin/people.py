from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.models import LogEntry
from django.contrib.auth import logout
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import AdminPasswordChangeForm, AdminUserCreationForm, UserChangeForm
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from cms_core import roles, security, two_step
from cms_core.exports import Exportable, moment
from cms_core.logbook import when

from ..forms import password_input
from ..models import User

admin.site.unregister(Group)


def others_in_charge(user):
    """Superusers who could still open the panel without this one. Locked, so that two of them cannot remove each other at once."""
    rows = User.objects.select_for_update().filter(is_superuser=True, is_staff=True, is_active=True)
    return [row for row in rows if row.pk != user.pk]


LENGTH = "دست‌کم ۱۰ کاراکتر، نه فقط عدد. اگر این شخص همکار شماست یا می‌شود، دست‌کم ۱۲ کاراکتر."


def own_password_field():
    return forms.CharField(label="رمز حساب خودتان", strip=False, required=False, widget=password_input("current-password"))


class NeedsOwnPassword:
    """"Type your password again" inside a form of the panel. UserAdmin.get_object leaves the request on the person that is changed."""

    def ask_own_password(self, person):
        typed = self.cleaned_data.get("my_password")
        if not typed:  # forgotten, not wrong: does not count
            self.add_error("my_password", "برای این تغییر، رمز حساب خودتان را هم بنویسید.")
        elif problem := security.password_problem(person.asked_by, typed):
            self.add_error("my_password", problem)
            person.asked_by.refused_with = problem.status


class PasswordForm(NeedsOwnPassword, AdminPasswordChangeForm):
    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.fields.pop("usable_password", None)  # there is no other way to log in here
        for name, label in (("password1", "رمز تازه"), ("password2", "تکرار رمز تازه")):
            self.fields[name].label, self.fields[name].required, self.fields[name].help_text = label, True, ""
        self.fields["password1"].help_text = LENGTH
        if user.is_staff or user.is_superuser:
            self.fields["my_password"] = own_password_field()
            self.fields["my_password"].help_text = "چون این حساب به پنل راه دارد."

    def clean(self):
        data = super().clean()
        if "my_password" in self.fields and not self.errors:
            self.ask_own_password(self.user)
        return data


class CreateForm(AdminUserCreationForm):
    usable_password = None

    class Meta:
        model = User
        fields = ("email", "full_name", "mobile")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("password1", "password2"):
            self.fields[name].required, self.fields[name].help_text = True, ""
        self.fields["password1"].help_text = LENGTH


class RoleField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def label_from_instance(self, group):
        what = roles.describe(group)
        return f"{group.name}: {what}" if what else group.name


class ChangeForm(NeedsOwnPassword, UserChangeForm):
    my_password = own_password_field()
    groups = RoleField(Group.objects.order_by("id"), required=False, label="نقش‌ها",
                       help_text="هیچ‌کدام یعنی این شخص دانشجوی عادی است و پنل را نمی‌بیند.")

    class Meta:
        model = User
        fields = "__all__"
        labels = {"is_superuser": "مدیر کل"}
        help_texts = {"is_superuser": "همهٔ کارها، از جمله همکارها، شمارهٔ کارت، کلیدها و بکاپ. فقط برای صاحب سایت.",
                      "is_active": "خاموش یعنی دیگر نمی‌تواند وارد شود. برای همکاری که رفته، به جای حذف همین را خاموش کنید."}

    def clean(self):
        data, user = super().clean(), self.instance
        stays = data.get("is_superuser", user.is_superuser) and data.get("is_active", user.is_active)
        if user.is_superuser and user.is_active and not stays and not others_in_charge(user):
            raise forms.ValidationError("این تنها مدیر کل سایت است. اول یک مدیر کل دیگر بسازید.")
        if "my_password" in self.fields and not self.errors and self.touches_the_panel(data):
            self.ask_own_password(user)
        self.changed_data = [name for name in self.changed_data if name != "my_password"]  # not a change, and not for the log
        return data

    def touches_the_panel(self, data):
        """Would this give or take a way into the panel? A session that somebody left open, or that was stolen, must not be enough:
        with a second superuser of their own, a thief would know the answer to every "type your password again"."""
        user, changed = self.instance, set(self.changed_data)
        if user.is_staff or user.is_superuser:
            # Also the name for the login, and switching a former colleague on again, whose password somebody may know.
            return bool(changed & {*ACCESS, "email", "mobile", "is_active"}) or self.staff_afterwards(data) != user.is_staff
        return self.staff_afterwards(data)

    @staticmethod
    def staff_afterwards(data):
        return bool(data.get("is_superuser") or data.get("groups"))


ACCESS = ("is_superuser", "groups")
CONFIRM = "فقط وقتی لازم است که نقش یا «مدیر کل» را عوض می‌کنید، یا ایمیل، موبایل یا «فعال» بودن کسی را که به پنل راه دارد."


def tell_owner(user):
    from cms_core.services import notify_owner

    notify_owner("یک حساب مدیر کل در پنل ساخته یا روشن شد. مدیر کل به همهٔ سایت دسترسی دارد.\n"
                 "اگر کار شما نبوده، همین الان آن حساب را غیرفعال کنید و رمز خودتان را عوض کنید.\n"
                 + settings.SITE_URL + reverse("admin:academy_user_change", args=[user.pk]))


@admin.register(User)
class UserAdmin(Exportable, BaseUserAdmin):
    form, add_form = ChangeForm, CreateForm
    change_form_template = "panel/security_user.html"
    change_password_form, change_user_password_template = PasswordForm, "panel/security_password.html"
    list_display = ("full_name", "email", "mobile", "is_staff", "is_active", "joined")
    search_fields = ("email", "full_name", "mobile")
    ordering = ("-date_joined",)
    filter_horizontal = ()
    readonly_fields = ("seen", "joined", "new_password", "single_rights")
    add_fieldsets = ((None, {"fields": ("email", "full_name", "mobile", "password1", "password2")}),)
    export_name, export_right = "users", "cms.export_users"
    export_titles = ("نام", "ایمیل", "موبایل", "عضویت", "فعال")

    # ---------- which rows

    @staticmethod
    def out_of_reach(request, obj):
        """Whoever could change a colleague's password or email could act as that colleague. Only superusers may."""
        return bool(obj) and (obj.is_staff or obj.is_superuser) and obj != request.user and not request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return not self.out_of_reach(request, obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        # With a person Django also deletes their rows in the log. Somebody who has done something here is switched off instead.
        if obj and (self.out_of_reach(request, obj) or LogEntry.objects.filter(user=obj).exists()):
            return False
        return super().has_delete_permission(request, obj)

    def get_deleted_objects(self, objs, request):
        shown, counts, missing, protected = super().get_deleted_objects(objs, request)
        gone = {user.pk for user in objs if user.is_superuser}
        if gone and not User.objects.filter(is_superuser=True, is_staff=True, is_active=True).exclude(pk__in=gone).exists():
            protected = [*protected, "سایت بدون مدیر کل می‌ماند."]
        return shown, counts, missing, protected

    # ---------- which columns and fields

    def get_list_display(self, request):
        return [name for name in self.list_display if name != "is_staff" or request.user.is_superuser]

    def get_list_filter(self, request):
        return (*(("is_staff", "groups") if request.user.is_superuser else ()), "is_active")

    def lookup_allowed(self, lookup, value, request=None):
        hidden = lookup.split("__")[0] in ("is_staff", *ACCESS, "user_permissions")
        return (not hidden or request.user.is_superuser) and super().lookup_allowed(lookup, value, request)

    def get_fieldsets(self, request, obj=None):
        if not obj:
            return self.add_fieldsets
        password = ("new_password",) if self.has_change_permission(request, obj) else ()
        rights = ("single_rights",) if obj.user_permissions.exists() else ()
        access = (("دسترسی به پنل", {"fields": (*ACCESS, *rights)}),) if request.user.is_superuser else ()
        return ((None, {"fields": ("full_name", "email", "mobile", *password, "is_active")}), *access,
                ("تاریخ‌ها", {"fields": ("seen", "joined")}),
                *((("تأیید", {"fields": ("my_password",), "description": CONFIRM}),) if self.asks_password(request, obj) else ()))

    @staticmethod
    def asks_password(request, obj):
        return bool(obj) and (request.user.is_superuser or obj.is_staff or obj.is_superuser)

    @admin.display(description="تاریخ عضویت", ordering="date_joined")
    def joined(self, obj):
        return when(obj.date_joined)

    @admin.display(description="آخرین ورود", ordering="last_login")
    def seen(self, obj):
        return when(obj.last_login)

    @admin.display(description="رمز")
    def new_password(self, obj):
        """In place of Django's field, which shows parts of the digest."""
        return format_html('<a class="ui-btn" href="{}">گذاشتن رمز تازه</a>', reverse("admin:auth_user_password_change", args=[obj.pk]))

    @admin.display(description="دسترسی‌های جداگانه")
    def single_rights(self, obj):
        return "این شخص از قبل این دسترسی‌ها را هم دارد: {}. با «ذخیره» برداشته می‌شوند و فقط نقش‌های بالا می‌مانند.".format(
            "، ".join(obj.user_permissions.values_list("codename", flat=True)))

    # ---------- saving

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if not request.user.is_superuser:  # a declared field stays in the form even when no fieldset shows it
            form.base_fields.pop("groups", None)
        if not self.asks_password(request, obj):
            form.base_fields.pop("my_password", None)
        return form

    def get_object(self, request, object_id, from_field=None):
        person = super().get_object(request, object_id, from_field)
        if person:
            person.asked_by = request  # for NeedsOwnPassword
        return person

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if change and request.user.is_superuser:
            # The roles decide alone: the staff flag follows them, and rights from before the roles do not linger.
            user = form.instance
            user.user_permissions.clear()
            before, user.is_staff = user.is_staff, user.is_superuser or user.groups.exists()
            user.save(update_fields=["is_staff"])
            if user.is_staff != before and user != request.user:
                security.close_sessions(user)  # an open session of a buyer must not turn into one of the panel, nor the other way
            was_in_charge = before and form.initial.get("is_superuser") and form.initial.get("is_active")
            if user.is_superuser and user.is_active and not was_in_charge:
                transaction.on_commit(lambda: tell_owner(user))

    def user_change_password(self, request, id, form_url=""):
        # Asked of the row, not of the text in the address: 7 can also be written 07 or ۷.
        if self.get_object(request, admin.utils.unquote(id)) == request.user:
            return HttpResponseRedirect(reverse("admin:password_change"))  # that page asks for the present password
        return self.with_status(request, super().user_change_password(request, id, form_url))

    @staticmethod
    def with_status(request, answer):
        if answer.status_code == 200:
            answer.status_code = getattr(request, "refused_with", 200)
        return answer

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and "is_active" in form.changed_data and not obj.is_active:
            security.close_sessions(obj)  # or an old session would come back to life with the account

    @staticmethod
    def keep_a_superuser(users):
        """Asked with the rows locked, so that two superusers who delete each other at once cannot both succeed."""
        gone = {user.pk for user in users if user.is_superuser}
        left = User.objects.select_for_update().filter(is_superuser=True, is_staff=True, is_active=True)
        if gone and not [row for row in left if row.pk not in gone]:
            raise PermissionDenied("the last superuser")

    @transaction.atomic
    def delete_model(self, request, obj):
        self.keep_a_superuser([obj])
        super().delete_model(request, obj)

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        self.keep_a_superuser(list(queryset))
        super().delete_queryset(request, queryset)

    # ---------- sessions and the second step of others

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<int:pk>/close-sessions/", wrap(require_POST(self.close_sessions)), name="security_close_sessions"),
            path("<int:pk>/reset-two-step/", wrap(self.reset_two_step), name="security_reset_two_step"),
            *super().get_urls(),
        ]

    def change_view(self, request, object_id, form_url="", extra_context=None):
        user = self.get_object(request, admin.utils.unquote(object_id))
        return self.with_status(request, super().change_view(request, object_id, form_url, {
            **(extra_context or {}), "may_history": not self.out_of_reach(request, user), "may_close": bool(user) and self.has_change_permission(request, user),
            "has_device": bool(user) and request.user.is_superuser and user != request.user and security.needs_code(user)}))

    def changelist_view(self, request, extra_context=None):
        hint = "همکار تازه: اول خودش در سایت حساب بسازد یا «افزودن کاربر» را بزنید، بعد در فرمش نقش بدهید."
        colleagues = request.GET.get("is_staff__exact") == "1"
        return super().changelist_view(request, {**(extra_context or {}), "hint": hint if colleagues else ""})

    def delete_view(self, request, object_id, extra_context=None):
        try:
            return super().delete_view(request, object_id, extra_context)
        except IntegrityError:  # two people at the same moment, for example two superusers who delete each other
            messages.error(request, "حذف نشد، چون همین الان چیزی دربارهٔ این شخص عوض شد. دوباره امتحان کنید.")
            return HttpResponseRedirect(reverse("admin:academy_user_changelist"))

    def history_view(self, request, object_id, extra_context=None):
        # The logins of a colleague, with their addresses, are listed under their account.
        if self.out_of_reach(request, self.get_object(request, admin.utils.unquote(object_id))):
            raise PermissionDenied
        return super().history_view(request, object_id, extra_context)

    def close_sessions(self, request, pk):
        user = get_object_or_404(User, pk=pk)
        if not self.has_change_permission(request, user):
            raise PermissionDenied
        security.record(request, user, "همهٔ نشست‌های این شخص بسته شد.")
        count = security.close_sessions(user)
        if user == request.user:
            logout(request)  # or the middleware would try to save the session that is gone
            return HttpResponseRedirect(reverse("admin:login"))
        messages.success(request, f"{user.full_name} از {count} دستگاه بیرون آمد.")
        return HttpResponseRedirect(reverse("admin:academy_user_change", args=[pk]))

    def reset_two_step(self, request, pk):
        return self._reset_two_step(request, pk)

    @staticmethod
    @never_cache
    @require_http_methods(["GET", "POST"])
    def _reset_two_step(request, pk):
        user, problem = get_object_or_404(User, pk=pk), ""
        if not request.user.is_superuser or user == request.user:  # one's own needs a code: two_step.page
            raise PermissionDenied
        if request.method == "POST":
            problem = security.password_problem(request, request.POST.get("password"))
            if not problem:
                two_step.reset(user)
                security.record(request, user, "ورود دومرحله‌ای این شخص خاموش و نشست‌هایش بسته شد.")
                messages.success(request, f"ورود دومرحله‌ای {user.full_name} خاموش شد. با رمز وارد می‌شود و می‌تواند دوباره روشنش کند.")
                return HttpResponseRedirect(reverse("admin:academy_user_change", args=[pk]))
        return render(request, "panel/security_reset.html", {
            **admin.site.each_context(request), "title": "خاموش کردن ورود دومرحله‌ای", "person": user, "problem": problem,
        }, status=getattr(problem, "status", 200))

    # ---------- export

    def export_row(self, user):
        return user.full_name, user.email, user.mobile, moment(user.date_joined), "بله" if user.is_active else "نه"
