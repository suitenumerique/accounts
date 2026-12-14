"""Tests for the transfer of an identity provider user to another user."""

import pytest
from oauth2_provider.models import (
    get_access_token_model,
    get_grant_model,
    get_refresh_token_model,
)

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory, SignInFactory
from oidc_provider.factories import (
    AccessTokenFactory,
    GrantFactory,
    RefreshTokenFactory,
)
from users.models import IdentityTransfer
from users.transfer import (
    TransferConfirmForm,
    TransferError,
    TransferForm,
    transfer_identity,
)

AccessToken = get_access_token_model()
Grant = get_grant_model()
RefreshToken = get_refresh_token_model()


def test_transfer_identity_moves_the_identity():
    """The identity should move to the target user, and the transfer be traced."""
    identity = IdentityProviderUserFactory(uid="a-sub")
    from_user = identity.user
    other_identity = IdentityProviderUserFactory(user=from_user, uid="b-sub")
    sign_in = SignInFactory(user=from_user)
    target_user = IdentityProviderUserFactory(user__email="target@example.com").user
    author = UserFactory(is_staff=True)

    transfer = transfer_identity(
        identity,
        target_user,
        from_user_pk=from_user.pk,
        author=author,
        reason="Support ticket",
    )

    identity.refresh_from_db()
    assert identity.user == target_user
    other_identity.refresh_from_db()
    assert other_identity.user == from_user
    from_user.refresh_from_db()
    assert from_user.is_active
    sign_in.refresh_from_db()
    assert sign_in.user == from_user

    assert IdentityTransfer.objects.get() == transfer
    assert transfer.from_user == from_user
    assert transfer.from_user_sub == from_user.sub
    assert transfer.from_user_email == from_user.email
    assert transfer.to_user == target_user
    assert transfer.to_user_sub == target_user.sub
    assert transfer.to_user_email == target_user.email
    assert transfer.identity == identity
    assert transfer.identity_provider == identity.provider
    assert transfer.identity_uid == "a-sub"
    assert transfer.author == author
    assert transfer.reason == "Support ticket"


def test_transfer_identity_keeps_the_tokens():
    """Neither the former user's tokens nor the target user's ones should change."""
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target_user = UserFactory()

    for user in (from_user, target_user):
        GrantFactory(user=user)
        access_token = AccessTokenFactory(user=user)
        RefreshTokenFactory(user=user, access_token=access_token)

    transfer_identity(
        identity,
        target_user,
        from_user_pk=from_user.pk,
        author=UserFactory(),
        reason="ticket",
    )

    for model in (Grant, AccessToken, RefreshToken):
        assert model.objects.filter(user=from_user).count() == 1
        assert model.objects.filter(user=target_user).count() == 1


@pytest.mark.parametrize(
    "same_user, target_user_active, message",
    [
        pytest.param(
            True,
            True,
            "An identity can't be transferred to its own user",
            id="itself",
        ),
        pytest.param(False, False, "The target user must be active", id="inactive"),
    ],
)
def test_transfer_identity_refused(same_user, target_user_active, message):
    """Nothing should change when the transfer is refused."""
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target_user = from_user if same_user else UserFactory(is_active=target_user_active)

    with pytest.raises(TransferError, match=message):
        transfer_identity(
            identity,
            target_user,
            from_user_pk=from_user.pk,
            author=UserFactory(),
            reason="ticket",
        )

    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


def test_transfer_identity_refuses_another_former_user():
    """The identity transferred to another user since the preview should be refused."""
    identity = IdentityProviderUserFactory()
    previewed_user = identity.user
    current_user = UserFactory()
    identity.user = current_user
    identity.save()
    target_user = UserFactory()

    with pytest.raises(
        TransferError,
        match="The identity was transferred to another user since the preview",
    ):
        transfer_identity(
            identity,
            target_user,
            from_user_pk=previewed_user.pk,
            author=UserFactory(),
            reason="ticket",
        )

    identity.refresh_from_db()
    assert identity.user == current_user
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize(
    "get_value",
    [
        lambda user: user.email,
        lambda user: "  TARGET@Example.com  ",
        lambda user: user.sub,
        lambda user: str(user.pk),
    ],
    ids=["email", "email_case_and_spaces", "sub", "pk"],
)
def test_transfer_form_resolves_the_user_by_email_or_sub(get_value):
    """The form should resolve the target user from its email, its sub or its pk."""
    identity = IdentityProviderUserFactory()
    target_user = UserFactory(email="target@example.com")

    form = TransferForm(
        {"to_user": get_value(target_user), "reason": "ticket"}, identity=identity
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["to_user"] == target_user


def test_transfer_form_refuses_a_value_of_two_users():
    """A value which is the pk of a user and the sub of another one is ambiguous:
    it should be refused."""
    identity = IdentityProviderUserFactory()
    user = UserFactory()
    UserFactory(sub=str(user.pk))

    form = TransferForm(
        {"to_user": str(user.pk), "reason": "ticket"}, identity=identity
    )

    assert not form.is_valid()
    assert form.errors["to_user"] == [
        "This value is the sub of a user and the id of another one."
    ]


def test_transfer_form_unknown_user():
    """An email, sub or id matching no user should be refused."""
    identity = IdentityProviderUserFactory()

    form = TransferForm(
        {"to_user": "unknown@example.com", "reason": "ticket"}, identity=identity
    )

    assert not form.is_valid()
    assert "No user found with this email, sub or id." in form.errors["to_user"]


@pytest.mark.parametrize(
    "same_user, target_user_active, message",
    [
        pytest.param(
            True,
            True,
            "An identity can't be transferred to its own user.",
            id="itself",
        ),
        pytest.param(False, False, "The target user must be active.", id="inactive"),
    ],
)
def test_transfer_form_refused(same_user, target_user_active, message):
    """The form should refuse the identity's own user and inactive users."""
    identity = IdentityProviderUserFactory()
    target_user = (
        identity.user if same_user else UserFactory(is_active=target_user_active)
    )

    form = TransferForm(
        {"to_user": target_user.email, "reason": "ticket"}, identity=identity
    )

    assert not form.is_valid()
    assert message in form.errors["to_user"][0]


def test_transfer_confirm_form_resolves_by_pk():
    """The confirmation form should resolve the target user resubmitted by pk."""
    identity = IdentityProviderUserFactory()
    target_user = UserFactory(email="target@example.com")

    form = TransferConfirmForm(
        {
            "to_user": str(target_user.pk),
            "reason": "Support ticket",
            "from_user": str(identity.user_id),
        },
        identity=identity,
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["to_user"] == target_user
    assert form.cleaned_data["from_user"] == identity.user_id


def test_transfer_confirm_form_requires_the_former_user():
    """The confirmation form should require the former user shown on the preview."""
    identity = IdentityProviderUserFactory()
    target_user = UserFactory()

    form = TransferConfirmForm(
        {"to_user": str(target_user.pk), "reason": "Support ticket"}, identity=identity
    )

    assert not form.is_valid()
    assert "from_user" in form.errors


def test_transfer_confirm_form_refuses_the_email():
    """The email may have been reassigned between the preview and the
    confirmation: only the pk should be accepted."""
    identity = IdentityProviderUserFactory()
    target_user = UserFactory(email="target@example.com")

    form = TransferConfirmForm(
        {
            "to_user": target_user.email,
            "reason": "Support ticket",
            "from_user": str(identity.user_id),
        },
        identity=identity,
    )

    assert not form.is_valid()
    assert (
        "The target user no longer exists or is inactive." in form.errors["to_user"][0]
    )


@pytest.mark.parametrize("inactive", [True, False], ids=["inactive", "unknown"])
def test_transfer_confirm_form_refuses_inactive_or_unknown_user(inactive):
    """A target user deactivated or removed since the preview should be refused."""
    identity = IdentityProviderUserFactory()
    to_user = (
        str(UserFactory(is_active=False).pk)
        if inactive
        else "00000000-0000-0000-0000-000000000000"
    )

    form = TransferConfirmForm(
        {
            "to_user": to_user,
            "reason": "Support ticket",
            "from_user": str(identity.user_id),
        },
        identity=identity,
    )

    assert not form.is_valid()
    assert (
        "The target user no longer exists or is inactive." in form.errors["to_user"][0]
    )


def test_transfer_confirm_form_refuses_its_own_user():
    """The identity's own user may have changed since the preview: refuse it."""
    identity = IdentityProviderUserFactory()

    form = TransferConfirmForm(
        {
            "to_user": str(identity.user_id),
            "reason": "Support ticket",
            "from_user": str(identity.user_id),
        },
        identity=identity,
    )

    assert not form.is_valid()
    assert (
        "An identity can't be transferred to its own user." in form.errors["to_user"][0]
    )
