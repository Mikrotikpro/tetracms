
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cms', '0002_menu'),
    ]

    operations = [
        migrations.AlterField(
            model_name='menuitem',
            name='kind',
            field=models.CharField(default='page', max_length=10, verbose_name='به کجا می\u200cرود'),
        ),
    ]
