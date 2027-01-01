import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_safe

from cms_core import assistants, landing, reach, registry, seo_assist, state, themes
from cms_core.rights import may
from cms_core.security import needs_code, password_problem, record

from . import browsers, captcha, seo, sms, throttle
from .forms import (
    CodeForm, LoginForm, MobileForm, PanelLoginForm, PanelPasswordForm, RecoverForm, RegisterForm, StaffPasswordLength,
)
from .models import Article, Category, OldAddress, Page, User
from .published import filled_categories, published_articles

log = logging.getLogger("academy")


@require_safe
def home(request):
    """The part of the site that has a home page shows it."""
    view = registry.home().view
    if view:
        return view(request)
    site = state.current().site
    ld = seo.script(seo.website(), seo.organization(site), seo.person(site))
    return themes.render(request, "home", "academy/start.html", {"articles": published_articles()[:12], "ld": ld})


# ---------- accounts

def safe_next(request):
    target = request.POST.get("next") or request.GET.get("next") or ""
    ok = url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure())
    return target if ok else ""


@never_cache
def register(request):
    if request.user.is_authenticated:
        return redirect("account")
    form = RegisterForm(request.POST or None)
    if request.method == "POST":
        ip = throttle.client_ip(request)
        if throttle.too_many(20, "register", ip):
            form.add_error(None, "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن.")
        else:
            throttle.hit("register", ip)
            if form.is_valid():
                login(request, form.save())
                answer = redirect(safe_next(request) or "account")
                browsers.remember(request, answer, request.user)
                return answer
    return render(request, "registration/register.html", {"form": form, "next": safe_next(request)})


class ThrottledLoginView(LoginView):
    """Slows password guessing down: from one address, against one account from one address, and against one account from everywhere."""

    template_name = "registration/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    too_often = "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن."

    @cached_property
    def buckets(self):
        """Counters of wrong tries with their limits. The first one is cleared after a good login."""
        ip, name = throttle.client_ip(self.request), browsers.login_name(self.request.POST.get("username", ""))
        address = (("login-ip", ip), 30)
        # Strangers can use up the tries of an account, so a browser that has been in before has tries of its own.
        if browser := browsers.known(self.request, name):
            return (("login-known", browser, name), 5), address
        return (("login", ip, name), 5), (("login-account", name), 20), address

    def refuse(self):
        log.warning("login throttled ip=%s", throttle.client_ip(self.request))
        messages.error(self.request, self.too_often)
        return self.render_to_response(self.get_context_data(form=self.get_form_class()(self.request)), status=429)

    def take_a_try(self):
        """Counted before the password is looked at, so that tries sent together cannot slip through. A mistyped captcha never
        gets here and costs nothing."""
        self.claimed = []
        for key, limit in self.buckets:
            if not (one := throttle.claim(limit, *key)):
                throttle.give_back(self.claimed)
                return False
            self.claimed.append(one)
        return True

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.may_try = self.take_a_try
        return form

    def post(self, request, *args, **kwargs):
        if any(throttle.too_many(limit, *key) for key, limit in self.buckets):
            return self.refuse()
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        return self.refuse() if form.has_error("__all__", "throttled") else super().form_invalid(form)

    def form_valid(self, form):
        throttle.give_back(self.claimed)
        throttle.clear(*self.buckets[0][0])
        answer = super().form_valid(form)
        if not needs_code(form.get_user()):  # otherwise the login is not complete yet; cms.security goes on from here
            browsers.remember(self.request, answer, form.get_user())
        return answer


class PanelLoginView(ThrottledLoginView):
    # An ordinary user who is already logged in must see the form, not bounce between panel and login.
    redirect_authenticated_user = False
    authentication_form = PanelLoginForm
    too_often = "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کنید."

    def get_default_redirect_url(self):
        return reverse("admin:index")

    def form_valid(self, form):
        # Only now can the length be seen: somebody may have become a colleague after choosing the password.
        if len(form.cleaned_data["password"]) < StaffPasswordLength.least:
            messages.warning(self.request, "رمز شما کوتاه‌تر از ۱۲ کاراکتر است. از «حساب من»، «تغییر رمز» رمز بلندتری بگذارید.")
        return super().form_valid(form)


class PanelPasswordView(PasswordChangeView):
    template_name = "admin/password_change_form.html"
    form_class = PanelPasswordForm

    def get_success_url(self):
        return reverse("admin:password_change_done")

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.request = self.request
        return form

    def form_invalid(self, form):
        return self.render_to_response(self.get_context_data(form=form), status=form.status)

    def form_valid(self, form):
        answer = super().form_valid(form)
        record(self.request, self.request.user, "رمز خودش را عوض کرد.")
        if not needs_code(self.request.user):
            browsers.remember(self.request, answer, self.request.user)
        return answer


def recoverable(mobile):
    """Staff are left out: whoever steals a SIM card must not get into the panel. For them there is `manage.py changepassword`."""
    return User.objects.filter(mobile=mobile, is_active=True, is_staff=False, is_superuser=False)


def may_send(mobile):
    """The daily limit of messages: sms has its own as soon as the services area brings it."""
    limit = getattr(sms, "may_send", None)
    return limit(mobile) if limit else throttle.take(10, "sms-day", mobile, window=24 * 3600)


@never_cache
def recover(request):
    """Step one: ask for the mobile number and send a code to it."""
    if not sms.enabled():
        return render(request, "registration/recover_off.html")
    form = RecoverForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        mobile, ip = form.cleaned_data["mobile"], throttle.client_ip(request)
        # The answer is the same for known, unknown and throttled numbers.
        if throttle.take(10, "sms-ip", ip) and throttle.take(3, "sms", mobile):
            if recoverable(mobile).exists() and may_send(mobile):
                sms.send_code(mobile)
        request.session["recover"] = mobile
        return redirect("recover_code")
    return render(request, "registration/recover.html", {"form": form})


@never_cache
def recover_code(request):
    """Step two: the code and a new password."""
    mobile = request.session.get("recover")
    if not mobile or not sms.enabled():
        return redirect("recover")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = recoverable(mobile).first()
        if user and sms.check_code(mobile, form.cleaned_data["code"]):
            # Changing the password also signs every other device out.
            user.set_password(form.cleaned_data["password"])
            user.save(update_fields=["password"])
            del request.session["recover"]
            throttle.clear("login", throttle.client_ip(request), browsers.login_name(user.email))
            messages.success(request, "رمزت عوض شد. حالا وارد شو.")
            return redirect("login")
        form.add_error("code", "کد درست نیست یا وقتش گذشته است.")
    return render(request, "registration/recover_code.html", {"form": form, "mobile": mobile})


@login_required
@never_cache
def change_mobile(request):
    form = MobileForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        mobile = form.cleaned_data["mobile"]
        # Every answer counts, also the one that a number is taken: it tells who is a customer here.
        if not throttle.take(5, "mobile", str(request.user.pk)):
            form.add_error(None, "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن.")
        elif problem := password_problem(request, form.cleaned_data["password"]):  # with the count of the panel: no second set of tries
            form.add_error("password", "رمز درست نیست." if problem.status == 200 else "تعداد تلاش‌ها زیاد شد. یک ربع دیگر دوباره امتحان کن.")
        elif User.objects.filter(mobile=mobile).exclude(pk=request.user.pk).exists():
            form.add_error("mobile", "این شماره برای حساب دیگری ثبت شده است.")
        else:
            request.user.mobile = mobile
            request.user.save(update_fields=["mobile"])
            messages.success(request, "شمارهٔ موبایلت عوض شد.")
            return redirect("account")
    return render(request, "registration/change_mobile.html", {"form": form})


@never_cache
@require_GET
def captcha_image(request, key):
    answer = captcha.answer_for(key)
    if answer is None:
        raise Http404
    return HttpResponse(captcha.draw(answer, key), content_type="image/png")


@never_cache
@require_GET
def captcha_new(request):
    key = captcha.new_key()
    return JsonResponse({"key": key, "image": reverse("captcha", args=[key])})


@login_required
@never_cache
def account(request):
    sections = [{"template": template, "data": context(request)} for template, context in registry.account_sections()]
    return render(request, "academy/account.html", {"sections": sections})


# ---------- articles and pages

@require_safe
def blog(request, category=None):
    current = get_object_or_404(Category, slug=category) if category else None
    articles = published_articles()
    if current:
        articles = articles.filter(category=current)
    page = Paginator(articles, 12).get_page(request.GET.get("page"))
    path = request.path + (f"?page={page.number}" if page.number > 1 else "")  # one address for the canonical and the list
    return themes.render(request, "blog", "academy/blog.html", {
        "page": page, "current": current, "seo": current or state.current().site.blog_seo,
        "categories": filled_categories(),
        "ld": seo.script(seo.listing(current.name if current else state.current().texts["blog_heading"], path, list(page)),
                         seo.breadcrumb(*seo.blog_crumbs(current))),
        "canonical": settings.SITE_URL + path,
    })


@require_safe
def article(request, slug):
    """Articles and fixed pages share the root of the site, because the old articles lived there."""
    items = Article.objects.select_related("category") if may(request, "view", Article) else published_articles()
    item = registry.apply("article.rows", items).filter(slug=slug).first()
    if not item and request.user.is_staff:
        draft = Article.objects.filter(slug=slug).first()  # a writer looks at their own draft
        if draft and may(request, "view", draft):
            item = registry.apply("article.rows", Article.objects.select_related("category")).get(pk=draft.pk)
    if item:
        site = state.current().site
        ld = seo.script(seo.article(item), seo.organization(site), seo.person(site),
                        seo.breadcrumb(*seo.blog_crumbs(item.category), (item.title, item.get_absolute_url())), seo_assist.faq_ld(item))
        others = published_articles().exclude(pk=item.pk)
        related = registry.apply("article.related", list(others.filter(category=item.category)[:4]), item=item, others=others)
        return themes.render(request, "article", "academy/article.html", registry.apply("article.context", {"item": item, "ld": ld, "related": related[:4]}, item=item))
    pages = Page.objects.all() if may(request, "view", Page) else Page.objects.filter(is_published=True)
    page = pages.select_related("layout").filter(slug=slug).first()
    if not page and request.user.is_staff:
        draft = Page.objects.select_related("layout").filter(slug=slug).first()
        page = draft if draft and may(request, "view", draft) else None
    if page:
        context = registry.apply("page.context", {"item": page, "site": state.current().site, "measuring": reach.told(request.path)}, item=page)
        template, context = landing.shown_as(page, context)
        if not context.get("ld") and page.is_published and not page.noindex:
            context["ld"] = seo.fixed_page(page, context["site"])
        return themes.render(request, "page" if template == "academy/page.html" else None, template, context)
    old = OldAddress.objects.select_related("article").filter(slug=slug, article__in=published_articles()).first()
    if old:
        return redirect(old.article, permanent=True)
    raise Http404


# ---------- misc

@require_safe
def robots(request):
    private = registry.apply("robots.private", ["/account/", "/captcha/"])
    everybody, trainers = assistants.robots_lines()
    lines = [*trainers, "User-agent: *", *everybody, *(f"Disallow: {address}" for address in private), "", f"Sitemap: {settings.SITE_URL}/sitemap.xml"]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


def not_found(request, exception=None):
    request.is_error = True  # no tools for statistics here, see cms_core/reach.py
    return themes.render(request, "404", "404.html", status=404)
