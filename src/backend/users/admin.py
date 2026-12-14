"""Admin classes and registrations for core app."""

import string

from django.contrib import admin
from django.db.models import F, Func, Value
from django.db.models.functions import Trim
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from core import admin as core_admin

from authentication.admin import IdentityProviderUserInline, sign_ins_link

from . import models

USER_FIELDS_NOT_IMPLEMENTED = {"admin_email"}


def normalized_email():
    """Database counterpart of `core.utils.emails.normalize_email`."""
    return Trim(
        Func(
            F("email"),
            Value(string.ascii_uppercase),
            Value(string.ascii_lowercase),
            function="TRANSLATE",
        )
    )


class NotNormalizedEmailFilter(admin.SimpleListFilter):
    """Filter the users whose email is not stored normalized.

    Saving a user normalizes its email, so these are the users the migration kept
    because their normalized email belongs to another user.
    """

    title = _("email status")
    parameter_name = "email_status"

    def lookups(self, request, model_admin):
        """Return the filter options."""
        return [("not_normalized", _("Not normalized"))]

    def queryset(self, request, queryset):
        """Keep the users whose email differs from its normalized form."""
        if self.value() != "not_normalized":
            return queryset
        return queryset.annotate(normalized_email=normalized_email()).exclude(
            email=F("normalized_email")
        )


@admin.register(models.User)
class UserAdmin(core_admin.UserAdmin):
    """Admin class for the User model"""

    fieldsets = (
        (
            None,
            {
                "fields": (
                    "id",
                    "sub",
                    "email",
                    "password",
                )
            },
        ),
        (
            _("Personal info"),
            {
                "fields": (
                    "full_name",
                    "short_name",
                    "language",
                    "timezone",
                )
            },
        ),
        (
            _("Permissions"),
            {
                "fields": (
                    "is_active",
                    "is_device",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        (_("Audit"), {"fields": ("source", "created_at", "updated_at", "sign_ins")}),
    )
    inlines = (IdentityProviderUserInline,)
    list_display = tuple(
        f
        for f in core_admin.UserAdmin.list_display
        if f not in USER_FIELDS_NOT_IMPLEMENTED
    )
    list_filter = (
        *core_admin.UserAdmin.list_filter,
        "source",
        NotNormalizedEmailFilter,
    )
    readonly_fields = (*core_admin.UserAdmin.readonly_fields, "source", "sign_ins")
    search_fields = tuple(
        f
        for f in core_admin.UserAdmin.search_fields
        if f not in USER_FIELDS_NOT_IMPLEMENTED
    )

    @admin.display(description=_("sign-in history"))
    def sign_ins(self, obj):
        """Return a link to the user's sign-in history."""
        return sign_ins_link(obj)


@admin.register(models.IdentityTransfer)
class IdentityTransferAdmin(core_admin.ReadOnlyAdminMixin, admin.ModelAdmin):
    """Read-only admin of the identity transfers, for support purposes."""

    list_display = (
        "created_at",
        "identity_link",
        "identity_provider",
        "identity_uid",
        "from_user_link",
        "from_user_email",
        "from_user_sub",
        "to_user_link",
        "to_user_email",
        "to_user_sub",
        "author",
    )
    list_select_related = ("author",)
    ordering = ("-created_at",)
    search_fields = (
        # The admin histories name the transfer, the identity and the users by
        # their pk.
        "=id",
        "=identity__id",
        "=from_user__id",
        "=to_user__id",
        "identity_provider",
        "identity_uid",
        "from_user_email",
        "from_user_sub",
        "to_user_sub",
        "to_user_email",
    )
    fields = (
        "created_at",
        "identity",
        "identity_provider",
        "identity_uid",
        "from_user",
        "from_user_email",
        "from_user_sub",
        "to_user",
        "to_user_email",
        "to_user_sub",
        "author",
        "reason",
    )

    @admin.display(description=_("identity"), ordering="identity_id")
    def identity_link(self, obj):
        """Return the pk of the identity, linked to its page."""
        return pk_link(
            "admin:authentication_identityprovideruser_change", obj.identity_id
        )

    @admin.display(description=_("former user"), ordering="from_user_id")
    def from_user_link(self, obj):
        """Return the pk of the former user, linked to its page."""
        return pk_link("admin:users_user_change", obj.from_user_id)

    @admin.display(description=_("target user"), ordering="to_user_id")
    def to_user_link(self, obj):
        """Return the pk of the target user, linked to its page."""
        return pk_link("admin:users_user_change", obj.to_user_id)

    def has_delete_permission(self, request, obj=None):  # pylint: disable=unused-argument
        """Forbid deleting the trace of a transfer."""
        return False


def pk_link(viewname, pk):
    """Return a pk linked to the admin page of its object, or None for a deleted
    object: the admin then shows its empty value."""
    if pk is None:
        return None
    return format_html('<a href="{}">{}</a>', reverse(viewname, args=[pk]), pk)
