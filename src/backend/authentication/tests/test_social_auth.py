"""Tests for Accounts's custom classes for Python Social Auth."""

from unittest import mock

from authentication.factories import IdentityProviderUserFactory
from authentication.models import SignInStatus
from authentication.social_auth import record_sign_in


def test_record_sign_in_failure_finds_the_user_by_sub():
    """A failed sign-in of a known identity should be linked to its user."""
    identity_provider = IdentityProviderUserFactory()
    backend = mock.Mock()
    backend.name = "pro-connect"
    backend.strategy.session_get.return_value = None
    backend.acr_values.return_value = ["eidas2"]

    sign_in = record_sign_in(
        backend,
        SignInStatus.FAILURE,
        id_token={"sub": identity_provider.uid, "acr": "eidas1"},
        reason="ACR not allowed",
    )

    assert sign_in.user == identity_provider.user
    # No `next` in the session: a direct sign-in to Accounts,
    # not through a product.
    assert sign_in.application is None
