"""Django settings dedicated to the authentication application."""

from configurations import values
from lasuite.configuration.values import SecretFileValue


class AuthenticationSettings:
    """Authentication settings: configure Django login and Python Social Auth."""

    LOGIN_URL = "authentication:login"
    LOGIN_REDIRECT_URL = values.Value(None, environ_prefix=None)
    LOGOUT_REDIRECT_URL = values.Value(None, environ_prefix=None)

    SOCIAL_AUTH_REQUIRE_POST = (
        False  # This will become the default in social-app-django>=6.0.0
    )

    SOCIAL_AUTH_SANITIZE_REDIRECTS = True
    SOCIAL_AUTH_ALLOWED_REDIRECT_HOSTS = values.ListValue([], environ_prefix=None)

    # Without it, SocialAuthExceptionMiddleware re-raises auth errors as a 500
    SOCIAL_AUTH_LOGIN_ERROR_URL = values.Value(
        None, environ_name="FRONTEND_LOGIN_ERROR_URL", environ_prefix=None
    )

    # Sign-ins older than this are deleted by the `clearsignins` command.
    SIGN_IN_RETENTION_DAYS = values.PositiveIntegerValue(
        default=90, environ_prefix=None
    )

    SOCIAL_AUTH_URL_NAMESPACE = "authentication:social"
    SOCIAL_AUTH_JSONFIELD_ENABLED = True

    SOCIAL_AUTH_USERNAME_IS_FULL_EMAIL = True  # Our User()'s username is an email
    SOCIAL_AUTH_STRATEGY = "authentication.social_auth.OptionalURLSettingStrategy"
    SOCIAL_AUTH_STORAGE = "authentication.social_auth.AccountsDjangoStorage"
    SOCIAL_AUTH_USER_FIELDS = ["email"]
    SOCIAL_AUTH_PROTECTED_USER_FIELDS = ["sub"]

    SOCIAL_AUTH_PIPELINE = (
        # Get the information we can about the user and return it in a simple
        # format to create the user instance later. In some cases the details are
        # already part of the auth response from the provider, but sometimes this
        # could hit a provider API.
        "social_core.pipeline.social_auth.social_details",
        # Get the social uid from whichever service we're authing thru. The uid is
        # the unique identifier of the given user in the provider.
        "social_core.pipeline.social_auth.social_uid",
        # Checks if the current social-account is already associated in the site.
        "social_core.pipeline.social_auth.social_user",
        # Make up a username for this person, appends a random string at the end if
        # there's any collision.
        "social_core.pipeline.user.get_username",
        # Associates the current social details with another user account with
        # a similar email address. Beware that could be a security issue if a
        # provider doesn't validate the email, as explained by the pipeline function.
        "social_core.pipeline.social_auth.associate_by_email",
        # Refuse the sign-in when the email belongs to another user, instead of
        # failing on its uniqueness when creating or updating the user.
        "authentication.social_auth.refuse_email_of_another_user",
        # Create a user account if we haven't found one yet.
        "social_core.pipeline.user.create_user",
        # Create the record that associates the social account with the user.
        "social_core.pipeline.social_auth.associate_user",
        # Populate the extra_data field in the social record with the values
        # specified by settings (and the default ones like access_token, etc).
        "social_core.pipeline.social_auth.load_extra_data",
        # Update the user record with any changed info from the auth service.
        "social_core.pipeline.user.user_details",
        # Capture analytics events once everything was done.
        "authentication.social_auth.capture_events",
        # Store the sign-in in the history, the middleware stores the failures
        # (SignInExceptionMiddleware).
        "authentication.social_auth.record_successful_sign_in",
    )
    SOCIAL_AUTH_DISCONNECT_PIPELINE = (
        # Verifies that the social association can be disconnected from the current
        # user (ensure that the user login mechanism is not compromised by this
        # disconnection).
        "social_core.pipeline.disconnect.allowed_to_disconnect",
        # Collects the social associations to disconnect.
        "social_core.pipeline.disconnect.get_entries",
        # Revoke any access_token when possible.
        "social_core.pipeline.disconnect.revoke_tokens",
        # Removes the social associations.
        "social_core.pipeline.disconnect.disconnect",
    )

    # ProConnect backend
    SOCIAL_AUTH_PRO_CONNECT_KEY = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_SECRET = SecretFileValue(environ_prefix=None)

    SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_ID_TOKEN_ISSUER = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_ACCESS_TOKEN_URL = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_AUTHORIZATION_URL = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_REVOKE_TOKEN_URL = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_USERINFO_URL = values.Value(environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_JWKS_URI = values.Value(environ_prefix=None)

    SOCIAL_AUTH_PRO_CONNECT_ACR_VALUES = values.Value(
        default="eidas1", environ_prefix=None
    )
    # Feature flag: request MFA_ACR_VALUES as essential instead of ACR_VALUES.
    SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED = values.BooleanValue(
        default=False, environ_prefix=None
    )
    SOCIAL_AUTH_PRO_CONNECT_MFA_ACR_VALUES = values.Value(
        default="eidas0-mfa eidas1-mfa eidas2 eidas3", environ_prefix=None
    )
    # Scopes requested in addition to the backend default ones. ProConnect rejects
    # the whole authorization request if one of them is not allowed for the client.
    SOCIAL_AUTH_PRO_CONNECT_SCOPE = values.ListValue([], environ_prefix=None)
    SOCIAL_AUTH_PRO_CONNECT_NO_DEFAULT_PROTECTED_USER_FIELDS = True
    SOCIAL_AUTH_PRO_CONNECT_PROTECTED_USER_FIELDS = (
        SOCIAL_AUTH_PROTECTED_USER_FIELDS
        + [
            # Copied from social_core.pipeline.user.user_details to allow `email` mutation
            "username",
            "id",
            "pk",
            "password",
            "is_active",
            "is_staff",
            "is_superuser",
        ]
    )
