"""Tests for Accounts's custom classes for Python Social Auth."""

from unittest import mock

from social_django.middleware import SocialAuthExceptionMiddleware

from authentication.backends import AuthACRNotAllowed
from authentication.factories import IdentityProviderUserFactory
from authentication.models import SignInStatus
from authentication.social_auth import SignInExceptionMiddleware, record_sign_in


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
