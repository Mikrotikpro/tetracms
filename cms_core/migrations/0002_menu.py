"""Wrote the first menu of the first site. They live in the package of that site now. The name stays: databases know it."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("cms", "0001_initial"), ("academy", "0005_image_sizes")]
    operations = []
