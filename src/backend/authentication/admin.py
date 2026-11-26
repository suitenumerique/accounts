"""Admin classes and registrations for the authentication app."""

import json

from django.conf import settings
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from social_core.backends.utils import get_backend
from social_core.exceptions import MissingBackend
from social_django.admin import AssociationOption
from social_django.models import Association

from core.admin import ReadOnlyAdminMixin
from core.utils.urls import add_query_params

from authentication.models import IdentityProviderUser, SignIn

SECRET_EXTRA_DATA_KEYS = {"access_token", "id_token", "refresh_token"}


def _get_extra_data_key(entry) -> str:
    """Return the `extra_data` key of an `EXTRA_DATA` entry: `name` or `(name, alias, ...)`."""
    if isinstance(entry, str):
        return entry
    return entry[1] if len(entry) > 1 else entry[0]


def get_displayed_claims(identity_provider: IdentityProviderUser) -> dict:
    """Return the claims stored for an identity provider, without its tokens.

    Only the keys declared in the backend `EXTRA_DATA` are returned, so a value
    stored by the backend itself (tokens, timestamps...) is never displayed.
    """
    try:
        backend = get_backend(
            settings.AUTHENTICATION_BACKENDS, identity_provider.provider
        )
    except MissingBackend:
        return {}

    claim_names = {
        _get_extra_data_key(entry) for entry in backend.EXTRA_DATA or []
    } - SECRET_EXTRA_DATA_KEYS
    return {
        name: value
        for name, value in identity_provider.extra_data.items()
        if name in claim_names
    }


class IdentityProviderUserClaimsMixin:
    """Display the identity provider claims, which are specific to each backend."""

    @admin.display(description=_("claims"))
    def claims(self, obj):
        """Return the stored claims, as indented JSON."""
        return format_html(
            "<pre>{}</pre>",
            json.dumps(
                get_displayed_claims(obj), indent=2, sort_keys=True, ensure_ascii=False
            ),
        )


class IdentityProviderUserInline(
    ReadOnlyAdminMixin, IdentityProviderUserClaimsMixin, admin.StackedInline
):
    """Read-only inline of the identity providers of a user."""

    model = IdentityProviderUser
    fields = ("claims", "updated_at")
    extra = 0
    can_delete = False
    show_change_link = True


@admin.register(IdentityProviderUser)
class IdentityProviderUserAdmin(
    ReadOnlyAdminMixin, IdentityProviderUserClaimsMixin, admin.ModelAdmin
):
    """Read-only admin of the identity providers associations."""

    list_display = ("user", "provider", "uid", "updated_at")
    list_filter = ("provider",)
    list_select_related = ("user",)
    ordering = ("-updated_at",)
    search_fields = ("uid", "user__email", "user__sub")
    fields = ("user", "provider", "uid", "claims", "created_at", "updated_at")


@admin.register(SignIn)
class SignInAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    """Read-only admin of the sign-in history, for support purposes."""

    list_display = ("created_at", "user", "application", "status", "acr", "reason")
    list_filter = ("status", "application", "acr")
    list_select_related = ("user", "application")
    ordering = ("-created_at",)
    search_fields = ("uid", "user__email", "user__sub")
    fields = (
        "created_at",
        "user",
        "provider",
        "uid",
        "application",
        "status",
        "reason",
        "requested_acr",
        "acr",
        "amr",
    )

    def has_delete_permission(self, request, obj=None):  # pylint: disable=unused-argument
        """Forbid deleting the history, it is purged by the `clearsignins` command."""
        return False


def sign_ins_link(user) -> str:
    """Return a link to the sign-in history of a user."""
    return format_html(
        '<a href="{}">{}</a>',
        add_query_params(
            reverse("admin:authentication_signin_changelist"),
            {"user__id__exact": user.pk},
        ),
        _("See the sign-in history"),
    )


admin.site.unregister(Association)


@admin.register(Association)
class AssociationAdmin(AssociationOption):
    """Admin of the OIDC associations, without the upstream `assoc_type` filter.

    The OIDC backend stores the random `state` of each login in `assoc_type`,
    so filtering on it lists one entry per pending login.
    """

    list_filter = ()
