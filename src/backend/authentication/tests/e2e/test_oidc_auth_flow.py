"""
End-to-end tests for the complete OIDC authentication flow.

These tests verify that:
1. The full flow works: a product requests authentication from Accounts,
   Accounts redirects the user to the upstream OIDC provider, retrieves tokens,
   creates/updates the user, then returns an authorization code to the product.
2. When the user already has an active session, Accounts does not contact
   the upstream OIDC provider and directly grants the authorization code to the product.
3. When MFA is required, Accounts asks the upstream OIDC provider for an
   essential `acr` claim, and only signs in users whose ID token `acr` is one
   of the requested MFA values.
4. The ACR and AMR of a successful or failed sign-in are sent to PostHog.
"""

import json
import re
import time
from unittest import mock
from urllib.parse import urljoin, urlparse

from django.contrib import auth, messages
from django.http import QueryDict
from django.urls import reverse

import jwt
import pytest
from freezegun import freeze_time
from pytest_django.asserts import assertRedirects  # pylint: disable=no-name-in-module

from core.factories import UserFactory
from core.utils.urls import get_query_params

from authentication.factories import IdentityProviderUserFactory
from authentication.models import SignIn, SignInStatus
from oidc_provider.factories import (
    CLIENT_ID,
    CLIENT_SECRET,
    REDIRECT_URI,
    SimpleApplicationFactory,
)
from users.imports import match_or_create_product_users
from users.models import User, UserSource

# pylint: disable=too-many-lines


@pytest.fixture(name="upstream_oidc_mocks")
def upstream_oidc_mocks_fixture(settings, responses, invalidate_psa_backends_cache):  # pylint: disable=unused-argument
    """Fixture that mock HTTP calls to an upstream OIDC Provider."""
    settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT = "http://upstream-oidc.test"
    settings.SOCIAL_AUTH_PRO_CONNECT_KEY = "accounts-rp"
    settings.SOCIAL_AUTH_PRO_CONNECT_SECRET = "accounts-rp-secret"
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED = False
    settings.SOCIAL_AUTH_PRO_CONNECT_ACR_VALUES = "eidas1"
    settings.LOGIN_REDIRECT_URL = "/"

    well_known = {
        "issuer": settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT,
        "authorization_endpoint": f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/authorize/",
        "token_endpoint": f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/token/",
        "userinfo_endpoint": f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/userinfo/",
        "end_session_endpoint": f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/logout/",
    }
    responses.add(
        responses.GET,
        re.compile(
            re.escape(
                f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/.well-known/openid-configuration"
            )
        ),
        json=well_known,
        status=200,
    )
    responses.add(
        responses.POST,
        re.compile(re.escape(well_known["token_endpoint"])),
        json={
            "access_token": "upstream-access-token",
            "id_token": "upstream-id-token",
            "refresh_token": "upstream-refresh-token",
            "token_type": "Bearer",
        },
        status=200,
    )


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_full_oidc_auth_flow_new_user(responses, settings, client):  # pylint: disable=too-many-locals
    """
    Verify the complete end-to-end OIDC authentication flow for a new user.

    Scenario:
    1. The product redirects the user to Accounts's authorization endpoint.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with a code.
    4. Accounts exchanges the code for tokens (HTTP call to the upstream OIDC provider).
    5. Accounts creates the user, establishes a session and sends events to PostHog.
    6. Accounts redirects the user to the product with an authorization code.
    7. The product exchanges this code for tokens from Accounts.

    Asserts that the upstream OIDC provider is contacted at least once (token +
    userinfo), that a user is created in the database and that PostHog receives
    the identity provider data, the account creation and association,
    and the login events.
    """
    settings.POSTHOG_KEY = {"id": "posthog-key", "host": "https://posthog.test"}
    settings.SOCIAL_AUTH_PRO_CONNECT_SCOPE = ["roles", "custom"]
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED = False
    settings.SOCIAL_AUTH_PRO_CONNECT_ACR_VALUES = "eidas1"
    SimpleApplicationFactory()
    sub = "test-user-sub-123"

    # ---- Step 1: The product sends the user to Accounts's authorization endpoint ----
    oauth2_provider_authorize_url = reverse(
        "oauth2_provider:authorize",
        query={
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid email",
        },
    )
    oauth2_provider_authorize_response = client.get(oauth2_provider_authorize_url)

    # Accounts must redirect to login because the user is not authenticated
    authentication_login_url = reverse(
        "authentication:login", query={"next": oauth2_provider_authorize_url}
    )
    assertRedirects(
        oauth2_provider_authorize_response,
        authentication_login_url,
        fetch_redirect_response=False,
    )

    # Then we get redirected to the upstream OIDC provider
    oidc_upstream_response = client.get(authentication_login_url, follow=False)
    assert oidc_upstream_response.status_code == 302
    assert oidc_upstream_response.url.startswith(
        settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT
    )

    # Extract the `state` from the redirect URL
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)
    assert callback_params["client_id"] == settings.SOCIAL_AUTH_PRO_CONNECT_KEY
    assert callback_params["redirect_uri"] == urljoin(
        "http://testserver",
        reverse("authentication:social:complete", kwargs={"backend": "pro-connect"}),
    )
    assert (
        callback_params["scope"]
        == "roles custom openid email given_name usual_name siret"
    )

    # ---- Step 2: The upstream OIDC provider calls back Accounts with an authorization code ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": sub,
                "iss": "",
                "aud": "",
                "email": "testuser@example.com",
                "acr": "eidas1",
                "amr": ["pwd"],
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": "testuser@example.com",
                "given_name": "Test",
                "usual_name": "User",
                "siret": "1234567890123",
                "roles": ["agent_public", "agent_public_etat"],
                "custom": {"email_verified": True, "phone_number_verified": False},
            },
        ),
        mock.patch("posthog.capture") as posthog_capture_mock,
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # Accounts must redirect after successful authentication
    assertRedirects(
        callback_response, oauth2_provider_authorize_url, fetch_redirect_response=False
    )

    # The user must now be authenticated in the session
    user = User.objects.get()
    assert user.sub != sub
    assert user.email == "testuser@example.com"
    assert user.short_name == "Test"
    assert user.full_name == "Test User"
    assert user.identity_providers.get(provider="pro-connect", uid=sub).extra_data == {
        "_oidc_id_token_context": {"aud": "", "iss": "", "sub": "test-user-sub-123"},
        "access_token": "upstream-access-token",
        # `auth_time` and `last_login` are computed at different moments and may
        # straddle a second boundary.
        "auth_time": pytest.approx(int(user.last_login.timestamp()), abs=1),
        "email": "testuser@example.com",
        "email_verified": True,
        "given_name": "Test",
        "id_token": "upstream-id-token",
        "refresh_token": "upstream-refresh-token",
        "roles": ["agent_public", "agent_public_etat"],
        "siret": "1234567890123",
        "sub": "test-user-sub-123",
        "token_type": "Bearer",
        "usual_name": "User",
    }

    sign_in = SignIn.objects.get()
    assert sign_in.user == user
    assert sign_in.application.client_id == CLIENT_ID
    assert sign_in.uid == sub
    assert sign_in.status == SignInStatus.SUCCESS
    assert sign_in.requested_acr == ["eidas1"]
    assert sign_in.acr == "eidas1"
    assert sign_in.amr == ["pwd"]

    # The events sent to PostHog
    person_properties = {
        "sub": str(user.sub),
        "email": "testuser@example.com",
        "siret": ["1234567890123"],
    }
    common_properties = {
        "environment": settings.ENVIRONMENT,
        "release": settings.RELEASE,
    }
    assert posthog_capture_mock.call_args_list == [
        mock.call(
            "identity_provider:data",
            distinct_id=str(user.pk),
            properties={
                "backend": "pro-connect",
                "backend_sub": sub,
                "backend_roles": ["agent_public", "agent_public_etat"],
                "backend_siret": "1234567890123",
                "mfa_required": False,
                "requested_acr": ["eidas1"],
                "acr": "eidas1",
                "amr": ["pwd"],
                **common_properties,
            },
        ),
        mock.call(
            "account:created",
            distinct_id=str(user.pk),
            properties={
                **person_properties,
                "$set": person_properties,
                "$set_once": {"source": "login"},
                **common_properties,
            },
        ),
        mock.call(
            "account:associated",
            distinct_id=str(user.pk),
            properties={
                "backend": "pro-connect",
                "backend_sub": sub,
                **person_properties,
                "$set": person_properties,
                "$set_once": {"source": "login"},
                **common_properties,
            },
        ),
        mock.call(
            "django:user_logged_in",
            distinct_id=str(user.pk),
            properties={
                **person_properties,
                "$set": person_properties,
                **common_properties,
            },
        ),
    ]

    # Follow the post-login redirect chain until we find the redirect to the product
    follow_response = client.get(callback_response.url, follow=True)
    # The last redirect must point to the product
    final_url = follow_response.redirect_chain[-1][0]
    assert final_url.startswith(REDIRECT_URI), (
        f"The final redirect must point to the product, got: {final_url}"
    )

    # Extract the authorization code returned to the product
    final_params = QueryDict(urlparse(final_url).query)

    # ---- Step 3: The product exchanges the code for tokens ----
    token_response = client.post(
        reverse("oauth2_provider:token"),
        {
            "grant_type": "authorization_code",
            "code": final_params["code"],
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    assert token_response.status_code == 200
    token_data = token_response.json()
    assert "access_token" in token_data
    assert "id_token" in token_data

    # Verify that the upstream OIDC provider was contacted (openid-configuration + token)
    assert [c.request.url for c in responses.calls] == [
        "http://upstream-oidc.test/.well-known/openid-configuration",
        "http://upstream-oidc.test/token/",
    ]


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_full_oidc_auth_flow_associated_user(settings, client):  # pylint: disable=too-many-locals
    """
    Verify the complete end-to-end OIDC authentication flow for an already associated user.

    Scenario:
    1. The product sends the user to Accounts's authorization endpoint.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with an authorization code.
    """
    SimpleApplicationFactory()
    idp_user = IdentityProviderUserFactory()
    expected_user_info = UserFactory.build(sub=idp_user.uid)
    expected_user_usual_name = expected_user_info.full_name.replace(
        expected_user_info.short_name, ""
    ).strip()

    # ---- Step 1: The product sends the user to Accounts's authorization endpoint
    oauth2_provider_authorize_url = reverse(
        "oauth2_provider:authorize",
        query={
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid email",
        },
    )
    oauth2_provider_authorize_response = client.get(oauth2_provider_authorize_url)

    # ---- Step 2: Accounts redirects the user to the upstream OIDC provider
    authentication_login_url = reverse(
        "authentication:login", query={"next": oauth2_provider_authorize_url}
    )
    assertRedirects(
        oauth2_provider_authorize_response,
        authentication_login_url,
        fetch_redirect_response=False,
    )

    oidc_upstream_response = client.get(authentication_login_url, follow=False)
    assert oidc_upstream_response.status_code == 302
    assert oidc_upstream_response.url.startswith(
        settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT
    )

    # ---- Step 3: The upstream OIDC provider calls back Accounts with an authorization code
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)
    assert callback_params["client_id"] == settings.SOCIAL_AUTH_PRO_CONNECT_KEY
    assert callback_params["redirect_uri"] == urljoin(
        "http://testserver",
        reverse("authentication:social:complete", kwargs={"backend": "pro-connect"}),
    )
    assert callback_params["scope"] == "openid email given_name usual_name siret"

    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": expected_user_info.sub,
                "iss": "",
                "aud": "",
                "email": expected_user_info.email,
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": expected_user_info.sub,
                "email": expected_user_info.email,
                "given_name": expected_user_info.short_name,
                "usual_name": expected_user_usual_name,
                "siret": "1234567890123",
            },
        ),
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # Accounts must redirect after successful authentication
    assertRedirects(
        callback_response, oauth2_provider_authorize_url, fetch_redirect_response=False
    )

    # The user must now be authenticated in the session
    user = User.objects.get()
    # sub must not change
    assert user.sub == idp_user.user.sub
    assert user.sub != expected_user_info.sub
    # email should be updated
    assert user.email == expected_user_info.email
    # short_name and full_name as well
    assert user.short_name == expected_user_info.short_name
    assert (
        user.full_name == f"{expected_user_info.short_name} {expected_user_usual_name}"
    )

    assert user.identity_providers.get(
        provider="pro-connect", uid=expected_user_info.sub
    ).extra_data == {
        "_oidc_id_token_context": {"aud": "", "iss": "", "sub": expected_user_info.sub},
        "access_token": "upstream-access-token",
        # `auth_time` and `last_login` are computed at different moments and may
        # straddle a second boundary.
        "auth_time": pytest.approx(int(user.last_login.timestamp()), abs=1),
        "email": expected_user_info.email,
        "email_verified": None,
        "given_name": expected_user_info.short_name,
        "id_token": "upstream-id-token",
        "refresh_token": "upstream-refresh-token",
        "roles": None,
        "siret": "1234567890123",
        "sub": expected_user_info.sub,
        "token_type": "Bearer",
        "usual_name": expected_user_usual_name,
    }


def test_oidc_auth_flow_existing_session_no_upstream_call(responses, settings, client):
    """
    Verify that Accounts does not contact the upstream OIDC provider when
    the user already has an active session.

    Scenario:
    1. A user is already authenticated (active session on Accounts).
    2. The product requests authorization from Accounts.
    3. Accounts directly grants the authorization code without going through the IdP.
    4. The product exchanges the code for tokens.

    Asserts that no HTTP call is made to the upstream OIDC provider.
    """
    SimpleApplicationFactory()

    # Create an existing user and log them in directly
    user = UserFactory()
    client.force_login(user)

    # ---- Step 1: The product sends the user to Accounts's authorization endpoint ----
    # The user is already logged in; Accounts must grant authorization directly
    oidc_provider_authorize_url = reverse(
        "oauth2_provider:authorize",
        query={
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid email",
        },
    )
    auth_response = client.get(oidc_provider_authorize_url, follow=True)

    # The redirect chain must point to the product, without going through the IdP
    assert auth_response.redirect_chain, "A redirect to the product is expected"
    final_url = auth_response.redirect_chain[-1][0]
    assert final_url.startswith(REDIRECT_URI), (
        f"The final redirect must point to the product, got: {final_url}"
    )

    # Extract the authorization code
    final_params = get_query_params(final_url)
    assert "code" in final_params, (
        "An authorization code must be present in the redirect to the product"
    )
    authorization_code = final_params["code"]

    # ---- Step 2: The product exchanges the code for tokens ----
    token_response = client.post(
        "/api/v1.0/o/token/",
        {
            "grant_type": "authorization_code",
            "code": authorization_code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    assert token_response.status_code == 200
    token_data = token_response.json()
    assert "access_token" in token_data
    assert "id_token" in token_data

    # No call to the upstream OIDC provider must have been made,
    # since the user already had an active session
    upstream_calls = [
        call
        for call in responses.calls
        if settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT in call.request.url
    ]
    assert len(upstream_calls) == 0, (
        "The upstream OIDC provider MUST NOT be contacted when the user already has "
        f"an active session. Detected calls: {[c.request.url for c in upstream_calls]}"
    )


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_existing_user_roles_updated(settings, client):
    """
    Verify that the roles of an existing user are updated and sent to PostHog
    when they sign in again with the upstream OIDC provider.

    Scenario:
    1. A user already signed in with the upstream OIDC provider, with the
       `agent_public` role.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts, now with no role.
    4. Accounts updates the stored roles and sends them to PostHog.

    Asserts that an empty roles array is stored and sent as an empty array, and that no
    account creation nor association event is sent.
    """
    settings.POSTHOG_KEY = {"id": "posthog-key", "host": "https://posthog.test"}
    sub = "test-user-sub-123"
    identity_provider = IdentityProviderUserFactory(
        id_key="sub", uid=sub, extra_data={"sub": sub, "roles": ["agent_public"]}
    )
    user = identity_provider.user

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    # ---- Step 2: The upstream OIDC provider calls back Accounts with no role ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": sub,
                "iss": "",
                "aud": "",
                "email": user.email,
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": user.email,
                "given_name": "Test",
                "usual_name": "User",
                "siret": "1234567890123",
                "roles": [],
            },
        ),
        mock.patch("posthog.capture") as posthog_capture_mock,
    ):
        client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # The stored roles are updated
    identity_provider.refresh_from_db()
    assert identity_provider.extra_data["roles"] == []

    # The events sent to PostHog
    person_properties = {
        "sub": str(user.sub),
        "email": user.email,
        "siret": ["1234567890123"],
    }
    common_properties = {
        "environment": settings.ENVIRONMENT,
        "release": settings.RELEASE,
    }
    assert posthog_capture_mock.call_args_list == [
        mock.call(
            "identity_provider:data",
            distinct_id=str(user.pk),
            properties={
                "backend": "pro-connect",
                "backend_sub": sub,
                "backend_roles": [],
                "backend_siret": "1234567890123",
                "mfa_required": False,
                "requested_acr": ["eidas1"],
                "acr": None,
                "amr": None,
                **common_properties,
            },
        ),
        mock.call(
            "django:user_logged_in",
            distinct_id=str(user.pk),
            properties={
                **person_properties,
                "$set": person_properties,
                **common_properties,
            },
        ),
    ]


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_roles_scope_not_requested(settings, client):
    """
    Verify that signing in still works when the `roles` scope is not requested.

    Scenario:
    1. A user already signed in with the upstream OIDC provider, with the
       `agent_public` role.
    2. Accounts redirects the user to the upstream OIDC provider without
       requesting the `roles` scope.
    3. The upstream OIDC provider calls back Accounts without any `roles` claim.
    4. Accounts stores no roles and sends no roles to PostHog.

    Asserts that the previously stored roles are replaced by `None`, and that
    PostHog receives `None` as roles.
    """
    settings.POSTHOG_KEY = {"id": "posthog-key", "host": "https://posthog.test"}
    settings.SOCIAL_AUTH_PRO_CONNECT_SCOPE = []
    sub = "test-user-sub-123"
    identity_provider = IdentityProviderUserFactory(
        id_key="sub", uid=sub, extra_data={"sub": sub, "roles": ["agent_public"]}
    )
    user = identity_provider.user

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)
    assert callback_params["scope"] == "openid email given_name usual_name siret"

    # ---- Step 2: The upstream OIDC provider calls back Accounts without roles ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": sub,
                "iss": "",
                "aud": "",
                "email": user.email,
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": user.email,
                "given_name": "Test",
                "usual_name": "User",
                "siret": "1234567890123",
            },
        ),
        mock.patch("posthog.capture") as posthog_capture_mock,
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    assert callback_response.status_code == 302
    assert client.session["_auth_user_id"] == str(user.pk)

    # The stored roles are replaced
    identity_provider.refresh_from_db()
    assert identity_provider.extra_data["roles"] is None

    # The events sent to PostHog
    person_properties = {
        "sub": str(user.sub),
        "email": user.email,
        "siret": ["1234567890123"],
    }
    common_properties = {
        "environment": settings.ENVIRONMENT,
        "release": settings.RELEASE,
    }
    assert posthog_capture_mock.call_args_list == [
        mock.call(
            "identity_provider:data",
            distinct_id=str(user.pk),
            properties={
                "backend": "pro-connect",
                "backend_sub": sub,
                "backend_roles": None,
                "backend_siret": "1234567890123",
                "mfa_required": False,
                "requested_acr": ["eidas1"],
                "acr": None,
                "amr": None,
                **common_properties,
            },
        ),
        mock.call(
            "django:user_logged_in",
            distinct_id=str(user.pk),
            properties={
                **person_properties,
                "$set": person_properties,
                **common_properties,
            },
        ),
    ]


@pytest.mark.parametrize(
    "product_scope, expected_userinfo",
    [
        (
            "openid proconnect",
            {"proconnect:roles": ["agent_public", "agent_public_etat"]},
        ),
        ("openid", {}),
    ],
)
@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_roles_forwarded_to_product(
    settings, client, product_scope, expected_userinfo
):
    """
    Verify the upstream roles reach the product only when it requests the
    `proconnect` scope.

    Scenario:
    1. The product redirects the user to Accounts's authorization endpoint,
       with or without the `proconnect` scope.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with roles.
    4. Accounts redirects the user to the product with an authorization code.
    5. The product exchanges this code for tokens from Accounts.
    6. The product calls Accounts's userinfo endpoint with the access token.

    Asserts that the userinfo contains the upstream roles as is in the
    `proconnect:roles` claim when the `proconnect` scope is requested, and no roles
    otherwise.
    """
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": "http://issuer.domain",
    }
    SimpleApplicationFactory()
    sub = "test-user-sub-123"

    # ---- Step 1: The product sends the user to Accounts's authorization endpoint ----
    oauth2_provider_authorize_url = reverse(
        "oauth2_provider:authorize",
        query={
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": product_scope,
        },
    )
    authorize_response = client.get(oauth2_provider_authorize_url)
    oidc_upstream_response = client.get(authorize_response.url, follow=False)
    upstream_authorize_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    # ---- Step 2: The upstream OIDC provider calls back Accounts with roles ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={"sub": sub, "iss": "", "aud": "", "email": "a@example.com"},
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": "a@example.com",
                "given_name": "Test",
                "usual_name": "User",
                "roles": ["agent_public", "agent_public_etat"],
            },
        ),
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": upstream_authorize_params["state"]},
            follow=True,
        )

    product_callback_url = callback_response.redirect_chain[-1][0]
    assert product_callback_url.startswith(REDIRECT_URI), (
        f"The final redirect must point to the product, got: {product_callback_url}"
    )
    product_callback_params = get_query_params(product_callback_url)
    assert "code" in product_callback_params, (
        "An authorization code must be returned to the product, "
        f"got: {product_callback_url}"
    )

    # ---- Step 3: The product exchanges the code for tokens ----
    token_response = client.post(
        reverse("oauth2_provider:token"),
        {
            "grant_type": "authorization_code",
            "code": product_callback_params["code"],
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    assert token_response.status_code == 200

    # ---- Step 4: The product calls the userinfo endpoint ----
    with freeze_time():
        userinfo_response = client.get(
            reverse("oauth2_provider:user-info"),
            headers={
                "Authorization": f"Bearer {token_response.json()['access_token']}"
            },
        )
        now = int(time.time())
    assert userinfo_response.status_code == 200

    user = User.objects.get()
    assert jwt.decode(
        userinfo_response.content, options={"verify_signature": False}
    ) == {
        "iss": "http://issuer.domain",
        "aud": CLIENT_ID,
        "iat": now,
        "sub": str(user.sub),
        **expected_userinfo,
    }


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_forwards_login_hint(responses, settings, client):
    """
    Verify the product's `login_hint` reaches the upstream OIDC provider.

    Scenario:
    1. The product redirects the user to Accounts's authorization endpoint with a `login_hint`.
    2. Accounts redirects the user to its login view, the `login_hint` nested in `next`.
    3. Accounts redirects the user to the upstream OIDC provider with the same `login_hint`.
    """
    # The flow stops before the upstream token endpoint is called.
    responses.assert_all_requests_are_fired = False
    SimpleApplicationFactory()

    oauth2_provider_authorize_url = reverse(
        "oauth2_provider:authorize",
        query={
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid email",
            "login_hint": "user@example.com",
        },
    )
    authentication_login_response = client.get(oauth2_provider_authorize_url)

    # check that the login_hint is not in the query params but in the next parameter (nested)
    assert "login_hint" not in get_query_params(authentication_login_response.url)
    assert "next" in get_query_params(authentication_login_response.url)
    assert "login_hint" in get_query_params(authentication_login_response.url)["next"]

    oidc_upstream_response = client.get(authentication_login_response.url)
    assert oidc_upstream_response.url.startswith(
        settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT
    )
    assert (
        get_query_params(oidc_upstream_response.url)["login_hint"] == "user@example.com"
    )


@pytest.mark.parametrize(
    "upstream_email, associated",
    [
        ("DISK@Example.com", True),
        ("dısk@example.com", False),
    ],
)
@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_existing_user_via_email(client, upstream_email, associated):
    """
    Verify how an upstream identity with an unknown sub is associated by email.

    Scenario:
    1. A user already signed in with the upstream OIDC provider.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with another sub and an email.
    4. Accounts associates the identity to the existing user, or creates a new one.
    """
    existing_user = IdentityProviderUserFactory(
        id_key="sub", uid="existing-sub", user__email="disk@example.com"
    ).user
    sub = "other-sub"

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    # ---- Step 2: The upstream OIDC provider calls back Accounts ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={"sub": sub, "iss": "", "aud": "", "email": upstream_email},
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": upstream_email,
                "given_name": "Test",
                "usual_name": "User",
            },
        ),
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    assert callback_response.status_code == 302
    user = User.objects.get(
        identity_providers__provider="pro-connect", identity_providers__uid=sub
    )
    assert client.session["_auth_user_id"] == str(user.pk)
    if associated:
        assert user == existing_user
        assert User.objects.count() == 1
        assert existing_user.identity_providers.count() == 2
    else:
        assert user != existing_user
        assert user.email == upstream_email
        assert list(existing_user.identity_providers.values_list("uid", flat=True)) == [
            "existing-sub"
        ]


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_imported_user_first_login(client):
    """
    Verify the first login of a user imported from a product.

    Scenario:
    1. A product imported a user known by its upstream sub, with a former email.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with this sub and another email.
    4. Accounts logs the imported user in and updates its email and identity.
    """
    accounts_sub = match_or_create_product_users(
        {"imported-sub": "former@example.com"}
    )["imported-sub"].accounts_sub

    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": "imported-sub",
                "iss": "",
                "aud": "",
                "email": "current@example.com",
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": "imported-sub",
                "email": "current@example.com",
                "given_name": "Test",
                "usual_name": "User",
                "siret": "12345678900011",
            },
        ),
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    assert callback_response.status_code == 302
    user = User.objects.get()
    assert client.session["_auth_user_id"] == str(user.pk)
    assert user.sub == accounts_sub
    assert user.email == "current@example.com"
    assert user.source == UserSource.IMPORT
    identity = user.identity_providers.get()
    assert identity.uid == "imported-sub"
    assert identity.extra_data["siret"] == "12345678900011"


@pytest.mark.parametrize(
    "mfa_required, token_acr, signed_in",
    [
        (True, "eidas0-mfa", True),
        (True, "eidas1-mfa", True),
        (True, "eidas2", True),
        (True, "eidas3", True),
        (True, None, False),
        (True, "", False),
        (True, "eidas1", False),
        (True, "eidas1-mfa eidas2", False),
        (False, "eidas1", True),
    ],
)
@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_mfa_acr(settings, client, mfa_required, token_acr, signed_in):
    """
    Verify Accounts only signs in an MFA `acr` when MFA is required.

    Scenario:
    1. Accounts redirects the user to the upstream OIDC provider, asking for an `acr`.
    2. The upstream OIDC provider calls back Accounts with an ID token `acr`.
    3. Accounts signs the user in only when that `acr` is one of the requested MFA values.
    """
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED = mfa_required
    settings.SOCIAL_AUTH_LOGIN_ERROR_URL = "http://frontend.test/login-error/"
    acr_values = (
        ["eidas0-mfa", "eidas1-mfa", "eidas2", "eidas3"] if mfa_required else ["eidas1"]
    )
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_ACR_VALUES = " ".join(acr_values)
    settings.SOCIAL_AUTH_PRO_CONNECT_ACR_VALUES = " ".join(acr_values)

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)
    assert callback_params["acr_values"] == " ".join(acr_values)
    assert json.loads(callback_params["claims"]) == {
        "id_token": {
            "amr": {"essential": True},
            "acr": {"essential": mfa_required, "values": acr_values},
        }
    }

    # ---- Step 2: The upstream OIDC provider calls back Accounts ----
    # Only the signature check is mocked: the claims, `acr` included, are validated.
    sub = "mfa-user-sub"
    now = int(time.time())
    id_token = {
        "iss": settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT,
        "sub": sub,
        "aud": settings.SOCIAL_AUTH_PRO_CONNECT_KEY,
        "exp": now + 60,
        "iat": now,
        "nonce": callback_params["nonce"],
        "amr": ["pwd", "mfa"],
    }
    if token_acr is not None:
        id_token["acr"] = token_acr
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.decode_and_validate_id_token",
            return_value=id_token,
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": "mfa-user@example.com",
                "given_name": "Test",
                "usual_name": "User",
            },
        ),
    ):
        callback_response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # ---- Step 3: Accounts signs the user in, or redirects to the error page ----
    if signed_in:
        assertRedirects(
            callback_response,
            settings.LOGIN_REDIRECT_URL,
            fetch_redirect_response=False,
        )
        assert client.session[auth.SESSION_KEY] == str(User.objects.get().pk)
    else:
        assertRedirects(
            callback_response,
            settings.SOCIAL_AUTH_LOGIN_ERROR_URL,
            fetch_redirect_response=False,
        )
        assert auth.SESSION_KEY not in client.session
        assert not User.objects.exists()

    # ---- Step 4: Accounts stores the sign-in ----
    sign_in = SignIn.objects.get()
    assert sign_in.user == User.objects.first()
    assert sign_in.uid == sub
    assert sign_in.requested_acr == acr_values
    assert sign_in.acr == (token_acr or "")
    assert sign_in.amr == ["pwd", "mfa"]
    if signed_in:
        assert sign_in.status == SignInStatus.SUCCESS
        assert sign_in.reason == ""
    else:
        assert sign_in.status == SignInStatus.FAILURE
        assert sign_in.reason == (
            f"ACR not allowed: {token_acr!r}, expected one of {acr_values!r}"
        )


@pytest.mark.parametrize(
    "mfa_required, token_claims, existing_identity, expected_event, expected_properties",
    [
        pytest.param(
            False,
            {"acr": "eidas1", "amr": ["pwd"]},
            False,
            "identity_provider:data",
            {"acr": "eidas1", "amr": ["pwd"]},
            id="success_without_mfa",
        ),
        pytest.param(
            True,
            {"acr": "eidas2", "amr": ["pwd", "mfa"]},
            False,
            "identity_provider:data",
            {"acr": "eidas2", "amr": ["pwd", "mfa"]},
            id="success_with_mfa",
        ),
        pytest.param(
            False,
            {},
            False,
            "identity_provider:data",
            {"acr": None, "amr": None},
            id="success_without_acr_nor_amr",
        ),
        pytest.param(
            True,
            {"acr": "eidas1", "amr": ["pwd"]},
            False,
            "auth:log-in-failed",
            {"acr": "eidas1", "amr": ["pwd"]},
            id="acr_not_allowed_new_identity",
        ),
        pytest.param(
            True,
            {"acr": "eidas1", "amr": ["pwd"]},
            True,
            "auth:log-in-failed",
            {"acr": "eidas1", "amr": ["pwd"]},
            id="acr_not_allowed_existing_identity",
        ),
        pytest.param(
            True,
            {"amr": ["pwd"]},
            False,
            "auth:log-in-failed",
            {"acr": "missing", "amr": ["pwd"]},
            id="acr_missing",
        ),
    ],
)
@pytest.mark.usefixtures("upstream_oidc_mocks")
# pylint: disable=too-many-arguments,too-many-positional-arguments
def test_oidc_auth_flow_posthog_acr_amr(  # noqa: PLR0913, PLR0917
    settings,
    client,
    mfa_required,
    token_claims,
    existing_identity,
    expected_event,
    expected_properties,
):
    """
    Verify the ACR and AMR of a sign-in are sent to PostHog.

    Scenario:
    1. Accounts redirects the user to the upstream OIDC provider, asking for
       `eidas1`, or `eidas2 eidas3` when MFA is required.
    2. The upstream OIDC provider calls back Accounts with an ID token holding
       the `acr` and `amr` of the scenario.
    3. Accounts signs the user in, or refuses an `acr` which is not an MFA one.

    Asserts that PostHog receives a single event, `identity_provider:data` on
    success or `auth:log-in-failed` on failure, but not the other one. The
    event holds whether MFA was required, the requested ACR, and the returned
    `acr` and `amr`: `None` when absent on success, `"missing"` for an absent
    `acr` on failure. A failed sign-in is sent on the user when Accounts knows
    the ProConnect identity, personless otherwise.
    """
    settings.POSTHOG_KEY = {"id": "posthog-key", "host": "https://posthog.test"}
    settings.SOCIAL_AUTH_LOGIN_ERROR_URL = "http://frontend.test/login-error/"
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED = mfa_required
    settings.SOCIAL_AUTH_PRO_CONNECT_MFA_ACR_VALUES = "eidas2 eidas3"
    sub = "posthog-user-sub"
    identity_provider = (
        IdentityProviderUserFactory(id_key="sub", uid=sub)
        if existing_identity
        else None
    )

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    # ---- Step 2: The upstream OIDC provider calls back Accounts ----
    # Only the signature check is mocked: the claims, `acr` included, are validated.
    now = int(time.time())
    id_token = {
        "iss": settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT,
        "sub": sub,
        "aud": settings.SOCIAL_AUTH_PRO_CONNECT_KEY,
        "exp": now + 60,
        "iat": now,
        "nonce": callback_params["nonce"],
        **token_claims,
    }
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.decode_and_validate_id_token",
            return_value=id_token,
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={"sub": sub, "email": "user@example.com"},
        ),
        mock.patch("posthog.capture") as posthog_capture_mock,
    ):
        client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # ---- Step 3: PostHog receives the sign-in event ----
    events = {call.args[0]: call.kwargs for call in posthog_capture_mock.call_args_list}
    unexpected_event = (
        "auth:log-in-failed"
        if expected_event == "identity_provider:data"
        else "identity_provider:data"
    )
    assert unexpected_event not in events

    if expected_event == "identity_provider:data":
        expected_distinct_id = str(User.objects.get().pk)
    elif existing_identity:
        expected_distinct_id = str(identity_provider.user.pk)
    else:
        expected_distinct_id = None
    assert events[expected_event]["distinct_id"] == expected_distinct_id

    properties = events[expected_event]["properties"]
    assert {
        key: properties[key] for key in ("mfa_required", "requested_acr", "acr", "amr")
    } == {
        "mfa_required": mfa_required,
        "requested_acr": ["eidas2", "eidas3"] if mfa_required else ["eidas1"],
        **expected_properties,
    }


@pytest.mark.parametrize(
    "identity_of, email_of",
    [
        pytest.param("jane", "john", id="email_of_another_user"),
        pytest.param("jane", "inactive", id="email_of_inactive_user"),
        pytest.param(None, "inactive", id="unknown_identity_email_of_inactive_user"),
    ],
)
@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_oidc_auth_flow_email_of_another_user(settings, client, identity_of, email_of):
    """
    Verify Accounts refuses a sign-in whose email belongs to another user.

    Scenario:
    1. Jane already signed in with the upstream OIDC provider, or the identity is
       unknown.
    2. Accounts redirects the user to the upstream OIDC provider.
    3. The upstream OIDC provider calls back Accounts with the email of another
       user. `user_details` would try to update jane's email to it, and for an
       unknown identity, ignored by `associate_by_email` as the other user is
       inactive, `create_user` would try to create a user with it: both would fail
       with a 500 error on the email uniqueness.
    4. Accounts redirects to the error page instead, changes no user, and stores
       the failed sign-in of the identity's user, with the email and the pk of the
       other user in its reason. The error page gets an error code and the pk of
       the failed sign-in.
    """
    settings.SOCIAL_AUTH_LOGIN_ERROR_URL = "http://frontend.test/login-error/"

    # Initialize existing users
    users = {
        "jane": UserFactory(email="jane@example.com"),
        "john": UserFactory(email="john@example.com"),
        "inactive": UserFactory(email="inactive@example.com", is_active=False),
    }

    sub = "upstream-sub"
    user = users.get(identity_of)
    if user is not None:
        # A known identity: `social_user` finds its user by this sub
        IdentityProviderUserFactory(id_key="sub", uid=sub, user=user)
    other_user = users[email_of]

    # ---- Step 1: Accounts redirects the user to the upstream OIDC provider ----
    oidc_upstream_response = client.get(reverse("authentication:login"), follow=False)
    callback_params = QueryDict(urlparse(oidc_upstream_response.url).query)

    # ---- Step 2: The upstream OIDC provider returns the other user's email ----
    with (
        mock.patch(
            "social_core.backends.open_id_connect.OpenIdConnectAuth.validate_and_return_id_token",
            return_value={
                "sub": sub,
                "iss": "",
                "aud": "",
                "email": other_user.email,
            },
        ),
        mock.patch(
            "authentication.backends.ProConnect.user_data",
            return_value={
                "sub": sub,
                "email": other_user.email,
                "given_name": "Test",
                "usual_name": "User",
            },
        ),
    ):
        response = client.get(
            reverse(
                "authentication:social:complete", kwargs={"backend": "pro-connect"}
            ),
            {"code": "upstream-auth-code", "state": callback_params["state"]},
            follow=False,
        )

    # ---- Step 3: Accounts refuses the sign-in ----
    assert auth.SESSION_KEY not in client.session

    # No user is created or changed: each user keeps its email
    assert dict(User.objects.values_list("pk", "email")) == {
        existing_user.pk: existing_user.email for existing_user in users.values()
    }

    # The failed sign-in is stored, with the email and the pk of the other user
    sign_in = SignIn.objects.get()
    assert sign_in.user == user
    assert sign_in.uid == sub
    assert sign_in.status == SignInStatus.FAILURE
    assert sign_in.reason == (
        "The email returned by the identity provider belongs to another user: "
        f"{other_user.pk} ({other_user.email})"
    )

    # The error page gets the error code and the pk of the failed sign-in
    assertRedirects(
        response,
        f"{settings.SOCIAL_AUTH_LOGIN_ERROR_URL}"
        f"?error=email_already_used&reference={sign_in.pk}",
        fetch_redirect_response=False,
    )

    # The user's message does not expose the other user's pk
    assert [
        message.message for message in messages.get_messages(response.wsgi_request)
    ] == ["This email address is already used by another account."]
