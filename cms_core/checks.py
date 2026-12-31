"""Asked by `migrate`, and by `check --database default`."""
from django.conf import settings
from django.core.checks import Error, Tags, register
from django.db import connections
from django.db.migrations.recorder import MigrationRecorder


@register(Tags.database)
def parts_that_were_left_out(app_configs, databases, **kwargs):
    """The tables of a part point to people and articles. Without its code nobody cleans them up, and the database refuses the deletion."""
    found = []
    for alias in databases or []:
        there = {app for app, _ in MigrationRecorder(connections[alias]).applied_migrations()}
        left_out = sorted(there & set(settings.KNOWN_PARTS.split()) - set(settings.PARTS))
        if left_out:
            found.append(Error(f"CMS_PARTS leaves out {', '.join(left_out)}, but this database has the tables.",
                               hint="Put it back into CMS_PARTS in .env.", id="cms.E001"))
    return found
