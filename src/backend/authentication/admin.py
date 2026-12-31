"""Admin classes and registrations for the authentication app."""

import json

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from social_core.backends.utils import get_backend
from social_core.exceptions import MissingBackend
from social_django.admin import AssociationOption
from social_django.models import Association

from core.admin import ReadOnlyAdminMixin
from core.utils.urls import add_query_params

from authentication.forms import TransferConfirmForm, TransferForm
from authentication.models import IdentityProviderUser, SignIn
from users.transfer import transfer_identity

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

    def get_urls(self):
        """Add the transfer page of an identity provider user."""
        return [
            path(
                "<uuid:object_id>/transfer/",
                self.admin_site.admin_view(self.transfer_view),
                name="authentication_identityprovideruser_transfer",
            ),
            *super().get_urls(),
        ]

    def transfer_view(self, request, object_id):
        """Ask for the target user, show the confirmation page, then transfer."""
        # The transfer permission is not enough: the pages also show the identity,
        # its claims and both users.
        if not (
            self.has_view_permission(request)
            and request.user.has_perm("users.view_user")
            and request.user.has_perm("authentication.transfer_identity")
        ):
            raise PermissionDenied
        identity = get_object_or_404(IdentityProviderUser, pk=object_id)

        if "confirm" in request.POST:
            return self._confirm_transfer(request, identity)

        form = TransferForm(request.POST or None, identity=identity)
        if form.is_valid():
            target = form.cleaned_data["to_user"]
            return self._render_transfer_page(
                request,
                "admin/authentication/identityprovideruser/transfer_confirm.html",
                identity,
                form,
                title=_("Confirm the transfer"),
                confirm_form=TransferConfirmForm(
                    initial={
                        "to_user": target.pk,
                        "from_user": identity.user_id,
                        "reason": form.cleaned_data["reason"],
                    },
                    identity=identity,
                ),
                target=target,
                # The identities of the target user for the same provider
                # are not a problem, but the support should know them.
                same_provider_identities=target.identity_providers.filter(
                    provider=identity.provider
                ),
                # Without the transferred one.
                from_user_remaining_identities=identity.user.identity_providers.exclude(
                    pk=identity.pk
                ).count(),
                # With the transferred one.
                to_user_total_identities=target.identity_providers.count() + 1,
            )

        return self._render_transfer_page(
            request,
            "admin/authentication/identityprovideruser/transfer_form.html",
            identity,
            form,
            title=_("Transfer to another user"),
            adminform=helpers.AdminForm(
                form,
                [(None, {"fields": ["to_user", "reason"]})],
                {},
                model_admin=self,
            ),
        )

    def _confirm_transfer(self, request, identity):
        """Transfer the identity, or go back to the transfer page with the errors."""
        form = TransferConfirmForm(request.POST, identity=identity)
        if form.is_valid():
            try:
                # The transfer and its admin histories are saved together.
                with transaction.atomic():
                    transfer = transfer_identity(
                        identity,
                        form.cleaned_data["to_user"],
                        author=request.user,
                        reason=form.cleaned_data["reason"],
                    )
                    self._log_transfer(request, transfer)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                message = _(
                    "The identity %(identity)s has been transferred "
                    "from %(from_user)s to %(to_user)s."
                ) % {
                    "identity": identity,
                    "from_user": transfer.from_user.email,
                    "to_user": transfer.to_user.email,
                }
                self.message_user(request, message, messages.SUCCESS)
                return redirect(
                    "admin:authentication_identityprovideruser_change", identity.pk
                )

        for errors in form.errors.values():
            for error in errors:
                self.message_user(request, error, messages.ERROR)
        return redirect(
            "admin:authentication_identityprovideruser_transfer", identity.pk
        )

    def _log_transfer(self, request, transfer):
        """Trace a transfer in the admin histories of the identity and of both users."""
        # The admin histories only name the objects by their pk, and the
        # `IdentityTransfer` record holds the details.
        message = _(
            "The identity %(identity)s has been transferred from the "
            "user %(from_user)s to the user %(to_user)s (identity "
            "transfer %(transfer)s)."
        ) % {
            "identity": transfer.identity.pk,
            "from_user": transfer.from_user.pk,
            "to_user": transfer.to_user.pk,
            "transfer": transfer.pk,
        }
        for obj in (transfer.identity, transfer.from_user, transfer.to_user):
            self.log_change(request, obj, message)

    def _render_transfer_page(self, request, template, identity, form, **context):
        """Render a page of the transfer, with the context common to both pages."""
        return TemplateResponse(
            request,
            template,
            {
                **self.admin_site.each_context(request),
                "opts": self.opts,
                "form": form,
                "identity": identity,
                "claims": self.claims(identity),
                **context,
            },
        )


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
