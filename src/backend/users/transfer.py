"""Transfer an identity provider user to another user, to resolve an email conflict."""

from itertools import chain
from logging import getLogger
from uuid import UUID

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from users.models import IdentityTransfer, User

logger = getLogger(__name__)


class TransferError(ValueError):
    """The identity provider user can't be transferred."""


class TransferForm(forms.Form):
    """Choose the user to transfer an identity provider user to.

    The target user is typed as an exact email or sub, and resolved by the
    form.
    """

    to_user = forms.CharField(
        label=_("Target user"),
        widget=forms.TextInput(attrs={"size": 40, "autocomplete": "off"}),
        help_text=_(
            "The exact email, sub or pk accounts of the target user registered in Accounts. "
            "Check the account's ID of the target user in the next step."
        ),
    )
    reason = forms.CharField(
        label=_("Reason"),
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("Why the identity is transferred, for example the support ticket."),
    )

    def __init__(self, *args, identity=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity = identity

    def clean_to_user(self):
        """Resolve the typed email or sub, and refuse the identity's own user."""
        value = self.cleaned_data["to_user"].strip()
        if not value:
            raise ValidationError(_("Enter the email or the sub of the target user."))

        # The same value is looked up as a pk (the confirmation resubmits the
        # target user by its pk), as a sub and as an email: values pointing to
        # two different users are refused.
        lookups = [
            User.objects.filter(sub=value),
            User.objects.filter(email=User.objects.normalize_email(value)),
        ]
        try:
            pk = UUID(value)
        except ValueError:
            pass
        else:
            lookups.append(User.objects.filter(pk=pk))
        users = {user.pk: user for user in chain.from_iterable(lookups)}
        if not users:
            raise ValidationError(_("No user found with this email or sub."))
        if len(users) > 1:
            raise ValidationError(
                _("The email and the sub entered belong to two different users.")
            )

        user = next(iter(users.values()))
        if self.identity is not None and user.pk == self.identity.user_id:
            raise ValidationError(
                _("An identity can't be transferred to its own user.")
            )
        if not user.is_active:
            raise ValidationError(_("The target user must be active."))
        return user


class TransferConfirmForm(forms.Form):
    """Confirm the transfer to the target user resubmitted by pk.

    The confirmation page resubmits the target user by its pk, which pins the
    target between the preview and the confirmation: the email may have been
    reassigned in between. It also resubmits the pk of the former user shown on
    the preview.
    """

    to_user = forms.ModelChoiceField(
        queryset=User.objects.filter(is_active=True),
        label=_("Target user"),
        error_messages={
            "invalid_choice": _("The target user no longer exists or is inactive.")
        },
    )
    reason = forms.CharField(label=_("Reason"))
    # The former user shown on the preview, checked when transferring: the
    # identity may have been transferred to another user in between.
    from_user = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, identity=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity = identity

    def clean_to_user(self):
        """Refuse the identity's own user, which may have changed since the preview."""
        user = self.cleaned_data["to_user"]
        if self.identity is not None and user.pk == self.identity.user_id:
            raise ValidationError(
                _("An identity can't be transferred to its own user.")
            )
        return user


def transfer_identity(
    identity_provider_user,
    target_user: User,
    *,
    from_user_pk: UUID,
    author: User,
    reason: str,
):
    """Move an identity provider user to another user.

    `from_user_pk` is the former user the author reviewed: the transfer is refused
    if the identity no longer belongs to it. The former user keeps its account,
    its tokens and its sessions. Return the `IdentityTransfer` tracing the
    operation.
    """
    if not target_user.is_active:
        raise TransferError("The target user must be active")

    with transaction.atomic():
        identity = (
            type(identity_provider_user)
            .objects.select_for_update()
            .get(pk=identity_provider_user.pk)
        )
        from_user = identity.user
        if from_user.pk != from_user_pk:
            raise TransferError(
                "The identity was transferred to another user since the preview"
            )
        if from_user.pk == target_user.pk:
            raise TransferError("An identity can't be transferred to its own user")

        identity.user = target_user
        identity.save()

        transfer = IdentityTransfer.objects.create(
            from_user=from_user,
            from_user_sub=from_user.sub,
            from_user_email=from_user.email,
            to_user=target_user,
            to_user_sub=target_user.sub,
            to_user_email=target_user.email,
            provider=identity.provider,
            uid=identity.uid,
            author=author,
            reason=reason,
        )

    logger.info(
        "Identity %s transferred from user %s to user %s by %s",
        identity.pk,
        from_user.pk,
        target_user.pk,
        author.pk,
    )
    return transfer
