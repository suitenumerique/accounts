"""Forms of the admin pages of the authentication app."""

from django import forms
from django.contrib import admin
from django.contrib.admin import widgets
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from authentication.models import IdentityProviderUser
from users.models import User
from users.transfer import validate_transfer


class TransferForm(forms.Form):
    """Choose the user to transfer an identity provider user to."""

    to_user = forms.ModelChoiceField(
        label=_("Target user"),
        queryset=User.objects.all(),
        widget=widgets.AutocompleteSelect(IdentityProviderUser.user.field, admin.site),
        help_text=_(
            "Search by email, sub, id or name. The next step shows both users, to "
            "check that they are the same person."
        ),
    )

    reason = forms.CharField(
        label=_("Reason"),
        widget=widgets.AdminTextareaWidget,
        help_text=_("Why the identity is transferred, for example the support ticket."),
    )

    def __init__(self, *args, identity, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity = identity

    def clean_to_user(self):
        """Check the transfer to the chosen user."""
        user = self.cleaned_data["to_user"]
        validate_transfer(self.identity.user, user)
        return user


class TransferConfirmForm(forms.Form):
    """Confirm the transfer previewed, with every field hidden.

    The former user is resubmitted too: the identity may have been transferred to
    another user since the preview.
    """

    to_user = forms.ModelChoiceField(
        queryset=User.objects.all(),
        error_messages={"invalid_choice": _("The target user no longer exists.")},
    )
    from_user = forms.UUIDField()
    reason = forms.CharField()

    def __init__(self, *args, identity, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity = identity

    def clean_from_user(self):
        """Refuse the transfer if the identity changed user since the preview."""
        from_user_pk = self.cleaned_data["from_user"]
        if from_user_pk != self.identity.user_id:
            raise ValidationError(
                _(
                    "The identity was transferred to another user since the "
                    "preview: check the transfer again."
                )
            )
        return from_user_pk
