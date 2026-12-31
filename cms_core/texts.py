"""Every sentence of the site that the owner can change. The database holds only what differs from the defaults.

Groups are in the order a visitor meets them. A word in {braces} stands for something the site fills in, so it has to stay.
Messages of forms are not here: they belong to the code that checks the form.
Here are the texts of the core. Parts of the site add theirs, and the site its own defaults, with cms_core.api.
"""
import re

GROUPS = {}  # id -> (title, [key, ...])
REGISTRY = {}  # key -> (title of the group, label, default)
LONGEST = {}  # places with little room; elsewhere three times the default will do
MAY_BE_EMPTY = {"brand_latin"}  # stored as blank it stays blank, instead of falling back to the default
SLOT = re.compile(r"\{[^{}]*\}")


def add(group, items, title="", before="", after=None):
    """items = [(key, label, default) or (key, label, default, most letters)]. The rest as in registry.Registry.texts."""
    if title:
        names = list(GROUPS)
        here = names.index(before) if before in names else len(names)
        order = [*names[:here], group, *names[here:]]
        GROUPS[group] = (title, [])
        for name in order:  # a dict keeps the order in which its keys came
            GROUPS[name] = GROUPS.pop(name)
    title, keys = GROUPS[group]
    here = 0 if after == "" else keys.index(after) + 1 if after in keys else len(keys)
    keys[here:here] = [key for key, *_ in items]
    for key, label, default, *longest in items:
        if key in REGISTRY:
            raise RuntimeError(f"two parts have a text {key}")
        REGISTRY[key] = (title, label, default)
        if longest:
            LONGEST[key] = longest[0]
    order = [key for _, keys in GROUPS.values() for key in keys]
    for key in order:
        REGISTRY[key] = REGISTRY.pop(key)


def replace(defaults):
    for key, default in defaults.items():
        group, label, before = REGISTRY[key]
        if SLOT.findall(before) != SLOT.findall(default):
            raise RuntimeError(f"{key} must keep {SLOT.findall(before)}")
        REGISTRY[key] = (group, label, default)


add("names", [
    ("brand", "نام سایت", "سایت من", 40),
    ("brand_latin", "نام سایت به انگلیسی، برای گوگل", ""),
    ("teacher", "نام مدرس", "نویسندهٔ سایت", 40),
    ("teacher_job", "کار مدرس، برای گوگل", "نویسنده"),
    ("site_description", "توضیح سایت در گوگل، برای صفحه‌هایی که توضیح ندارند", "نوشته‌ها و آموزش‌های {مدرس}"),
], "نام‌ها")
add("frame", [
    ("header_login", "لینک ورود", "ورود", 16),
    ("header_account", "لینک حساب، بعد از ورود", "حساب من", 16),
    ("header_menu", "دکمهٔ منو در موبایل", "منو", 12),
    ("nav_main", "نام منوی بالا برای صفحه‌خوان", "منوی اصلی"),
    ("nav_footer", "نام منوی پایین برای صفحه‌خوان", "پاورقی"),
    ("skip", "لینک پرش برای صفحه‌کلید", "رفتن به محتوا"),
    ("copy", "دکمهٔ کپی کنار دستورها", "کپی", 16),
    ("copied", "بعد از کپی", "کپی شد", 16),
    ("copy_failed", "وقتی کپی نشد", "کپی نشد", 16),
], "بالا و پایین سایت")
add("account", [
    ("account_title", "حساب: عنوان صفحه در مرورگر", "حساب من"),
    ("account_hello", "حساب: تیتر", "سلام {نام}"),
    ("account_mobile", "حساب: پیش از شمارهٔ موبایل", "موبایل برای بازیابی رمز:"),
    ("account_no_mobile", "حساب: وقتی موبایل ندارد", "ثبت نشده"),
    ("account_change", "حساب: لینک عوض کردن موبایل", "تغییر"),
    ("account_logout", "حساب: دکمهٔ خروج", "خروج از حساب"),
    ("login_title", "ورود: عنوان صفحه در مرورگر", "ورود"),
    ("login_heading", "ورود: تیتر", "ورود"),
    ("login_button", "ورود: دکمه", "وارد شو"),
    ("login_no_account", "ورود: سؤال پایین فرم", "حساب نداری؟"),
    ("login_register", "ورود: لینک ثبت‌نام", "ثبت‌نام کن"),
    ("login_forgot", "ورود: لینک فراموشی رمز", "رمزم را فراموش کرده‌ام"),
    ("register_title", "ثبت‌نام: عنوان صفحه در مرورگر", "ثبت‌نام"),
    ("register_heading", "ثبت‌نام: تیتر", "ساخت حساب"),
    ("register_button", "ثبت‌نام: دکمه", "حساب بساز"),
    ("register_have_account", "ثبت‌نام: سؤال پایین فرم", "حساب داری؟"),
    ("register_login", "ثبت‌نام: لینک ورود", "وارد شو"),
    ("recover_title", "بازیابی رمز: عنوان صفحه در مرورگر", "بازیابی رمز"),
    ("recover_heading", "بازیابی رمز: تیتر", "بازیابی رمز"),
    ("recover_intro", "بازیابی رمز: توضیح", "شماره‌ای را بنویس که با آن ثبت‌نام کردی. یک کد شش‌رقمی برایت پیامک می‌شود."),
    ("recover_button", "بازیابی رمز: دکمه", "کد را بفرست"),
    ("recover_off", "بازیابی رمز: وقتی پیامک خاموش است", "بازیابی با پیامک هنوز فعال نشده است. در تلگرام پیام بده تا کمکت کنیم."),
    ("recover_message", "بازیابی رمز: دکمه وقتی پیامک خاموش است", "پیام در تلگرام"),
    ("code_title", "رمز تازه: عنوان صفحه در مرورگر", "رمز تازه"),
    ("code_heading", "رمز تازه: تیتر", "رمز تازه بساز"),
    ("code_intro", "رمز تازه: توضیح", "اگر {شماره} حساب داشته باشد، کد تا یک دقیقهٔ دیگر می‌رسد و ۵ دقیقه اعتبار دارد."),
    ("code_button", "رمز تازه: دکمه", "ذخیرهٔ رمز"),
    ("code_missing", "رمز تازه: سؤال پایین فرم", "کد نرسید؟"),
    ("code_again", "رمز تازه: لینک پایین فرم", "دوباره بفرست"),
    ("mobile_title", "تغییر موبایل: عنوان صفحه در مرورگر", "تغییر موبایل"),
    ("mobile_heading", "تغییر موبایل: تیتر", "تغییر موبایل"),
    ("mobile_button", "تغییر موبایل: دکمه", "ذخیره"),
    ("captcha_alt", "عکس امنیتی: توضیح برای صفحه‌خوان", "تصویر عددها"),
    ("captcha_new", "عکس امنیتی: دکمه", "عکس تازه"),
], "حساب و ورود")
add("blog", [
    ("blog_heading", "تیتر صفحهٔ آموزش‌ها", "آموزش‌های رایگان"),
    ("blog_crumb", "نام این بخش در مسیر بالای مقاله و گوگل", "آموزش‌ها"),
    ("blog_categories", "نام فهرست دسته‌ها برای صفحه‌خوان", "دسته‌ها"),
    ("blog_all", "دکمهٔ همهٔ دسته‌ها", "همه"),
    ("blog_empty", "وقتی مقاله‌ای نیست", "هنوز مقاله‌ای منتشر نشده است."),
    ("blog_pages", "نام دکمه‌های صفحه برای صفحه‌خوان", "صفحه‌ها"),
    ("blog_previous", "دکمهٔ صفحهٔ قبل", "صفحهٔ قبل"),
    ("blog_next", "دکمهٔ صفحهٔ بعد", "صفحهٔ بعد"),
    ("blog_page", "ته عنوان مرورگر، از صفحهٔ دوم به بعد", "صفحهٔ {عدد}"),
    ("article_draft", "بالای پیش‌نویس‌ها، فقط برای شما", "پیش‌نویس است و فقط تو می‌بینی‌اش."),
    ("article_crumb", "نام مسیر برای صفحه‌خوان", "مسیر"),
    ("article_by", "پیش از نام نویسنده", "نوشتهٔ"),
    ("article_updated", "پیش از تاریخ", "به‌روزرسانی"),
    ("article_video", "نام ویدیو برای صفحه‌خوان", "ویدیوی {عنوان}"),
    ("article_question", "سؤال آخر مقاله", "سؤالی مانده؟"),
    ("article_ask", "لینک آخر مقاله", "در تلگرام بپرس"),
    ("article_related", "تیتر مقاله‌های مربوط", "بعدش این‌ها را ببین"),
], "آموزش‌ها")
add("consent", [
    ("consent_text", "پرسش از بازدیدکننده", "می‌خواهیم بدانیم کدام صفحه‌ها به درد می‌خورد. اگر اجازه بدهی، ابزار آمار روشن می‌شود و کوکی می‌گذارد. بدون اجازه هم همه‌چیز کار می‌کند."),
    ("consent_yes", "دکمهٔ اجازه", "قبول", 16),
    ("consent_no", "دکمهٔ رد", "نه، ممنون", 16),
    ("consent_more", "لینک به حریم خصوصی", "چه چیزی ثبت می‌شود؟"),
    ("consent_change", "لینک پایین سایت برای عوض کردن جواب", "تنظیم آمار"),
    ("consent_privacy_title", "حریم خصوصی: تیتر", "آمار بازدید، فقط با اجازهٔ تو"),
    ("consent_privacy", "حریم خصوصی: توضیح", "تا «قبول» را نزنی، هیچ ابزار آماری باز نمی‌شود و کوکی‌اش هم گذاشته نمی‌شود. این ابزارها فقط در صفحه‌های عمومی سایت‌اند، نه در حساب و صفحه‌های خصوصی:"),
    ("consent_privacy_google", "حریم خصوصی: گوگل آنالیتیکس", "گوگل آنالیتیکس: صفحه‌هایی که می‌بینی، از کجا آمده‌ای، نوع مرورگر و دستگاه، شهر تقریبی و کلیک روی چند لینک مهم، مثل تماس. تبلیغات و سیگنال‌های گوگل خاموش است."),
    ("consent_privacy_clarity", "حریم خصوصی: کلاریتی", "کلاریتی مایکروسافت: حرکت ماوس، اسکرول و کلیک‌ها را در همین صفحه‌ها ثبت می‌کند تا بفهمیم کجا گیج‌کننده است. کوکی تبلیغاتی مایکروسافت خاموش است."),
    ("consent_privacy_end", "حریم خصوصی: پس گرفتن اجازه", "این اطلاعات روی سرورهای همان شرکت‌ها، بیرون از ایران، نگه داشته می‌شود. نام، ایمیل و موبایلت را برایشان نمی‌فرستیم. جوابت شش ماه در یک کوکی یک‌کلمه‌ای می‌ماند. هر وقت خواستی، از «تنظیم آمار» پایین صفحه جوابت را عوض کن؛ کوکی‌هایشان همان لحظه پاک می‌شود."),
], "اجازهٔ آمار")
add("missing", [
    ("missing_title", "عنوان صفحه در مرورگر", "صفحه پیدا نشد"),
    ("missing_heading", "تیتر", "این صفحه پیدا نشد"),
    ("missing_text", "توضیح", "شاید آدرس عوض شده باشد."),
    ("missing_home", "دکمه", "صفحهٔ اصلی"),
], "صفحهٔ پیدانشده")


def merged(stored):
    """key -> what the site shows. A blank text means the default; keys that no longer exist are left out."""
    texts = {key: stored.get(key, "").strip() or default for key, (_, _, default) in REGISTRY.items()}
    for key in MAY_BE_EMPTY & texts.keys():
        # The second name belongs to the first: it must not outlive a brand that has changed.
        if key in stored or stored.get("brand", "").strip() not in ("", REGISTRY["brand"][2]):
            texts[key] = stored.get(key, "").strip()
    return texts
