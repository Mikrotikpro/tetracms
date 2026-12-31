"""Shared pieces for the admin classes of the areas."""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.urls import path, reverse

from . import rights


class SingletonAdmin(admin.ModelAdmin):
    """The list of a one-row table leads straight to its form."""

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        item = self.model.load()
        if not item.pk:
            item.save()
        return HttpResponseRedirect(reverse(f"admin:cms_{self.opts.model_name}_change", args=[item.pk]))


class SuperuserOnly:
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request, *args):
        return request.user.is_superuser and super().has_add_permission(request, *args)

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)


class ReadOnly:
    def has_add_permission(self, request, *args):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class OwnRows:
    """For a model with rows of one's own (rights.own_rows): whoever holds only the narrow right sees and changes those alone.

    The list, the search, the form, the history and every action start from get_queryset, so one filter closes them all.
    """

    owner_field = ""  # filled with the person who adds a row, when it is empty
    publish_fields = ()  # only for those who may decide whether the public sees the row
    owner_fields = ()  # only for those who may change every row

    def get_queryset(self, request):
        rows = super().get_queryset(request)
        # Without any right the permission checks refuse; narrowing to nothing would turn their "403" into "does not exist".
        if rights.full(request.user, "change", self.model) or not rights.narrow(request.user, self.model):
            return rows
        return rights.mine(request.user, rows)

    def get_object(self, request, object_id, from_field=None):
        found = super().get_object(request, object_id, from_field)
        # "Not yours" and not Django's "does not exist".
        if found is None and rights.narrow(request.user, self.model) and str(object_id).isascii() and str(object_id).isdigit() \
                and self.model._default_manager.filter(pk=object_id).exists():
            raise PermissionDenied
        return found

    def has_module_permission(self, request):
        return super().has_module_permission(request) or bool(rights.narrow(request.user, self.model))

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) or bool(rights.narrow(request.user, self.model)) \
            and rights.may(request.user, "view", obj or self.model)

    def has_add_permission(self, request):
        return super().has_add_permission(request) or rights.may_row(request.user, "add", self.model)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) or rights.may_row(request.user, "change", obj or self.model)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) or rights.may_row(request.user, "delete", obj or self.model)

    def get_changelist_instance(self, request):
        changelist = super().get_changelist_instance(request)
        if not rights.full(request.user, "change", self.model):
            changelist.list_editable = ()  # Django asks for the right there without looking at the row
        return changelist

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not rights.full(request.user, "delete", self.model):
            actions.pop("delete_selected", None)
        return actions

    def get_form(self, request, obj=None, change=False, **kwargs):
        # Who owns the row now stays among the choices, also after losing the role: saving must not erase it.
        request.owners_now = {name: getattr(obj, f"{name}_id") for name in self.owner_fields} if obj else {}
        return super().get_form(request, obj, change, **kwargs)

    def get_fieldsets(self, request, obj=None):
        sets = super().get_fieldsets(request, obj)
        if rights.full(request.user, "change", self.model) or not self.owner_fields:
            return sets
        return [(name, {**options, "fields": [field for field in options["fields"] if field not in self.owner_fields]}) for name, options in sets]

    def get_readonly_fields(self, request, obj=None):
        found = super().get_readonly_fields(request, obj)
        if self.publish_fields and not rights.may_publish(request.user, obj or self.model):
            return (*found, *self.publish_fields)
        return found

    def save_model(self, request, obj, form, change):
        if self.owner_field and not change and getattr(obj, f"{self.owner_field}_id") is None:
            setattr(obj, self.owner_field, request.user)
        super().save_model(request, obj, form, change)


class OwnInline:
    """For an inline whose parent has rows of one's own: the parent decides. obj is the parent."""

    def _on_parent(self, request, action, obj):
        rule = rights.narrow(request.user, self.parent_model)
        return bool(rule) and rights.may_row(request.user, action, obj or self.parent_model)

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) or self._on_parent(request, "view", obj)

    def has_add_permission(self, request, obj=None):
        return super().has_add_permission(request, obj) or self._on_parent(request, "change", obj)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) or self._on_parent(request, "change", obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) or self._on_parent(request, "change", obj)


def staff_who_may(*rights_wanted, keep=None):
    """Active colleagues who hold one of these rights, through a role or by themselves; superusers always. keep: one more person."""
    wanted = Q()
    for right in rights_wanted:
        app, codename = right.split(".")
        for start in ("groups__permissions", "user_permissions"):
            wanted |= Q(**{f"{start}__content_type__app_label": app, f"{start}__codename": codename})
    users = get_user_model()._default_manager
    found = users.filter(Q(is_superuser=True) | wanted, is_staff=True, is_active=True).values("pk")
    return users.filter(Q(pk__in=found) | Q(pk=keep)).order_by("full_name")


def shortcut(admin_site, address, name, model):
    """A named address that leads to the list of a model, until the area puts its own page there."""
    def view(request):
        return HttpResponseRedirect(reverse(f"admin:cms_{model}_changelist"))
    return path(address, admin_site.admin_view(view), name=name)
