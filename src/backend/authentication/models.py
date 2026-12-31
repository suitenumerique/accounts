"""Declare and configure the models for the accounts authentication application."""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from oauth2_provider.settings import oauth2_settings
from social_django.storage import DjangoUserMixin

from core.fields import TypeSafeEncryptedJSONField
from core.models import BaseModel

from authentication.backends import ProConnect


class IdentityProviderName(models.TextChoices):
    """Enumeration of the supported Identity Provider."""

    PRO_CONNECT = ProConnect.name, ProConnect.__name__


class IdentityProviderUser(BaseModel, DjangoUserMixin):
    """Social Auth association model customized (encrypted `extra_data`)"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="identity_providers",
        on_delete=models.CASCADE,
        verbose_name=_("user"),
    )
    provider = models.CharField(
        choices=IdentityProviderName.choices, verbose_name=_("identity provider")
    )
    id_key = models.CharField(default="", blank=True)
    uid = models.CharField(db_index=True, verbose_name=_("identity provider user id"))
    extra_data = TypeSafeEncryptedJSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "uid"],
                name="unique_identity_provider_uid_per_provider",
            ),
            models.CheckConstraint(
                condition=~models.Q(uid=""), name="identity_provider_uid_required"
            ),
        ]
        permissions = [
            (
                "transfer_identity",
                "Can transfer an identity to another user, to resolve an email conflict",
            )
        ]

    def __str__(self):
        return f"{self.get_provider_display()} - {self.uid}"

    @classmethod
    def get_social_auth(cls, provider: str, uid: str | int):
        if not isinstance(uid, str):
            uid = str(uid)
        try:
            return cls.objects.select_related("user").get(provider=provider, uid=uid)
        except cls.DoesNotExist:
            return None

    @classmethod
    def get_users_by_email(cls, email):
        """Return the active users whose email matches exactly once normalized.

        Overrides the python-social-auth lookup, used by `associate_by_email`,
        so emails are compared in their stored normalized form, like everywhere
        else.
        """
        user_model = cls.user_model()
        return cls.filter_active_users(email=user_model.objects.normalize_email(email))

    @classmethod
    def username_max_length(cls):
        return cls.user_model()._meta.get_field(cls.username_field()).max_length  # noqa: SLF001

    @classmethod
    def user_model(cls):
        return cls._meta.get_field("user").remote_field.model


class SignInStatus(models.TextChoices):
    """Enumeration of the sign-in outcomes."""

    SUCCESS = "success", _("Success")
    FAILURE = "failure", _("Failure")


class SignIn(BaseModel):
    """A sign-in attempt through an identity provider, kept for support purposes."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="sign_ins",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name=_("user"),
    )
    provider = models.CharField(
        choices=IdentityProviderName.choices, verbose_name=_("identity provider")
    )
    uid = models.CharField(
        blank=True, default="", verbose_name=_("identity provider user id")
    )
    application = models.ForeignKey(
        oauth2_settings.APPLICATION_MODEL,
        related_name="+",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("application"),
    )
    requested_acr = models.JSONField(
        default=list, blank=True, verbose_name=_("requested ACR")
    )
    acr = models.CharField(blank=True, default="", verbose_name=_("returned ACR"))
    amr = models.JSONField(default=list, blank=True, verbose_name=_("returned AMR"))
    status = models.CharField(choices=SignInStatus.choices, verbose_name=_("status"))
    reason = models.TextField(blank=True, default="", verbose_name=_("reason"))

    class Meta:
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["created_at"]),
        ]
        verbose_name = _("sign-in")
        verbose_name_plural = _("sign-ins")

    def __str__(self):
        return f"{self.get_status_display()} - {self.created_at} ({self.pk})"
