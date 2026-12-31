"""Tests for the forms of the admin pages of the authentication app."""

from uuid import uuid4

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory
from authentication.forms import TransferConfirmForm, TransferForm


def test_transfer_form_refuses_an_inactive_user():
    """The form should show the refusal of the transfer on the target user field."""
    identity = IdentityProviderUserFactory()
    target_user = UserFactory(is_active=False)

    form = TransferForm(
        {"to_user": target_user.pk, "reason": "ticket"}, identity=identity
    )

    assert not form.is_valid()
    assert form.errors == {"to_user": ["The target user must be active."]}


def test_transfer_confirm_form_refuses_an_unknown_target_user():
    """The target user may have been deleted since the preview."""
    identity = IdentityProviderUserFactory()

    form = TransferConfirmForm(
        {
            "to_user": uuid4(),
            "from_user": identity.user_id,
            "reason": "Support ticket",
        },
        identity=identity,
    )

    assert not form.is_valid()
    assert form.errors == {"to_user": ["The target user no longer exists."]}
