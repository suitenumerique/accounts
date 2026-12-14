"""Transfer an identity provider user to another user, to resolve an email conflict."""

from itertools import chain
from logging import getLogger
from uuid import UUID

from django import forms
from django.contrib.admin import widgets
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from users.models import IdentityTransfer, User

logger = getLogger(__name__)


class TransferError(ValueError):
    """The identity provider user can't be transferred."""


class BaseTransferForm(forms.Form):
    """The fields and the checks shared by the transfer forms of an identity."""

    reason = forms.CharField(
        label=_("Reason"),
        widget=widgets.AdminTextareaWidget,
        help_text=_("Why the identity is transferred, for example the support ticket."),
    )

    def __init__(self, *args, identity, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity = identity

    def refuse_own_user(self, user):
        """Refuse the identity's own user, which may have changed since the preview."""
        if user.pk == self.identity.user_id:
            raise ValidationError(
                _("An identity can't be transferred to its own user.")
            )


class TransferForm(BaseTransferForm):
    """Choose the user to transfer an identity provider user to.

    The target user is typed as its email, its sub or its id, and resolved by
    the form.
    """

    field_order = ["to_user", "reason"]

    to_user = forms.CharField(
        label=_("Target user"),
        widget=widgets.AdminTextInputWidget(attrs={"autocomplete": "off"}),
        help_text=_(
            "The email, the sub or the id of the target user. Both users are shown "
            "in the next step to check them."
        ),
    )

    @classmethod
    def refused(cls, identity, reason, errors):
        """Return the form back from a refused confirmation: prefilled with the
        reason, and showing the confirmation errors on the target user only."""
        form = cls({"reason": reason}, identity=identity)
        # Drop the errors of the empty target user: only the refusal matters.
        form.errors.clear()
        for error in errors:
            form.add_error("to_user", error)
        return form

    def clean_to_user(self):
        """Resolve the typed email, sub or id, and refuse the identity's own user."""
        # Stripped and required by the field: never empty here.
        value = self.cleaned_data["to_user"]

        # The same value is looked up as a sub, as an email and as a pk. A sub
        # is a UUID, so it can't be an email, but it can be the pk of another
        # user: such a value is refused.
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
            raise ValidationError(_("No user found with this email, sub or id."))
        if len(users) > 1:
            raise ValidationError(
                _("This value is the sub of a user and the id of another one.")
            )

        user = next(iter(users.values()))
        self.refuse_own_user(user)
        if not user.is_active:
            raise ValidationError(_("The target user must be active."))
        return user


class TransferConfirmForm(BaseTransferForm):
    """Confirm the transfer to the target user resubmitted by pk.

    The confirmation page resubmits the target user by its pk, which pins the
    target between the preview and the confirmation: the email may have been
    reassigned in between. It also resubmits the pk of the former user shown on
    the preview. Every field is rendered hidden on the confirmation page.
    """

    to_user = forms.ModelChoiceField(
        queryset=User.objects.filter(is_active=True),
        label=_("Target user"),
        error_messages={
            "invalid_choice": _("The target user no longer exists or is inactive.")
        },
    )
    # The former user shown on the preview, checked when transferring: the
    # identity may have been transferred to another user in between.
    from_user = forms.UUIDField()

    def clean_to_user(self):
        """Refuse the identity's own user, which may have changed since the preview."""
        user = self.cleaned_data["to_user"]
        self.refuse_own_user(user)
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
        raise TransferError(_("The target user must be active."))

    with transaction.atomic():
        identity = (
            type(identity_provider_user)
            .objects.select_for_update()
            .get(pk=identity_provider_user.pk)
        )
        from_user = identity.user
        if from_user.pk != from_user_pk:
            raise TransferError(
                _(
                    "The identity was transferred to another user since the "
                    "preview: check the transfer again."
                )
            )
        if from_user.pk == target_user.pk:
            raise TransferError(_("An identity can't be transferred to its own user."))

        identity.user = target_user
        identity.save()

        transfer = IdentityTransfer.objects.create(
            from_user=from_user,
            from_user_sub=from_user.sub,
            from_user_email=from_user.email,
            to_user=target_user,
            to_user_sub=target_user.sub,
            to_user_email=target_user.email,
            identity=identity,
            identity_provider=identity.provider,
            identity_uid=identity.uid,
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
