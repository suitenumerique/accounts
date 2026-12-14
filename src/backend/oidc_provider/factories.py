"""
OIDC Provider factories
"""

from datetime import timedelta

from django.utils import timezone

import factory.fuzzy
from faker import Faker
from oauth2_provider.models import (
    Application,
    get_access_token_model,
    get_application_model,
    get_grant_model,
    get_refresh_token_model,
)

from core.factories import UserFactory

from oidc_provider.models import ApplicationPolicy

fake = Faker()


CLIENT_ID = "oidc-test-client"
CLIENT_SECRET = "oidc-test-secret"  # noqa: S105
REDIRECT_URI = "https://client.example.test/callback"
LOGOUT_REDIRECT_URI = "https://client.example.test/logout-callback"


class ApplicationFactory(factory.django.DjangoModelFactory):
    """Factory for OAuth2 applications used in tests."""

    class Meta:
        model = get_application_model()

    name = factory.Sequence(lambda n: f"OIDC Test App {n!s}")
    client_id = factory.Sequence(lambda n: f"oidc-test-client-{n!s}")
    client_secret = factory.Sequence(lambda n: f"oidc-test-secret-{n!s}")
    client_type = Application.CLIENT_CONFIDENTIAL
    authorization_grant_type = Application.GRANT_AUTHORIZATION_CODE
    redirect_uris = factory.Faker("uri")
    algorithm = Application.RS256_ALGORITHM
    skip_authorization = True

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        """Create and validate the application before saving it."""
        manager = cls._get_manager(model_class)
        application = model_class(*args, **kwargs)
        application.clean()
        application.save(using=manager.db)
        return application


class SimpleApplicationFactory(ApplicationFactory):
    """Factory for OAuth2 applications used in tests."""

    client_id = CLIENT_ID
    client_secret = CLIENT_SECRET
    redirect_uris = REDIRECT_URI
    post_logout_redirect_uris = LOGOUT_REDIRECT_URI


class ApplicationPolicyFactory(factory.django.DjangoModelFactory):
    """Factory for the accounts' policy for an OAuth2 application."""

    class Meta:
        model = ApplicationPolicy

    application = factory.SubFactory(ApplicationFactory)
    import_users = False


def _in_one_hour():
    """Return an expiry datetime one hour from now."""
    return timezone.now() + timedelta(hours=1)


class GrantFactory(factory.django.DjangoModelFactory):
    """Factory for OAuth2 authorization grants used in tests."""

    class Meta:
        model = get_grant_model()

    user = factory.SubFactory(UserFactory)
    application = factory.SubFactory(ApplicationFactory)
    code = factory.Sequence(lambda n: f"grant-code-{n!s}")
    expires = factory.LazyFunction(_in_one_hour)
    redirect_uri = REDIRECT_URI
    scope = "openid"


class AccessTokenFactory(factory.django.DjangoModelFactory):
    """Factory for OAuth2 access tokens used in tests."""

    class Meta:
        model = get_access_token_model()

    user = factory.SubFactory(UserFactory)
    application = factory.SubFactory(ApplicationFactory)
    token = factory.Sequence(lambda n: f"access-token-{n!s}")
    expires = factory.LazyFunction(_in_one_hour)
    scope = "openid"


class RefreshTokenFactory(factory.django.DjangoModelFactory):
    """Factory for OAuth2 refresh tokens used in tests."""

    class Meta:
        model = get_refresh_token_model()

    user = factory.SubFactory(UserFactory)
    application = factory.SubFactory(ApplicationFactory)
    token = factory.Sequence(lambda n: f"refresh-token-{n!s}")
    access_token = None
