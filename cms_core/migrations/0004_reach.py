from django.db import migrations, models

from cms_core.adopt import AdoptModel


class Migration(migrations.Migration):
    """The table stays when the site goes back to the version before, so the next update may find it again."""

    dependencies = [("cms", "0003_menu_kinds")]
    operations = [
        AdoptModel(
            name="Reach",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("google_code", models.CharField(blank=True, max_length=100, verbose_name="کد تأیید گوگل")),
                ("bing_code", models.CharField(blank=True, max_length=40, verbose_name="کد تأیید بینگ")),
                ("yandex_code", models.CharField(blank=True, max_length=40, verbose_name="کد تأیید یاندکس")),
                ("ga4_id", models.CharField(blank=True, max_length=20, verbose_name="شناسهٔ Google Analytics")),
                ("gtm_id", models.CharField(blank=True, max_length=20, verbose_name="شناسهٔ Tag Manager")),
                ("clarity_id", models.CharField(blank=True, max_length=20, verbose_name="شناسهٔ Clarity")),
                ("training", models.CharField(
                    blank=True, choices=[("", "چیزی گفته نشود"), ("yes", "آزاد است"), ("no", "مجاز نیست")], default="", max_length=3,
                    verbose_name="آموزش مدل‌های هوش مصنوعی")),
                ("indexnow", models.BooleanField(default=False, verbose_name="خبر دادن به موتورهای جست‌وجو")),
                ("indexnow_key", models.CharField(blank=True, editable=False, max_length=32)),
            ],
            options={"verbose_name": "گوگل، آمار و هوش مصنوعی", "verbose_name_plural": "گوگل، آمار و هوش مصنوعی"},
        ),
    ]
