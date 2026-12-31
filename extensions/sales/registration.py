"""What this extension tells the core. Read once, when the site starts."""
from django.contrib.auth import get_user_model
from django.urls import path, reverse

from cms_core.api import PanelItem, may, on, register
from cms_core.api.panel import panel_address
from education.api import Enrollment

from . import card, messages, signals, texts, views
from .models import Coupon, Order, Refund

ALL, WRITE = "view add change delete", "view add change"
sales = register("sales")
sales.personal(Order, Refund)
sales.private_files(Order, "receipt")

# ---------- the public site

sales.urls([
    path("courses/<slug:slug>/buy/", views.buy, name="buy"),
    path("pay/order/<uuid:pk>/", views.order_page, name="order"),
])
sales.reserve("pay")


@on("robots.private")
def not_for_search_engines(addresses):
    return [addresses[0], "/pay/", *addresses[1:]]


@on("course.context")
def offer(context, course, request):
    """The box with the button on the page of a course. Without it the page says that the course is not on sale."""
    sale = views.on_sale(course)
    waiting = request.user.is_authenticated and request.user.orders.filter(course=course, status=Order.Status.REVIEW).first()
    return {**context, "on_sale": sale, "waiting": waiting, "offer": "academy/_offer.html" if waiting or sale else ""}


@on("measure.events")
def start_of_a_purchase(events):
    """The button "buy", and for a stranger the one that leads to an account first."""
    return [*events, ["purchase_start", r"^/courses/[^/]+/buy/|^/account/register/\?next=(/|%2F)courses"]]


sales.account_section("academy/_account_payments.html", views.account_payments, order=20)
sales.texts("courses", texts.WAITING, after="course_continue")
sales.texts("courses", texts.BUYING, after="course_notify")
sales.texts("pay", texts.PAYMENT, "پرداخت", before="account")
sales.texts("account", texts.ACCOUNT, after="account_browse")
signals.receipt_submitted.connect(messages.receipt_arrived, dispatch_uid="sales")
signals.card_changed.connect(messages.card_was_changed, dispatch_uid="sales")


# ---------- the panel

User = get_user_model()
sales.role("مدیر", {Coupon: ALL, Order: "view change"}, ["cms.view_order_money"],
           what="نوشته‌ها، ظاهر سایت، دوره‌ها، سفارش‌ها و دانشجوها. نه همکارها، نه کلیدها و بکاپ.")
sales.role("فروشنده", {Order: "view", Coupon: WRITE}, ["cms.view_order_money"],
           what="دیدن سفارش‌ها و رسیدها، و ساختن کد تخفیف تا سقف تعیین‌شده. پرداخت را تأیید نمی‌کند.")
sales.role("اپراتور", {Order: "view", User: "view", Enrollment: "view"},
           what="دیدن وضعیت سفارش‌ها، دانشجوها و دوره‌های بازشان. مبلغ و رسید را نمی‌بیند.")
sales.role("حسابدار", {Order: "view change"}, ["cms.view_order_money", "cms.export_orders"], what="تأیید یا رد پرداخت‌ها و خروجی مالی.")
sales.watch(Coupon, "code", "percent", "course", "max_uses", "expires_at", "is_active")

SALES = "فروش"
sales.offer(SALES, Order, "سفارش‌ها", "view")
sales.offer_right(SALES, "sales.change_order", "تأیید و رد واریز و ثبت بازگشت وجه")
sales.offer_right(SALES, "cms.view_order_money", "دیدن مبلغ و رسید سفارش")
sales.offer_right(SALES, "cms.export_orders", "گرفتن خروجی مالی")
sales.offer(SALES, Coupon, "کدهای تخفیف")


def waiting(request):
    return Order.objects.filter(status=Order.Status.REVIEW).count() if may(request.user, "view", Order) else 0


sales.panel_menu("فروش", [PanelItem("Order", "سفارش‌ها و رسیدها", count=waiting), PanelItem("Coupon", "کدهای تخفیف")], order=10)
sales.panel_urls(card.panel_urls)
sales.panel_items(card.panel_items, order=40)
sales.notice(card.notices)


@on("settings.notes")
def where_the_card_is(notes, request):
    if not request.user.is_superuser:
        return notes
    return [*notes, {"text": "شمارهٔ کارت برای واریز، صفحهٔ جدا دارد.", "url": reverse("admin:site_card"), "words": "کارت بانکی"}]


@on("enrollment.paid_with")
def paid_with(order, enrollment):
    return Order.objects.filter(user=enrollment.user_id, course=enrollment.course_id, status=Order.Status.PAID, refund=None).order_by("-reviewed_at").first()


def to_do(request):
    if not may(request.user, "view", Order):
        return []
    count = waiting(request)
    return [{"title": count, "text": "واریز منتظر تأیید", "hot": count > 0, "url": panel_address(Order, "changelist") + "?status__exact=review"}]


sales.tile(to_do, order=10)
