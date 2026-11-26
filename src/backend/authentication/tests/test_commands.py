"""Tests for the authentication management commands."""

from datetime import datetime

from django.core.management import call_command
from django.utils import timezone

from freezegun import freeze_time

from authentication.factories import SignInFactory
from authentication.models import SignIn


def test_clearsignins_deletes_the_days_before_the_retention_period(settings):
    """Only the sign-ins older than the retention period should be deleted."""
    settings.SIGN_IN_RETENTION_DAYS = 30
    kept = SignInFactory()
    expired = SignInFactory()
    SignIn.objects.filter(pk=kept.pk).update(
        created_at=timezone.make_aware(datetime(2026, 11, 1, 0, 0))
    )
    SignIn.objects.filter(pk=expired.pk).update(
        created_at=timezone.make_aware(datetime(2026, 10, 31, 23, 59))
    )

    with freeze_time("2026-12-01 23:00"):
        call_command("clearsignins")

    assert SignIn.objects.get() == kept
