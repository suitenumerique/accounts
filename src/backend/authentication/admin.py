"""Admin classes and registrations for the authentication app."""

import json
from logging import getLogger

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.admin.utils import unquote
from django.contrib.auth.decorators import permission_required
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from social_core.backends.utils import get_backend
from social_core.exceptions import MissingBackend
from social_django.admin import AssociationOption
from social_django.models import Association

from core.admin import ReadOnlyAdminMixin
from core.utils.urls import add_query_params

from authentication.models import IdentityProviderUser, SignIn
from users.models import User
from users.transfer import (
    TransferConfirmForm,
    TransferError,
    TransferForm,
    transfer_identity,
)

logger = getLogger(__name__)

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
    change_form_template = "admin/authentication/identityprovideruser/change_form.html"

    def get_urls(self):
        """Add the transfer page of an identity provider user."""
        urls = super().get_urls()
        return [
            path(
                "<path:object_id>/transfer/",
                self.admin_site.admin_view(self.transfer_view),
                name="authentication_identityprovideruser_transfer",
            ),
            *urls,
        ]

    @method_decorator(
        permission_required("authentication.transfer_identity", raise_exception=True)
    )
    def transfer_view(self, request, object_id):
        """Ask for the target user, show the confirmation, then transfer.

        Step 1: load the identity.
        Step 2: the target selection form. On a valid POST, show the
        confirmation page.
        Step 3: on POST with `confirm`, transfer. The confirmation page
        resubmits the target and the former users by pk, which pins them
        between the preview and the confirmation.
        """
        identity = self.get_object(request, unquote(object_id))
        changelist_url = reverse("admin:authentication_identityprovideruser_changelist")
        if identity is None:
            self.message_user(request, _("Unknown identity."), messages.ERROR)
            return HttpResponseRedirect(changelist_url)

        # Step 3, a POST with `confirm` comes from the confirmation page and must not
        # go through the selection form.
        if request.method == "POST" and "confirm" in request.POST:
            confirm_form = TransferConfirmForm(request.POST, identity=identity)
            if confirm_form.is_valid():
                try:
                    transfer = transfer_identity(
                        identity,
                        confirm_form.cleaned_data["to_user"],
                        from_user_pk=confirm_form.cleaned_data["from_user"],
                        author=request.user,
                        reason=confirm_form.cleaned_data["reason"],
                    )
                except TransferError as error:
                    logger.warning(
                        "Transfer of the identity %s refused: %s", identity.pk, error
                    )
                    # Bound to empty data: `add_error` requires `cleaned_data`.
                    form = TransferForm({}, identity=identity)
                    form.add_error("to_user", str(error))
                else:
                    message = _(
                        "The identity %(identity)s has been transferred "
                        "from %(from_user)s to %(to_user)s."
                    ) % {
                        "identity": identity,
                        "from_user": transfer.from_user.email,
                        "to_user": transfer.to_user.email,
                    }
                    # Trace the transfer in every admin history it
                    # concerns: the identity (IdentityProviderUser), the
                    # source user and the target user.
                    # First, a `CHANGE` entry in the admin history of the
                    # transferred identity. The transfer itself is traced
                    # by the `IdentityTransfer` record and the logs.
                    self.log_change(request, identity, message)
                    # Then, a `CHANGE` entry in the admin history of each
                    # user: an admin opening a user page sees the
                    # transfer in history.
                    LogEntry.objects.log_actions(
                        user_id=request.user.pk,
                        queryset=User.objects.filter(
                            pk__in=[transfer.from_user.pk, transfer.to_user.pk]
                        ),
                        action_flag=CHANGE,
                        change_message=str(message),
                    )
                    self.message_user(request, message, messages.SUCCESS)
                    return HttpResponseRedirect(
                        add_query_params(
                            changelist_url,
                            {
                                # The lookup filters the list, and `q` shows the
                                # target user in the search input, so the filtered
                                # results are understandable at a glance.
                                "user__id__exact": transfer.to_user.pk,
                                "q": transfer.to_user.email,
                            },
                        )
                    )
            else:
                # Back to the target selection, with the confirmation errors.
                # Bound to empty data: `add_error` requires `cleaned_data`.
                form = TransferForm({}, identity=identity)
                for errors in confirm_form.errors.values():
                    for error in errors:
                        form.add_error("to_user", error)
        else:
            # Step 2: the target selection form.
            form = TransferForm(
                request.POST if request.method == "POST" else None, identity=identity
            )

        if form.is_valid():
            # Step 2 (valid selection): the confirmation page with the two users.
            target = form.cleaned_data["to_user"]
            return TemplateResponse(
                request,
                "admin/authentication/identityprovideruser/transfer_confirm.html",
                {
                    **self.admin_site.each_context(request),
                    "title": _("Confirm the transfer"),
                    "opts": self.model._meta,  # noqa: SLF001
                    "form": form,
                    "identity": identity,
                    # The claims of the identity to check
                    # email and the sub returned by the provider.
                    "claims": self.claims(identity),
                    "target": target,
                    # The identities of the target user for the same provider
                    # are not a problem, but the support should know them.
                    "same_provider_identities": target.identity_providers.filter(
                        provider=identity.provider
                    ).exclude(pk=identity.pk),
                    # Number of identities the former user keeps after the
                    # transfer, i.e. without the transferred one.
                    "from_user_remaining_identities": identity.user.identity_providers.exclude(
                        pk=identity.pk
                    ).count(),
                    # Number of identities the target user has after the
                    # transfer: its own plus the transferred one, which
                    # never belonged to them. The exclusion is defensive.
                    "to_user_total_identities": target.identity_providers.exclude(
                        pk=identity.pk
                    ).count()
                    + 1,
                },
            )

        return TemplateResponse(
            request,
            "admin/authentication/identityprovideruser/transfer_form.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Transfer to another user"),
                "opts": self.model._meta,  # noqa: SLF001
                "form": form,
                "identity": identity,
                "claims": self.claims(identity),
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
