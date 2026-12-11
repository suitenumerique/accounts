"""Tests for Accounts's custom classes for Python Social Auth."""

from unittest import mock

import pytest
from social_django.middleware import SocialAuthExceptionMiddleware

from core.factories import UserFactory

from authentication.backends import AuthACRNotAllowed
from authentication.factories import IdentityProviderUserFactory
from authentication.models import SignInStatus
from authentication.social_auth import (
    EmailAlreadyUsed,
    SignInExceptionMiddleware,
    ensure_unique_email,
    record_sign_in,
)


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


def test_sign_in_exception_middleware_captures_failed_sign_in_of_known_user(settings):
    """The failed sign-in event of a known identity should be sent on its user."""
    settings.POSTHOG_KEY = {"id": "posthog-key", "host": "https://posthog.test"}
    identity_provider = IdentityProviderUserFactory()
    backend = mock.Mock()
    backend.name = "pro-connect"
    backend.strategy.session_get.return_value = None
    backend.mfa_required.return_value = True
    backend.acr_values.return_value = ["eidas2"]
    backend.get_session_state.return_value = "upstream-state"
    request = mock.Mock(backend=backend)
    request.resolver_match.url_name = "complete"
    id_token = {"sub": identity_provider.uid, "acr": "eidas1", "amr": ["pwd"]}

    with (
        mock.patch.object(SocialAuthExceptionMiddleware, "process_exception"),
        mock.patch("posthog.capture") as posthog_capture_mock,
    ):
        SignInExceptionMiddleware(mock.Mock()).process_exception(
            request, AuthACRNotAllowed(backend, id_token, ["eidas2"])
        )

    posthog_capture_mock.assert_called_once_with(
        "auth:log-in-failed",
        distinct_id=str(identity_provider.user.pk),
        properties={
            "mfa_required": True,
            "requested_acr": ["eidas2"],
            "acr": "eidas1",
            "amr": ["pwd"],
            "environment": settings.ENVIRONMENT,
            "release": settings.RELEASE,
        },
    )


@pytest.mark.parametrize(
    "user_found, email, refused",
    [
        # A known identity: `social_user` found its user.
        pytest.param("user", "user@example.com", False, id="own_email"),
        pytest.param("user", "new@example.com", False, id="new_free_email"),
        pytest.param("user", "active@example.com", True, id="email_of_another_user"),
        # An unknown identity with the email of an active user: associated to it by
        # `associate_by_email`.
        pytest.param(
            "active", "active@example.com", False, id="associated_active_user"
        ),
        # An unknown identity: no user found, `create_user` creates one.
        pytest.param(None, "inactive@example.com", True, id="email_of_inactive_user"),
        pytest.param(None, "new@example.com", False, id="unknown_identity_free_email"),
        pytest.param("user", "", False, id="no_email"),
    ],
)
def test_ensure_unique_email(user_found, email, refused):
    """The sign-in should be refused when the email belongs to another user than the
    user found by the previous steps, inactive users included."""
    users = {
        "user": UserFactory(email="user@example.com"),
        "active": UserFactory(email="active@example.com"),
        "inactive": UserFactory(email="inactive@example.com", is_active=False),
    }
    user = users.get(user_found)

    if refused:
        with pytest.raises(EmailAlreadyUsed) as error:
            ensure_unique_email(mock.Mock(), {"email": email}, user=user)
        other_user = next(u for u in users.values() if u.email == email)
        assert str(error.value) == f"Email of another user: {other_user.pk}"
    else:
        assert ensure_unique_email(mock.Mock(), {"email": email}, user=user) is None
