"""Tests for the transfer of an identity provider user to another user."""

from django.core.exceptions import ValidationError

import pytest

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory, SignInFactory
from users.models import IdentityTransfer
from users.transfer import transfer_identity


def test_transfer_identity_moves_the_identity():
    """The identity should move to the target user, and the transfer be traced."""
    # A user with two identities and a sign-in
    identity_a = IdentityProviderUserFactory(uid="a-sub")
    updated_at = identity_a.updated_at
    from_user = identity_a.user
    identity_b = IdentityProviderUserFactory(user=from_user, uid="b-sub")
    sign_in = SignInFactory(user=from_user)

    # The target user, who already has an identity
    target_identity = IdentityProviderUserFactory(user__email="target@example.com")
    target_user = target_identity.user

    # The staff user who makes the transfer
    author = UserFactory(is_staff=True)

    # Transfer identity_a to the target user
    transfer = transfer_identity(
        identity_a,
        target_user,
        author=author,
        reason="Support ticket",
    )

    # identity_a is added to the identities of the target user
    assert set(target_user.identity_providers.all()) == {target_identity, identity_a}

    # The transfer does not count as a login: the update date is kept
    identity_a.refresh_from_db()
    assert identity_a.updated_at == updated_at

    # Nothing else changes for the former user
    identity_b.refresh_from_db()
    assert identity_b.user == from_user
    from_user.refresh_from_db()
    assert from_user.is_active
    sign_in.refresh_from_db()
    assert sign_in.user == from_user

    # The transfer is recorded
    assert IdentityTransfer.objects.get() == transfer
    assert transfer.from_user == from_user
    assert transfer.from_user_sub == from_user.sub
    assert transfer.from_user_email == from_user.email
    assert transfer.to_user == target_user
    assert transfer.to_user_sub == target_user.sub
    assert transfer.to_user_email == target_user.email
    assert transfer.identity == identity_a
    assert transfer.identity_provider == identity_a.provider
    assert transfer.identity_uid == "a-sub"
    assert transfer.author == author
    assert transfer.reason == "Support ticket"


def test_transfer_identity_refuses_its_own_user():
    """An identity should not be transferred to the user it already belongs to."""
    identity = IdentityProviderUserFactory()

    with pytest.raises(
        ValidationError, match="An identity can't be transferred to its own user"
    ):
        transfer_identity(
            identity,
            identity.user,
            author=UserFactory(),
            reason="ticket",
        )

    assert not IdentityTransfer.objects.exists()


def test_transfer_identity_refuses_an_inactive_user():
    """An identity should not be transferred to an inactive user."""
    identity = IdentityProviderUserFactory()
    from_user = identity.user

    with pytest.raises(ValidationError, match="The target user must be active"):
        transfer_identity(
            identity,
            UserFactory(is_active=False),
            author=UserFactory(),
            reason="ticket",
        )

    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize(
    "from_rights, target_rights",
    [
        ({"is_staff": True}, {}),
        ({"is_superuser": True}, {}),
        ({}, {"is_staff": True}),
        ({}, {"is_superuser": True}),
    ],
    ids=["from_staff", "from_superuser", "to_staff", "to_superuser"],
)
def test_transfer_identity_refuses_the_staff_users(from_rights, target_rights):
    """An identity should not be transferred from or to a staff user or a superuser."""
    from_user = UserFactory(**from_rights)
    target_user = UserFactory(**target_rights)
    identity = IdentityProviderUserFactory(user=from_user)

    with pytest.raises(
        ValidationError,
        match="An identity can't be transferred from or to a staff user",
    ):
        transfer_identity(identity, target_user, author=UserFactory(), reason="ticket")

    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()
