"""Tests for OAuth2/OIDC routes exposed under ``/api/<version>/o/``."""

import base64
import json
import logging
import time
import uuid
from datetime import timedelta
from urllib.parse import urljoin

from django.contrib import auth
from django.test import Client
from django.urls import reverse
from django.utils import timezone

import pytest
import requests
from freezegun import freeze_time
from jwcrypto import jwk, jwt
from oauth2_provider.models import AccessToken, Grant, RefreshToken
from oauth2_provider.settings import oauth2_settings
from pytest_django.asserts import assertRedirects  # pylint: disable=no-name-in-module

from core.factories import UserFactory
from core.utils.state import get_state
from core.utils.urls import get_query_params

from authentication.backends import ProConnect
from authentication.factories import IdentityProviderUserFactory
from oidc_provider.factories import (
    CLIENT_SECRET,
    REDIRECT_URI,
    ApplicationPolicyFactory,
    SimpleApplicationFactory,
)


def _build_basic_auth_headers(application):
    """Return HTTP Basic Auth headers for the OAuth2 client."""
    credentials = f"{application.client_id}:{CLIENT_SECRET}".encode()
    encoded_credentials = base64.b64encode(credentials).decode()
    return {"HTTP_AUTHORIZATION": f"Basic {encoded_credentials}"}


def _build_authorize_params(application, **overrides):
    """Return a default authorization request payload."""
    params = {
        "response_type": "code",
        "client_id": application.client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": "openid email",
        "state": "test-state",
    }
    if oauth2_settings.PKCE_REQUIRED:
        params.update(
            {
                "code_challenge_method": "S256",
                "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            }
        )
    params.update(overrides)
    return params


def _authorize(client, application, user, **overrides):
    """Perform an authorization request for a logged-in user."""
    client.force_login(user)
    return client.get(
        reverse("oauth2_provider:authorize"),
        _build_authorize_params(application, **overrides),
    )


def _get_authorization_code(client, application, user, **overrides):
    """Issue an authorization code and return it."""
    response = _authorize(client, application, user, **overrides)

    assert response.status_code == 302
    assert response["Location"].startswith(REDIRECT_URI)

    return get_query_params(response.url)["code"]


def _exchange_code(client, application, code, **overrides):
    """Exchange an authorization code for tokens."""
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": application.client_id,
        "client_secret": CLIENT_SECRET,
    }
    if oauth2_settings.PKCE_REQUIRED:
        payload["code_verifier"] = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    payload.update(overrides)
    return client.post(reverse("oauth2_provider:token"), payload)


def _issue_tokens(client, application, user, **overrides):
    """Go through the authorization code flow and return the token response payload."""
    code = _get_authorization_code(client, application, user, **overrides)
    response = _exchange_code(client, application, code)

    assert response.status_code == 200
    return response.json()


def test_authorize_redirects_anonymous_user_to_login(client):
    """Anonymous users should be redirected to the login flow."""
    application = SimpleApplicationFactory()
    response = client.get(
        "/api/v1.0/o/authorize/",
        _build_authorize_params(application),
    )

    assert response.status_code == 302
    assert (
        "/api/v1.0/login/" in response["Location"]
        or "/api/v1.0/oidc/authenticate/" in response["Location"]
    )


def test_authorize_with_prompt_none_redirects_with_login_required_error(
    client,
):
    """An anonymous silent authorization request should redirect with ``login_required``."""
    application = SimpleApplicationFactory()
    response = client.get(
        "/api/v1.0/o/authorize/",
        _build_authorize_params(application, prompt="none", state="silent-state"),
    )

    assert response.status_code == 302
    assert response["Location"].startswith(REDIRECT_URI)

    params = get_query_params(response.url)
    assert params["error"] == "login_required"
    assert params["state"] == "silent-state"


def test_authorize_returns_authorization_code_for_authenticated_user(
    client,
):
    """A logged-in user should receive an authorization code and the original state."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    response = _authorize(client, application, user, state="roundtrip-state")

    assert response.status_code == 302
    assert response["Location"].startswith(REDIRECT_URI)

    params = get_query_params(response.url)
    assert params["state"] == "roundtrip-state"
    assert Grant.objects.filter(
        code=params["code"], application=application, user=user
    ).exists()


@pytest.mark.parametrize(
    "iss_endpoint, expected_issuer",
    [
        (None, "http://testserver/api/v1.0/o"),
        ("http://issuer.domain/api/v1.0/o", "http://issuer.domain/api/v1.0/o"),
    ],
)
def test_authorize_redirect_iss_matches_discovery_issuer(
    settings, client, iss_endpoint, expected_issuer
):
    """The RFC 9207 ``iss`` response parameter must equal the discovery ``issuer``."""
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": iss_endpoint,
    }
    discovery = client.get("/api/v1.0/o/.well-known/openid-configuration").json()
    assert discovery["issuer"] == expected_issuer

    application = SimpleApplicationFactory()
    user = UserFactory()
    response = _authorize(client, application, user)

    assert response.status_code == 302
    assert get_query_params(response.url)["iss"] == expected_issuer


@pytest.mark.parametrize("iss_endpoint", [None, "http://issuer.domain/api/v1.0/o"])
def test_oauth_server_metadata_issuer_matches_discovery_issuer(
    settings, client, iss_endpoint
):
    """The RFC 8414 metadata ``issuer`` must equal the OIDC discovery ``issuer``."""
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": iss_endpoint,
    }
    discovery = client.get("/api/v1.0/o/.well-known/openid-configuration").json()
    response = client.get("/api/v1.0/o/.well-known/oauth-authorization-server")

    assert response.status_code == 200
    assert response.json()["issuer"] == discovery["issuer"]


@pytest.mark.parametrize("iss_endpoint", [None, "http://issuer.domain/api/v1.0/o"])
def test_userinfo_returns_a_signed_jwt(settings, client, iss_endpoint):
    """The UserInfo response must be a JWT signed with the published keys."""
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": iss_endpoint,
    }
    discovery = client.get("/api/v1.0/o/.well-known/openid-configuration").json()
    jwks = jwk.JWKSet.from_json(client.get(discovery["jwks_uri"]).content)

    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)

    with freeze_time():
        response = client.get(
            discovery["userinfo_endpoint"],
            HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}",
        )
        now = int(time.time())

    assert response.status_code == 200
    assert response["Content-Type"] == "application/jwt"

    userinfo = jwt.JWT(jwt=response.content.decode(), key=jwks)
    header = json.loads(userinfo.header)
    assert header["alg"] == "RS256"
    assert header["kid"] == application.jwk_key.thumbprint()

    claims = json.loads(userinfo.claims)
    assert claims == {
        "iat": now,
        "iss": discovery["issuer"],
        "aud": application.client_id,
        "sub": user.sub,
        "email": user.email,
        "email_verified": False,
    }


def test_userinfo_returns_proconnect_roles_with_proconnect_scope(client):
    """The UserInfo JWT must contain the ProConnect roles with the `proconnect` scope."""
    discovery = client.get("/api/v1.0/o/.well-known/openid-configuration").json()
    jwks = jwk.JWKSet.from_json(client.get(discovery["jwks_uri"]).content)

    application = SimpleApplicationFactory()
    user = UserFactory()
    IdentityProviderUserFactory(user=user, extra_data={"roles": ["agent_public"]})
    tokens = _issue_tokens(client, application, user, scope="openid email proconnect")

    with freeze_time():
        response = client.get(
            discovery["userinfo_endpoint"],
            HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}",
        )
        now = int(time.time())

    assert response.status_code == 200

    claims = json.loads(jwt.JWT(jwt=response.content.decode(), key=jwks).claims)
    assert claims == {
        "iat": now,
        "iss": discovery["issuer"],
        "aud": application.client_id,
        "sub": user.sub,
        "email": user.email,
        "email_verified": False,
        "proconnect:roles": ["agent_public"],
    }


def test_authorize_rejects_unknown_client_id(client):
    """An authorization request for an unknown client must fail early."""
    user = UserFactory()
    client.force_login(user)

    response = client.get(
        "/api/v1.0/o/authorize/",
        {
            "response_type": "code",
            "client_id": "missing-client",
            "redirect_uri": REDIRECT_URI,
            "scope": "openid email",
        },
    )

    assert response.status_code == 400
    assert not response.has_header("Location")


def test_authorize_rejects_non_registered_redirect_uri(client):
    """The client must not be able to use a redirect URI that is not registered."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    response = _authorize(
        client,
        application,
        user,
        redirect_uri="https://attacker.example.test/callback",
    )

    assert response.status_code == 400
    assert not response.has_header("Location")


def test_token_exchanges_authorization_code_for_tokens(client):
    """A valid authorization code exchange should issue the expected tokens."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    code = _get_authorization_code(client, application, user)

    response = _exchange_code(client, application, code)

    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "Bearer"
    assert payload["scope"] == "openid email"
    assert "access_token" in payload
    assert "refresh_token" in payload
    assert "id_token" in payload


def test_token_rejects_reused_authorization_code(client):
    """Authorization codes are single-use and must be rejected once consumed."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    code = _get_authorization_code(client, application, user)

    first_response = _exchange_code(client, application, code)
    second_response = _exchange_code(client, application, code)

    assert first_response.status_code == 200
    assert second_response.status_code == 400
    assert second_response.json()["error"] == "invalid_grant"


def test_token_rejects_invalid_client_secret(client):
    """A confidential client must authenticate with the correct secret."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    code = _get_authorization_code(client, application, user)

    response = _exchange_code(
        client,
        application,
        code,
        client_secret="wrong-secret",
    )

    assert response.status_code == 401
    assert response.json()["error"] == "invalid_client"


def test_token_rejects_mismatched_redirect_uri(client):
    """The redirect URI used at token exchange must match the authorization request."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    code = _get_authorization_code(client, application, user)

    response = _exchange_code(
        client,
        application,
        code,
        redirect_uri="https://other.example.test/callback",
    )

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


def test_token_rejects_unsupported_grant_type(client):
    """Unsupported grant types should return the RFC-compliant error."""
    application = SimpleApplicationFactory()
    response = client.post(
        "/api/v1.0/o/token/",
        {
            "grant_type": "implicit",
            "client_id": application.client_id,
            "client_secret": CLIENT_SECRET,
        },
    )

    assert response.status_code == 400
    assert response.json()["error"] == "unsupported_grant_type"


@pytest.mark.parametrize("http_method", ["get", "post"])
def test_logout_redirects_with_supported_query_parameters_when_prompting(
    client, http_method
):
    """A required confirmation should be relayed.

    Trigger the prompt by connecting a user different from the token's one.
    """
    application = SimpleApplicationFactory()
    id_token = _issue_tokens(client, application, UserFactory())["id_token"]
    client.force_login(
        UserFactory()
    )  # Log a different user than the one we issue token for
    post_logout_redirect_uri = application.post_logout_redirect_uris.split()[0]

    response = getattr(client, http_method)(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": id_token,
            "client_id": application.client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
            "state": "logout-state",
        },
    )

    assert response.status_code == 302, response.content
    assert response.url.startswith(
        urljoin("http://testserver", reverse("authentication:logout"))
    )
    query_params = get_query_params(response.url)
    assert set(query_params.keys()) == {"prompt", "state"}
    assert query_params["prompt"] == "consent"
    assert query_params["state"] != "logout-state"
    assert auth.SESSION_KEY in client.session  # User should still be logged in
    assert get_state(client.session, query_params["state"]) == {
        "post_logout_redirect_uri": post_logout_redirect_uri + "?state=logout-state"
    }


@pytest.mark.parametrize("authenticated", [False, True])
@pytest.mark.parametrize("http_method", ["get", "post"])
def test_logout_redirects_to_prompt_on_unknown_id_token(
    client, authenticated, http_method
):
    """Prompt the user when receiving an unknown (AKA invalid) id_token."""
    if authenticated:
        client.force_login(UserFactory())
    application = SimpleApplicationFactory()
    post_logout_redirect_uri = application.post_logout_redirect_uris.split()[0]

    response = getattr(client, http_method)(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": "whatever",
            "post_logout_redirect_uri": post_logout_redirect_uri,
            "state": "logout-state",
        },
    )

    assert response.status_code == 302, response.content
    assert response.url.startswith(
        urljoin("http://testserver", reverse("authentication:logout"))
    )
    query_params = get_query_params(response.url)
    assert set(query_params.keys()) == {"prompt", "state"}
    assert query_params["prompt"] == "consent"
    assert query_params["state"] != "logout-state"
    assert get_state(client.session, query_params["state"]) == {
        "post_logout_redirect_uri": f"{post_logout_redirect_uri}?state=logout-state",
    }


@pytest.mark.parametrize("authenticated", [False, True])
@pytest.mark.parametrize("http_method", ["get", "post"])
def test_logout_ignore_unknown_post_logout_redirect_uri_on_unknown_id_token(
    client, authenticated, http_method
):
    """Ignore the `post_logout_redirect_uri` parameter when it doesn't match a known one."""
    if authenticated:
        client.force_login(UserFactory())
    application = SimpleApplicationFactory()
    post_logout_redirect_uri = application.post_logout_redirect_uris.split()[0]

    response = getattr(client, http_method)(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": "whatever",
            "post_logout_redirect_uri": post_logout_redirect_uri + "/extra",
        },
    )

    assert response.status_code == 302, response.content
    assert response.url.startswith(
        urljoin("http://testserver", reverse("authentication:logout"))
    )
    query_params = get_query_params(response.url)
    assert set(query_params.keys()) == {"prompt", "state"}
    assert query_params["prompt"] == "consent"
    assert query_params["state"] != "logout-state"
    assert get_state(client.session, query_params["state"]) == {}


@pytest.mark.parametrize("http_method", ["get", "post"])
def test_logout_skips_prompt_for_matching_id_token(client, http_method):
    """A matching ID token should keep the toolkit's prompt-free behavior."""
    application = SimpleApplicationFactory()
    id_token = _issue_tokens(client, application, UserFactory())["id_token"]
    post_logout_redirect_uri = application.post_logout_redirect_uris.split()[0]

    response = getattr(client, http_method)(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": id_token,
            "client_id": application.client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
            "state": "logout-state",
        },
    )

    assert response.status_code == 302
    assert response.url.startswith(
        urljoin("http://testserver", reverse("authentication:logout"))
    )
    query_params = get_query_params(response.url)
    assert set(query_params.keys()) == {"prompt", "state"}
    assert query_params["prompt"] == "none"
    assert query_params["state"] != "logout-state"
    assert auth.SESSION_KEY in client.session  # User should still be logged in
    assert get_state(client.session, query_params["state"]) == {
        "post_logout_redirect_uri": post_logout_redirect_uri + "?state=logout-state"
    }


@pytest.mark.parametrize("http_method", ["get", "post"])
def test_logout_redirect_early_when_assumed_already_logged_out(client, http_method):
    """Already logged-out users should directly be redirected to ``post_logout_redirect_uri``."""
    application = SimpleApplicationFactory()
    id_token = _issue_tokens(client, application, UserFactory())["id_token"]
    post_logout_redirect_uri = application.post_logout_redirect_uris.split()[0]

    client.logout()
    response = getattr(client, http_method)(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": id_token,
            "client_id": application.client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
            "state": "logout-state",
        },
    )
    assertRedirects(
        response,
        post_logout_redirect_uri + "?state=logout-state",
        fetch_redirect_response=False,
    )


def test_logout_is_csrf_exempt():
    """CSRF shouldn't be enforced for POST request"""
    client = Client(enforce_csrf_checks=True)
    application = SimpleApplicationFactory()

    response = client.post(
        reverse("oauth2_provider:rp-initiated-logout"),
        {
            "id_token_hint": _issue_tokens(client, application, UserFactory())[
                "id_token"
            ],
            "client_id": application.client_id,
            "post_logout_redirect_uri": application.post_logout_redirect_uris.split()[
                0
            ],
            "state": "logout-state",
        },
    )
    assert response.status_code == 302, response.content


def test_revoke_token_revokes_access_tokens(client):
    """Revoking an access token should delete it from the persistence layer."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)
    access_token = tokens["access_token"]

    response = client.post(
        "/api/v1.0/o/revoke_token/",
        {"token": access_token, "token_type_hint": "access_token"},
        **_build_basic_auth_headers(application),
    )

    assert response.status_code == 200
    assert not AccessToken.objects.filter(token=access_token).exists()


def test_revoke_token_revokes_refresh_tokens_and_linked_access_token(
    client,
):
    """Revoking a refresh token should also revoke the access token it issued."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)
    access_token = tokens["access_token"]
    refresh_token = tokens["refresh_token"]

    response = client.post(
        "/api/v1.0/o/revoke_token/",
        {"token": refresh_token, "token_type_hint": "refresh_token"},
        **_build_basic_auth_headers(application),
    )

    assert response.status_code == 200
    assert not AccessToken.objects.filter(token=access_token).exists()
    assert RefreshToken.objects.get(token=refresh_token).revoked is not None


def test_revoke_token_is_idempotent_for_unknown_tokens(client):
    """Revoking an unknown token should still succeed to avoid leaking token validity."""
    application = SimpleApplicationFactory()
    response = client.post(
        "/api/v1.0/o/revoke_token/",
        {"token": "missing-token", "token_type_hint": "access_token"},
        **_build_basic_auth_headers(application),
    )

    assert response.status_code == 200
    assert response.content == b""


def test_revoke_token_rejects_unauthenticated_clients(client):
    """The revocation endpoint must reject requests without client authentication."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)

    response = client.post(
        "/api/v1.0/o/revoke_token/",
        {"token": tokens["access_token"], "token_type_hint": "access_token"},
    )

    assert response.status_code == 401
    assert response.json()["error"] == "invalid_client"


@pytest.mark.parametrize(
    "token_type,token_model",
    [
        pytest.param("access_token", AccessToken, id="access_token"),
        pytest.param("refresh_token", RefreshToken, id="refresh_token"),
    ],
)
def test_introspect_returns_active_metadata_for_valid_token(
    settings, client, token_type, token_model
):
    """A valid access token should be reported as active with its metadata."""
    settings.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"] = "http://issuer.domain"
    # `settings.OAUTH2_PROVIDER` are copied (then cached) into the
    # `oauth2_settings` object, so we need to manually "reload" it as
    # the setting_changed` signal is not triggered in this situation.
    oauth2_settings.reload()
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)
    token = token_model.objects.get(token=tokens[token_type])

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": token.token},
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    expected = {
        "active": True,
        "scope": "openid email",
        "client_id": application.client_id,
        "username": user.get_username(),
        "iat": int(token.created.timestamp()),
        "sub": user.sub,
        "sub_issuer": settings.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"],
        "aud": application.client_id,
        "iss": settings.OAUTH2_PROVIDER["OIDC_ISS_ENDPOINT"],
    }
    if token_type == "access_token":
        expected["exp"] = int(token.expires.timestamp())
    assert response.json() == expected


def test_introspect_returns_inactive_for_unknown_token(settings, client):
    """Unknown tokens should be reported as inactive."""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = []
    application = SimpleApplicationFactory()

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": uuid.uuid4()},
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {"active": False}


@pytest.mark.parametrize("token_type", ["access_token", "refresh_token"])
def test_introspect_returns_inactive_for_unknown_token_type_hint(client, token_type):
    """Unknown token type hint should be reported as inactive."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": tokens[token_type], "token_type_hint": "do_not_exists"},
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {"active": False}


@pytest.mark.parametrize(
    "token_type,token_model",
    [
        pytest.param("access_token", AccessToken, id="access_token"),
        pytest.param("refresh_token", RefreshToken, id="refresh_token"),
    ],
)
def test_introspect_returns_inactive_for_revoked_token(
    settings, client, token_type, token_model
):
    """A revoked token should no longer be reported as active."""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = []
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)
    token = token_model.objects.get(token=tokens[token_type])
    token.revoke()

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": token.token},
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {"active": False}


@pytest.mark.parametrize("token_type", ["access_token", "refresh_token"])
def test_introspect_rejects_unauthenticated_clients(client, token_type):
    """The introspection endpoint must reject requests without client authentication."""
    application = SimpleApplicationFactory()
    user = UserFactory()
    tokens = _issue_tokens(client, application, user)

    response = client.post("/api/v1.0/o/introspect/", {"token": tokens[token_type]})
    assert (
        response.status_code == 403
    )  # Per the RFC6750 section 3.1 it should be a 401...


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback(responses, settings, client):
    """When configured the introspect endpoint should rewrite the PSA backend response"""
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": "http://issuer.domain",
    }
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK_PASSTHROUGH_SCOPES = [
        "keep_it",
        "keep_it_too",
    ]

    application = SimpleApplicationFactory()
    ApplicationPolicyFactory(application=application, rewrite_sub=True)
    idp_user = IdentityProviderUserFactory(provider=ProConnect.name)
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        json={
            "active": True,
            "sub": idp_user.uid,
            "scope": "removed keep_it also_removed keep_it_too",
            "client_id": "the-client-id",
            "aud": "the-audience",
        },
    )

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": str(uuid.uuid4())},  # Unknown token
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {
        "active": True,
        "sub": idp_user.user.sub,
        "sub_issuer": "http://issuer.domain",
        "scope": "keep_it keep_it_too",
        "client_id": "the-client-id",
        "aud": "the-audience",
    }


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback_without_policy(responses, settings, client):
    """Without policy, the backend's sub is forwarded as is, even for a known user"""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]

    application = SimpleApplicationFactory()
    idp_user = IdentityProviderUserFactory(provider=ProConnect.name)
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        json={"active": True, "sub": idp_user.uid},
    )

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": str(uuid.uuid4())},  # Unknown token
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {
        "active": True,
        "sub": idp_user.uid,
        "sub_issuer": settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT,
    }


@pytest.mark.usefixtures("upstream_oidc_mocks")
@pytest.mark.parametrize("rewrite_sub", [True, False])
def test_introspect_psa_backend_fallback_with_a_bearer_token(
    responses, settings, client, rewrite_sub
):
    """An application calling with a Bearer token gets the sub its policy asks for.

    The application and its policy are found from the Bearer token.
    """
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]

    application = SimpleApplicationFactory()
    ApplicationPolicyFactory(application=application, rewrite_sub=rewrite_sub)
    access_token = AccessToken.objects.create(
        user=UserFactory(),
        application=application,
        token=str(uuid.uuid4()),
        scope="introspection",
        expires=timezone.now() + timedelta(hours=1),
    )
    idp_user = IdentityProviderUserFactory(provider=ProConnect.name)
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        json={"active": True, "sub": idp_user.uid},
    )

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": str(uuid.uuid4())},  # Unknown token
        HTTP_AUTHORIZATION=f"Bearer {access_token.token}",
    )
    assert response.status_code == 200
    assert response.json()["sub"] == (
        idp_user.user.sub if rewrite_sub else idp_user.uid
    )


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback_when_the_sub_is_unknown(
    responses, settings, client, caplog
):
    """When no user matches the fallback's sub, it is forwarded as is"""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]

    application = SimpleApplicationFactory()
    ApplicationPolicyFactory(application=application, rewrite_sub=True)
    upstream_sub = str(uuid.uuid4())
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        json={
            "active": True,
            "sub": upstream_sub,
            "client_id": "the-upstream-client-id",
        },
    )

    with caplog.at_level(logging.WARNING, logger="oidc_provider.views"):
        response = client.post(
            "/api/v1.0/o/introspect/",
            {"token": str(uuid.uuid4())},  # Unknown token
            **_build_basic_auth_headers(application),
        )
    assert response.status_code == 200
    # No `iss` for a ProConnect token
    assert response.json() == {
        "active": True,
        "sub": upstream_sub,
        "sub_issuer": settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT,
        "client_id": "the-upstream-client-id",
    }
    assert (
        f"No accounts user mapped to the pro-connect identity {upstream_sub}, "
        "forwarding its sub on token introspection to the client "
        f"{application.name} ({application.client_id}), "
        "introspected token issued to the-upstream-client-id"
    ) in caplog.text


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback_without_sub(responses, settings, client):
    """When the fallback's response has no sub, none is added"""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]

    application = SimpleApplicationFactory()
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        json={"active": True},
    )

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": str(uuid.uuid4())},  # Unknown token
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {"active": True}


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback_on_http_error(responses, settings, client):
    """When all configured PSA backends ends with an errors we still should have a response"""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]
    application = SimpleApplicationFactory()
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        status=500,
    )

    response = client.post(
        "/api/v1.0/o/introspect/",
        {"token": str(uuid.uuid4())},  # Unknown token
        **_build_basic_auth_headers(application),
    )
    assert response.status_code == 200
    assert response.json() == {"active": False}


@pytest.mark.usefixtures("upstream_oidc_mocks")
def test_introspect_psa_backend_fallback_on_connection_error(
    responses, settings, client
):
    """When a configured PSA backends ends with a connection related error, the error is raised"""
    settings.OAUTH2_PROVIDER_INTROSPECTION_PSA_BACKEND_FALLBACK = [ProConnect.name]
    application = SimpleApplicationFactory()
    responses.post(
        f"{settings.SOCIAL_AUTH_PRO_CONNECT_OIDC_ENDPOINT}/introspect/",
        body=requests.ConnectionError("Our princess is in another castle!"),
    )

    with pytest.raises(
        requests.ConnectionError, match="Our princess is in another castle!"
    ):
        client.post(
            "/api/v1.0/o/introspect/",
            {"token": str(uuid.uuid4())},  # Unknown token
            **_build_basic_auth_headers(application),
        )
