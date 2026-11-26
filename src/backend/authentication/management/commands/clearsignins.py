"""Delete the sign-ins older than the retention period."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from authentication.models import SignIn


class Command(BaseCommand):
    """Delete the sign-ins older than `SIGN_IN_RETENTION_DAYS`."""

    help = "Delete the sign-ins older than SIGN_IN_RETENTION_DAYS."

    def handle(self, *args, **options):
        """Delete the sign-ins of the days before the retention period."""
        start_of_today = timezone.localtime().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        deleted, _ = SignIn.objects.filter(
            created_at__lt=start_of_today
            - timedelta(days=settings.SIGN_IN_RETENTION_DAYS)
        ).delete()
        self.stdout.write(f"{deleted} sign-ins deleted.")
