"""Accounts's custom classes for Python Social Auth."""

from django.conf import settings
from django.utils.translation import gettext

from oauth2_provider.models import get_application_model
from social_core.exceptions import AuthException
from social_django.middleware import SocialAuthExceptionMiddleware
from social_django.models import DjangoStorage
from social_django.strategy import DjangoStrategy

from core.utils import analytics
from core.utils.urls import add_query_params, get_query_params

from authentication.models import IdentityProviderUser, SignIn, SignInStatus
from authentication.utils import get_claim_from_identity_providers
from users.models import User


class OptionalURLSettingStrategy(DjangoStrategy):
    """Custom strategy to not resolve falsy settings suffixed by "_URL"."""

    def get_setting(self, name):
        value = getattr(settings, name)
        if not value:  # Don't try to do stuff if the settings is falsy
            return value
        return super().get_setting(name)


class AccountsDjangoStorage(DjangoStorage):
    """Custom storage to encrypt the `extra_data` content."""

    user = IdentityProviderUser


class EmailAlreadyUsed(AuthException):
    """The email returned by the identity provider belongs to another user."""

    def __init__(self, backend, email, other_user):
        super().__init__(
            backend,
            "The email returned by the identity provider belongs to another user: "
            f"{other_user.pk}",
        )
        self.email = email


def ensure_unique_email(backend, details, *args, user=None, **kwargs):
    """Pipeline function refusing the sign-in when the email returned by the
    identity provider belongs to another user than `user`.

    `user` is the user found by the previous steps: the user of the known identity
    (`social_user`), or the active user with this email (`associate_by_email`), or
    None.

    Two cases are refused, as they would otherwise fail on the email uniqueness:
    - a known identity for which the identity provider now returns the email of
      another user, often another account of the same person: `user_details`
      would update its user's email to it;
    - an unknown identity with the email of an inactive user, ignored by
      `associate_by_email`: `create_user` would create a user with it.

    `SignInExceptionMiddleware` stores the failed sign-in with the email and the
    other user's pk in its reason, and shows the user a generic message.
    """
    email = details.get("email")
    if not email:
        return None
    owner = User.objects.filter(email=User.objects.normalize_email(email)).first()
    if owner is not None and owner != user:
        raise EmailAlreadyUsed(backend, email, owner)
    return None


def record_sign_in(backend, status, *, user=None, id_token=None, reason=""):
    """Store a sign-in attempt with what was requested to and returned by the IdP."""
    id_token = id_token or {}
    uid = str(id_token.get("sub") or "")
    if user is None and uid:
        identity_provider = IdentityProviderUser.get_social_auth(backend.name, uid)
        user = identity_provider.user if identity_provider else None
    # The product's `/authorize` URL is the `next` URL of the sign-in.
    client_id = get_query_params(backend.strategy.session_get("next") or "").get(
        "client_id"
    )
    return SignIn.objects.create(
        user=user,
        provider=backend.name,
        uid=uid,
        application=get_application_model().objects.filter(client_id=client_id).first(),
        requested_acr=backend.acr_values(),
        acr=id_token.get("acr") or "",
        amr=id_token.get("amr") or [],
        status=status,
        reason=reason,
    )


def record_successful_sign_in(backend, user, *args, **kwargs):  # pylint: disable=unused-argument
    """Pipeline function to store the successful sign-in."""
    record_sign_in(backend, SignInStatus.SUCCESS, user=user, id_token=backend.id_token)


class SignInExceptionMiddleware(SocialAuthExceptionMiddleware):
    """Store the failed sign-ins before handling the authentication errors."""

    def process_exception(self, request, exception):
        backend = getattr(request, "backend", None)
        if (
            isinstance(exception, AuthException)
            and backend is not None
            and request.resolver_match.url_name == "complete"
            # `{backend}_state` is set in the session when the redirect to the IdP starts.
            and backend.get_session_state()
        ):
            sign_in = record_sign_in(
                backend,
                SignInStatus.FAILURE,
                id_token=getattr(exception, "id_token", None) or backend.id_token,
                reason=self.get_sign_in_reason(exception),
            )
            # Given to the error page by `get_redirect_uri`, for the support.
            request.failed_sign_in = sign_in
            analytics.capture_event(
                "auth:log-in-failed",
                distinct_id=str(sign_in.user.pk) if sign_in.user else None,
                properties={
                    "mfa_required": backend.mfa_required(),
                    "requested_acr": sign_in.requested_acr,
                    "acr": sign_in.acr or "missing",
                    "amr": sign_in.amr or None,
                },
            )
        return super().process_exception(request, exception)

    def get_sign_in_reason(self, exception):
        """Return the reason for the failed sign-in, including the email address
        if `EmailAlreadyUsed` is raised. Useful for support.

        The email is kept out of the exception message, which may be logged.
        """
        if isinstance(exception, EmailAlreadyUsed):
            return f"{exception} ({exception.email})"
        return str(exception)

    def get_message(self, request, exception):
        """Keep the pk of the user owning the email out of the `messages` cookie.

        The cookie is readable by the user: the pk is only stored in the failed
        sign-in reason, for the support.
        """
        if isinstance(exception, EmailAlreadyUsed):
            return gettext("This email address is already used by another account.")
        return super().get_message(request, exception)

    def get_redirect_uri(self, request, exception):
        """Tell the error page why the sign-in failed, for the errors it explains.

        Only a fixed code and the pk of the failed sign-in are added, as the
        exception message may hold internal details. The user can give this pk
        to the support.
        """
        url = super().get_redirect_uri(request, exception)
        if url and isinstance(exception, EmailAlreadyUsed):
            url = add_query_params(
                url,
                {
                    "error": "email_already_used",
                    "reference": str(request.failed_sign_in.pk),
                },
            )
        return url


def capture_events(
    *args,
    **kwargs,
):
    """Pipeline function to capture analytics events."""
    backend, user, social, is_new, new_association = (
        kwargs["backend"],
        kwargs["user"],
        kwargs["social"],
        kwargs["is_new"],
        kwargs["new_association"],
    )
    id_token = backend.id_token or {}
    analytics.capture_event(
        "identity_provider:data",
        distinct_id=str(user.pk),
        properties={
            "backend": social.provider,
            "backend_sub": social.uid,
            "backend_roles": social.extra_data.get("roles"),
            "backend_siret": social.extra_data.get("siret"),
            "mfa_required": backend.mfa_required(),
            "requested_acr": backend.acr_values(),
            "acr": id_token.get("acr") or None,
            "amr": id_token.get("amr") or None,
        },
    )
    if not any([is_new, new_association]):
        return None

    person_properties = {
        "sub": user.sub,
        "email": user.email,
        "siret": get_claim_from_identity_providers(
            user.identity_providers.order_by("-updated_at"), "siret"
        ),
    }
    # Set once on the person: the source distinguishes the users created at
    # login from the imported ones.
    set_once_properties = {"source": user.source}
    if is_new:
        analytics.capture_event(
            "account:created",
            distinct_id=str(user.pk),
            properties={
                **person_properties,
                "$set": person_properties,
                "$set_once": set_once_properties,
            },
        )
    if new_association:
        analytics.capture_event(
            "account:associated",
            distinct_id=str(user.pk),
            properties={
                "backend": social.provider,
                "backend_sub": social.uid,
                **person_properties,
                "$set": person_properties,
                "$set_once": set_once_properties,
            },
        )
    return None
