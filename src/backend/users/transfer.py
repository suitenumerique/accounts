"""Transfer an identity provider user to another user, to resolve an email conflict."""

from logging import getLogger

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from authentication.models import IdentityProviderUser
from users.models import IdentityTransfer, User

logger = getLogger(__name__)


def validate_transfer(from_user: User, target_user: User):
    """Refuse a transfer to the same user, to an inactive user, or from or to a staff
    user, who should not sign in through an identity provider."""
    if from_user.pk == target_user.pk:
        raise ValidationError(_("An identity can't be transferred to its own user."))
    if not target_user.is_active:
        raise ValidationError(_("The target user must be active."))
    for user in (from_user, target_user):
        if user.is_staff or user.is_superuser:
            raise ValidationError(
                _("An identity can't be transferred from or to a staff user.")
            )


def transfer_identity(
    identity: IdentityProviderUser,
    target_user: User,
    *,
    author: User,
    reason: str,
):
    """Move an identity provider user to another user.

    The former user keeps its account, its tokens and its sessions. Return the
    `IdentityTransfer` tracing the operation.
    """
    with transaction.atomic():
        # Lock the identity, so that the history records its actual former user.
        identity = IdentityProviderUser.objects.select_for_update().get(pk=identity.pk)

        from_user = identity.user
        validate_transfer(from_user, target_user)

        identity.user = target_user
        # Keep `updated_at`: it tells which identity was last used to log in.
        identity.save(update_fields=["user"])

        transfer = IdentityTransfer.objects.create(
            from_user=from_user,
            to_user=target_user,
            identity=identity,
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
