from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from cms_core import themes
from cms_core.models import Theme
from cms_core.theming.engine import ThemeError


class Command(BaseCommand):
    help = "The theme of the site from the terminal: list, off (the built-in look), back, use <key>, install <zip>."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["list", "off", "back", "use", "install"])
        parser.add_argument("what", nargs="?", default="")

    def handle(self, action, what, **options):
        try:
            if action == "list":
                now = Theme.load().package
                for row in themes.available():
                    self.stdout.write(f"{'*' if row['key'] == now else ' '} {row['key'] or '(built-in)':30} {row['name']} {row['version']}")
                return
            if action == "off":
                themes.use("")
            elif action == "back":
                themes.way_back()
            elif action == "use":
                themes.use(what)
            elif not settings.THEME_DEV_MODE:
                raise CommandError("Unsigned themes are refused. Set CMS_DEV_MODE=1 in .env to install one.")
            else:
                row = themes.install(Path(what).read_bytes())
                self.stdout.write(f"installed: {row.slug}@{row.version}")
        except (ThemeError, OSError) as error:
            raise CommandError(str(error)) from None
        self.stdout.write(f"theme: {Theme.load().package or '(built-in)'}")
