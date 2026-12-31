from functools import wraps
from urllib.parse import quote

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import URLPattern, re_path, reverse
from django.views.decorators.http import require_safe

from cms_core import registry


@require_safe
def moved(request, model, rest):
    """Only for looking: a form that was open while the site was changed is not sent anywhere."""
    address = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist") + quote(rest)
    query = request.META.get("QUERY_STRING", "")
    return HttpResponseRedirect(f"{address}?{query}" if query else address)


# Pages for somebody whose role requires the second step and who has not set it up yet.
OPEN_BEFORE_SETUP = {"security_two_step", "password_change", "password_change_done", "logout", "jsi18n", "login"}


class PanelSite(admin.AdminSite):
    """The menu, the shortcuts and the boxes come from the parts of the site, the core included: cms_core/own.py and registry.py."""

    index_title = "امروز چه کار داریم؟"
    password_change_done_template = "admin/password_change_done.html"

    def register(self, model_or_iterable, admin_class=None, **options):
        """Every admin class of the panel writes its log rows with the address of the visitor, and old and new prices."""
        from cms_core.logbook import Logged

        base = admin_class or admin.ModelAdmin
        if not issubclass(base, Logged):
            base = type(base.__name__, (Logged, base), {"__module__": base.__module__})
        super().register(model_or_iterable, base, **options)

    def admin_view(self, view, cacheable=False):
        """A refusal inside the panel is a page in Persian with the menu, not the bare "403 Forbidden"."""
        @wraps(view)
        def inner(request, *args, **kwargs):
            from cms_core import security

            match = request.resolver_match
            if match and match.url_name not in OPEN_BEFORE_SETUP and security.must_set_up(request.user):
                return redirect("admin:security_two_step")  # nothing else until the second step is set up
            try:
                return view(request, *args, **kwargs)
            except PermissionDenied:
                return render(request, "panel/security_forbidden.html",
                              {**self.each_context(request), "title": "اجازهٔ این کار را ندارید"}, status=403)
        return super().admin_view(inner, cacheable)

    def has_permission(self, request):
        from cms_core import security

        return super().has_permission(request) and security.may_enter(request)

    def get_urls(self):
        # First, because the admin ends with an address that takes everything.
        return self.closed(registry.panel_urls(self)) + self.moved_urls() + super().get_urls()

    def closed(self, patterns):
        """The door of the panel stands before every page of every part, also when the part forgot it. Going through it twice does no harm."""
        for pattern in patterns:
            if isinstance(pattern, URLPattern):
                pattern.callback = self.admin_view(pattern.callback)
            else:
                self.closed(pattern.url_patterns)
        return patterns

    def moved_urls(self):
        """A model that moved to another part keeps its table, and its old address leads to the new one: bookmarks go on working."""
        found = []
        for model in self._registry:
            meta, (label, _, name) = model._meta, model._meta.db_table.partition("_")
            if name == meta.model_name and label != meta.app_label:
                found.append(re_path(rf"^{label}/{name}/(?P<rest>.*)$", self.admin_view(moved), {"model": model}, name="moved_page"))
        return found

    def login(self, request, extra_context=None):
        # The admin's own login has neither captcha nor a limit on guesses.
        from cms_core import security

        from .views import PanelLoginView

        if request.method == "GET" and self.has_permission(request):
            return redirect("admin:index")
        answer = security.second_step(request)
        if answer is not None:
            return answer
        return PanelLoginView.as_view()(request)

    def password_change(self, request, extra_context=None):
        from .views import PanelPasswordView

        return PanelPasswordView.as_view(extra_context={**self.each_context(request), **(extra_context or {})})(request)

    def get_app_list(self, request, app_label=None):
        models = {m["object_name"]: m for app in super().get_app_list(request, app_label) for m in app["models"]}
        groups = []
        for name, items in registry.panel_groups():
            found = []
            for item in items:
                if item.model in models:
                    found.append({**models.pop(item.model), "name": item.title, "page": item.page, "count": item.count})
            groups.append((name, found))
        groups.append(("بقیه", list(models.values())))
        return [{"name": name, "app_label": "academy", "app_url": "", "has_module_perms": True, "models": found}
                for name, found in groups if found]

    def navigation(self, request, app_list):
        """[{"name", "items": [{"title", "url", "add_url", "count", "current"}], "current"}] for the menu, breadcrumbs and dashboard."""
        groups = {}
        for group in app_list:
            for model in group["models"]:
                address = model["admin_url"] or model["add_url"]
                if address:
                    page = model.get("page")
                    groups.setdefault(group["name"], []).append({
                        "title": model["name"], "url": reverse("admin:" + page) if page else address,
                        "list_url": address, "add_url": model["add_url"],
                        "count": model["count"](request) if model.get("count") else 0,
                    })
        for item in registry.panel_items(request):
            groups.setdefault(item["group"], []).append(item)
        groups.setdefault("حساب من", []).append({"title": "تغییر رمز", "url": reverse("admin:password_change")})
        # The longest address that this page is under is where the person is now.
        matches = [(len(url), id(item)) for items in groups.values() for item in items
                   for url in (item["url"], item.get("list_url")) if url and request.path.startswith(url)]
        here = max(matches)[1] if matches else None
        here = next((id(item) for items in groups.values() for item in items if item.get("here")), here)  # an area knows better
        for items in groups.values():
            for item in items:
                item["current"] = id(item) == here
        return [{"name": name, "items": items, "current": any(item["current"] for item in items)} for name, items in groups.items()]

    def each_context(self, request):
        from .seo import brand

        context = {**super().each_context(request), "site_title": brand(), "site_header": f"پنل {brand()}"}
        nav = self.navigation(request, context["available_apps"]) if context["has_permission"] else []
        here = next(((group["name"], item) for group in nav for item in group["items"] if item["current"]), None)
        return {**context, "panel_nav": nav, "panel_group": here and here[0], "panel_item": here and here[1]}

    def index(self, request, extra_context=None):
        user = request.user
        return super().index(request, {
            "shortcuts": [(title, reverse(name)) for title, name, perm in registry.shortcuts()
                          if (any(map(user.has_perm, [perm] if isinstance(perm, str) else perm)) if perm else user.is_superuser)],
            "tiles": registry.tiles(request), "notices": registry.notices(request),
            **(extra_context or {}),
        })
