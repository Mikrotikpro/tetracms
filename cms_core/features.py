"""Optional features that come with the program: off until the superuser switches them on in "افزونه‌ها".

Not packages: the code is always there, so there is nothing to install. The switch is a row of Extension, like the one of an
installed extension; the dot keeps the two apart, a package id cannot have one.
"""
from cms_core.ext.api import switched_on

SEO = "cms.seo"
SPEED = "cms.speed"
FEATURES = {
    SEO: ("دستیار سئو و هوش مصنوعی", "امتیاز و پیشنهاد برای هر مقاله و صفحه، و آماده‌سازی سایت برای جستجو و دستیارهای هوش مصنوعی."),
    SPEED: ("سرعت و کش", "کش صفحه‌ها برای بازدیدکننده‌ها، پاک‌سازی کش و بهینه‌سازی‌ها."),
}


def on(ident):
    return ident in switched_on()
