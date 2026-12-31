from django.core.management.base import BaseCommand, CommandError

from cms_core.base.models import User
from cms_core import security, two_step


class Command(BaseCommand):
    help = "Switches the two-step login off for one person who lost the phone and the backup codes, and closes their sessions."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, email, **options):
        user = User.objects.filter(email=email.strip().lower()).first()
        if not user:
            raise CommandError(f"No account with the email {email}")
        found, closed = two_step.reset(user)
        security.record(None, user, "ورود دومرحله‌ای با دستور سرور خاموش شد.", user)
        self.stdout.write(f"Two-step login {'is off now' if found else 'was already off'}; {closed} sessions closed.")
