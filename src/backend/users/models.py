"""
Declare and configure the models for the accounts users application
"""

import uuid
from logging import getLogger

from django.conf import settings
from django.contrib.auth import models as auth_models
from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from timezone_field import TimeZoneField

from core import models as core_models
from core.utils.emails import normalize_email
from core.validators import sub_validator, uuid_validator

logger = getLogger(__name__)


class UserManager(auth_models.UserManager):
    """Custom manager for User model."""

    # pylint: disable=arguments-differ

    @classmethod
    def normalize_email(cls, email):
        # Emails are stored normalized and always matched exactly.
        return normalize_email(email)

    def get_by_natural_key(self, username):
        return self.get(email=self.normalize_email(username))

    def _create_user(self, email, password, **extra_fields):
        """
        Create and save a user with the given username, email, and password.
        """
        if not email:
            raise ValueError("Users must have an email address")

        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)

        return self._create_user(email, password, **extra_fields)

    create_user.alters_data = True

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self._create_user(email, password, **extra_fields)

    create_superuser.alters_data = True


class UserSource(models.TextChoices):
    """How a user was created in accounts."""

    LOGIN = "login", _("Login")
    IMPORT = "import", _("Import from a product")


class User(AbstractBaseUser, core_models.BaseModel, auth_models.PermissionsMixin):
    """User model to work with OIDC only authentication."""

    sub = models.CharField(
        _("sub"),
        help_text=_("Required. 255 characters or fewer. ASCII characters only."),
        max_length=255,
        validators=[sub_validator, uuid_validator],
        unique=True,
        default=uuid.uuid4,
    )

    full_name = models.CharField(_("full name"), max_length=100, default="", blank=True)
    short_name = models.CharField(
        _("short name"),
        max_length=100,
        default="",
        blank=True,
    )

    email = models.EmailField(_("email address"), unique=True)

    language = models.CharField(
        max_length=10,
        choices=settings.LANGUAGES,
        default=None,
        verbose_name=_("language"),
        help_text=_("The language in which the user wants to see the interface."),
        null=True,
        blank=True,
    )
    timezone = TimeZoneField(
        choices_display="WITH_GMT_OFFSET",
        use_pytz=False,
        default=settings.TIME_ZONE,
        help_text=_("The timezone in which the user wants to see times."),
    )
    is_device = models.BooleanField(
        _("device"),
        default=False,
        help_text=_("Whether the user is a device or a real user."),
    )
    is_staff = models.BooleanField(
        _("staff status"),
        default=False,
        help_text=_("Whether the user can log into this admin site."),
    )
    is_active = models.BooleanField(
        _("active"),
        default=True,
        help_text=_(
            "Whether this user should be treated as active. "
            "Unselect this instead of deleting accounts."
        ),
    )
    source = models.CharField(
        _("source"),
        max_length=255,
        choices=UserSource.choices,
        default=UserSource.LOGIN,
        # Kept in the database for the code which does not know this field yet,
        # e.g. the pods of the previous release during a deployment.
        db_default=UserSource.LOGIN,
        editable=False,
        help_text=_("How the user was created."),
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        db_table = "accounts_user"
        verbose_name = _("user")
        verbose_name_plural = _("users")

    def __str__(self):
        return self.email or str(self.id)

    @classmethod
    def normalize_username(cls, username):
        # Applied to the email on every `full_clean()`, keep the stored form.
        return UserManager.normalize_email(username)


class IdentityTransfer(core_models.BaseModel):
    """The transfer of an identity provider user to another user, for support purposes.

    The emails and the subs of both users, and the provider and the uid of the
    identity are copied next to their links: the products know the users by their
    sub, the emails may change, and the users and the identity may be deleted.
    """

    from_user = models.ForeignKey(
        User,
        related_name="+",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("former user"),
    )
    from_user_sub = models.CharField(_("former user sub"), max_length=255)
    from_user_email = models.EmailField(_("former user email"))
    to_user = models.ForeignKey(
        User,
        related_name="+",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("target user"),
    )
    to_user_sub = models.CharField(_("target user sub"), max_length=255)
    to_user_email = models.EmailField(_("target user email"))
    identity = models.ForeignKey(
        "authentication.IdentityProviderUser",
        related_name="+",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("identity"),
    )
    identity_provider = models.CharField(_("identity provider"), max_length=100)
    identity_uid = models.CharField(_("identity provider user id"), max_length=255)
    author = models.ForeignKey(
        User,
        related_name="+",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("author"),
    )
    reason = models.TextField(_("reason"))

    class Meta:
        verbose_name = _("identity transfer")
        verbose_name_plural = _("identity transfers")

    def __str__(self):
        return (
            f"{self.identity_provider} - {self.identity_uid}: "
            f"{self.from_user_email} -> {self.to_user_email}"
        )

    def save(self, *args, **kwargs):
        """Copy the users and the identity, only when the transfer is created."""
        if self._state.adding:
            self.from_user_sub = self.from_user.sub
            self.from_user_email = self.from_user.email
            self.to_user_sub = self.to_user.sub
            self.to_user_email = self.to_user.email
            self.identity_provider = self.identity.provider
            self.identity_uid = self.identity.uid
        super().save(*args, **kwargs)
