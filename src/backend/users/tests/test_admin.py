"""Tests for the admin of the identity transfers."""

from django.urls import reverse

import pytest

from core.factories import UserFactory

from users.factories import IdentityTransferFactory
from users.models import IdentityTransfer


@pytest.fixture(name="transfer")
def transfer_fixture():
    """Return the trace of an identity transfer."""
    return IdentityTransferFactory()


def test_admin_identity_transfers_list(client, transfer):
    """The transfers should be listed with the identity and the emails of both users."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))

    response = client.get(reverse("admin:users_identitytransfer_changelist"))

    assert response.status_code == 200
    content = response.content.decode()
    assert transfer.identity_uid in content
    assert transfer.from_user_email in content
    assert transfer.to_user_email in content


@pytest.mark.parametrize("deleted", [False, True])
def test_admin_identity_transfers_page(client, transfer, deleted):
    """A transfer should link to its identity and its users, and keep their copied
    values once they are deleted."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    urls = [
        reverse(
            "admin:authentication_identityprovideruser_change",
            args=[transfer.identity.pk],
        ),
        reverse("admin:users_user_change", args=[transfer.from_user.pk]),
        reverse("admin:users_user_change", args=[transfer.to_user.pk]),
    ]
    if deleted:
        transfer.identity.delete()
        transfer.from_user.delete()
        transfer.to_user.delete()

    response = client.get(
        reverse("admin:users_identitytransfer_change", args=[transfer.pk])
    )

    assert response.status_code == 200
    content = response.content.decode()
    for url in urls:
        assert (f'<a href="{url}">' in content) is not deleted
    assert transfer.identity_uid in content
    assert transfer.from_user_email in content
    assert transfer.to_user_email in content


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
    """A transfer should be found by the ids shown in the admin histories, and by the
    copied values."""
    other = IdentityTransferFactory()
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
