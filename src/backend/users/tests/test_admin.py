"""Tests for the admin of the identity transfers."""

from django.urls import reverse

import pytest

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory
from users.models import IdentityTransfer
from users.transfer import transfer_identity

pytestmark = pytest.mark.django_db


@pytest.fixture(name="transfer")
def transfer_fixture():
    """Return the trace of an identity transfer."""
    identity = IdentityProviderUserFactory()
    return transfer_identity(
        identity,
        UserFactory(),
        from_user_pk=identity.user_id,
        author=UserFactory(is_staff=True),
        reason="Support ticket",
    )


def test_admin_identity_transfers_list(client, transfer):
    """The transfers should be listed with the pks of the identity and of both users,
    linked to their pages."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))

    response = client.get(reverse("admin:users_identitytransfer_changelist"))

    assert response.status_code == 200
    content = response.content.decode()
    assert transfer.identity_uid in content
    identity_url = reverse(
        "admin:authentication_identityprovideruser_change", args=[transfer.identity.pk]
    )
    assert f'<a href="{identity_url}">{transfer.identity.pk}</a>' in content
    for user in (transfer.from_user, transfer.to_user):
        url = reverse("admin:users_user_change", args=[user.pk])
        assert f'<a href="{url}">{user.pk}</a>' in content


def test_admin_identity_transfers_list_deleted_user(client, transfer):
    """A deleted user should leave the empty value, and its copied email."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    from_user = transfer.from_user
    from_user.delete()

    response = client.get(reverse("admin:users_identitytransfer_changelist"))

    assert response.status_code == 200
    content = response.content.decode()
    assert reverse("admin:users_user_change", args=[from_user.pk]) not in content
    assert transfer.from_user_email in content


def test_admin_identity_transfers_list_deleted_identity(client, transfer):
    """A deleted identity should leave the empty value, and its copied uid."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = transfer.identity
    identity.delete()

    response = client.get(reverse("admin:users_identitytransfer_changelist"))

    assert response.status_code == 200
    content = response.content.decode()
    assert (
        reverse("admin:authentication_identityprovideruser_change", args=[identity.pk])
        not in content
    )
    assert transfer.identity_uid in content
    transfer.refresh_from_db()
    assert transfer.identity is None


@pytest.mark.parametrize(
    "get_term",
    [
        lambda transfer: transfer.pk,
        lambda transfer: transfer.from_user.pk,
        lambda transfer: transfer.to_user.pk,
        lambda transfer: transfer.identity.pk,
        lambda transfer: transfer.from_user_email,
        lambda transfer: transfer.identity_uid,
    ],
    ids=["transfer_pk", "from_user_pk", "to_user_pk", "identity_pk", "email", "uid"],
)
def test_admin_identity_transfers_search(client, transfer, get_term):
    """A transfer should be found by the pks the admin histories show, as by the
    copied values."""
    other_identity = IdentityProviderUserFactory()
    other = transfer_identity(
        other_identity,
        UserFactory(),
        from_user_pk=other_identity.user_id,
        author=UserFactory(is_staff=True),
        reason="Another ticket",
    )
    client.force_login(UserFactory(is_staff=True, is_superuser=True))

    response = client.get(
        reverse("admin:users_identitytransfer_changelist"), {"q": get_term(transfer)}
    )

    assert response.status_code == 200
    assert list(response.context["cl"].result_list) == [transfer]
    assert other.identity_uid not in response.content.decode()


def test_admin_identity_transfers_are_read_only(client, transfer):
    """The trace of a transfer should be displayed but never changed nor deleted,
    even by a superuser."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    url = reverse("admin:users_identitytransfer_change", args=[transfer.pk])

    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert "Support ticket" in content
    assert 'name="_save"' not in content

    response = client.post(url, {"reason": "Changed"})

    assert response.status_code == 403

    response = client.post(
        reverse("admin:users_identitytransfer_delete", args=[transfer.pk]),
        {"post": "yes"},
    )

    assert response.status_code == 403
    transfer.refresh_from_db()
    assert transfer.reason == "Support ticket"

    response = client.get(reverse("admin:users_identitytransfer_add"))

    assert response.status_code == 403
    assert IdentityTransfer.objects.count() == 1
