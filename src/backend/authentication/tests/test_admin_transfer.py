"""Tests for the transfer of an identity provider user in the Django admin."""

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Permission
from django.urls import reverse

import pytest

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory
from users.models import IdentityTransfer

pytestmark = pytest.mark.django_db


def _transfer_url(identity):
    """Return the transfer page URL of the identity."""
    return reverse(
        "admin:authentication_identityprovideruser_transfer", args=[identity.pk]
    )


def _staff_user(*codenames):
    """Return a staff user with the given permissions only."""
    user = UserFactory(is_staff=True)
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return user


def _transfer_steps(identity, target):
    """Return the requests of the transfer steps: the form, the preview and the
    confirmation."""
    url = _transfer_url(identity)
    return {
        "form": ("get", url, {}),
        "preview": ("post", url, {"to_user": target.email, "reason": "ticket"}),
        "confirm": (
            "post",
            url,
            {
                "to_user": target.pk,
                "from_user": identity.user_id,
                "reason": "ticket",
                "confirm": "1",
            },
        ),
    }


def test_admin_identities_transfer_first_page_displays_the_form(client):
    """The transfer page should describe the identity and ask for the target user."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory(
        uid="a-sub", extra_data={"given_name": "Jane", "usual_name": "Doe"}
    )

    response = client.get(_transfer_url(identity))

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    content = response.content.decode()
    assert "a-sub" in content
    assert identity.user.email in content
    assert "Jane" in content
    assert "Doe" in content
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_page_unknown_identity(client):
    """An unknown identity should redirect to the identities list."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))

    response = client.get(
        reverse(
            "admin:authentication_identityprovideruser_transfer",
            args=["00000000-0000-0000-0000-000000000000"],
        ),
        follow=True,
    )

    assert response.redirect_chain == [
        (reverse("admin:authentication_identityprovideruser_changelist"), 302)
    ]
    assert "Unknown identity." in response.content.decode()


def test_admin_identities_transfer_second_page_previews_the_confirmation(client):
    """A valid target user should show the confirmation page with the two
    users' information."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")

    response = client.post(
        _transfer_url(identity),
        {"to_user": target.email, "reason": "Support ticket\nSecond line"},
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_confirm.html"
    )
    content = response.content.decode()
    # Provide all details to avoid transfer mistakes.
    assert "target@example.com" in content
    assert str(target.sub) in content
    assert str(target.pk) in content
    assert from_user.email in content
    assert str(from_user.sub) in content
    assert str(from_user.pk) in content
    # The reason keeps its line breaks.
    assert "Support ticket<br>Second line" in content
    # Nothing changes: this is only a confirmation page.
    assert not IdentityTransfer.objects.exists()
    identity.refresh_from_db()
    assert identity.user == from_user


def test_admin_identities_transfer_page_warns_on_same_provider(client):
    """The confirmation page should simply warn when the target user already has an identity."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory(uid="a-sub")
    target = IdentityProviderUserFactory(uid="b-sub").user

    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "ticket"}
    )

    content = response.content.decode()
    assert "already has an identity for this identity provider" in content
    assert "b-sub" in content
    # The target keeps its own identity and receives the transferred one.
    assert "2 identities." in content


@pytest.mark.parametrize(
    "own_user, message",
    [
        pytest.param(
            True, "can&#x27;t be transferred to its own user", id="its_own_user"
        ),
        pytest.param(False, "The target user must be active.", id="inactive_user"),
    ],
)
def test_admin_identities_transfer_page_shows_the_form_errors(
    client, own_user, message
):
    """A refused target user should send back to the transfer form with the error.
    The refusals themselves are tested with the form."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    target = identity.user if own_user else UserFactory(is_active=False)

    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "ticket"}
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    assert message in response.content.decode()
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize("profile", ["superuser", "granted_staff"])
def test_admin_identities_transfer_confirms(client, profile):
    """Confirming should transfer the identity and redirect to the target's identities,
    for a superuser as for a staff user granted the transfer permission."""
    admin_user = (
        UserFactory(is_staff=True, is_superuser=True)
        if profile == "superuser"
        else _staff_user("view_identityprovideruser", "transfer_identity")
    )
    client.force_login(admin_user)
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")

    # First step: the target user is typed as an email, and the confirmation
    # page shows the two users' information.
    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "Support ticket"}
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_confirm.html"
    )

    # Second step: the confirmation resubmits the target user by pk. Follow
    # the redirect: it should land on the identities changelist where the
    # transferred identity is visible for the target user.
    response = client.post(
        _transfer_url(identity),
        {
            "to_user": target.pk,
            "from_user": from_user.pk,
            "reason": "Support ticket",
            "confirm": "1",
        },
        follow=True,
    )

    assert response.status_code == 200
    assert (
        response.resolver_match.view_name
        == "admin:authentication_identityprovideruser_changelist"
    )
    content = response.content.decode()
    assert identity.uid in content
    assert target.email in content
    identity.refresh_from_db()
    assert identity.user == target
    transfer = IdentityTransfer.objects.get()
    assert transfer.from_user == from_user
    assert transfer.to_user == target
    assert transfer.to_user_email == target.email
    assert transfer.identity == identity
    assert transfer.identity_provider == identity.provider
    assert transfer.identity_uid == identity.uid
    assert transfer.author == admin_user
    assert transfer.reason == "Support ticket"

    # The transfer appears in the admin history of the identity and of both users.
    entries = LogEntry.objects.filter(action_flag=CHANGE).order_by("object_id")
    assert entries.count() == 3
    assert {entry.object_id for entry in entries} == {
        str(identity.pk),
        str(from_user.pk),
        str(target.pk),
    }
    # The admin histories name the identity, the users and the transfer by
    # their pk only.
    assert {entry.change_message for entry in entries} == {
        f"The identity {identity.pk} has been transferred from the user "
        f"{from_user.pk} to the user {target.pk} (identity transfer {transfer.pk})."
    }


@pytest.mark.parametrize("step", ["form", "preview", "confirm"])
def test_admin_identities_transfer_requires_the_permission(client, step):
    """A staff user allowed to view and change the identities, but without the
    transfer permission, should be refused at every step, and nothing transferred."""
    client.force_login(
        _staff_user("view_identityprovideruser", "change_identityprovideruser")
    )
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")
    method, url, data = _transfer_steps(identity, target)[step]

    response = getattr(client, method)(url, data)

    assert response.status_code == 403
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()
    assert not LogEntry.objects.exists()


@pytest.mark.parametrize("step", ["form", "preview", "confirm"])
def test_admin_identities_transfer_requires_the_view_permission(client, step):
    """The transfer permission alone should not show the identity and its claims:
    a staff user who can't view the identities is refused at every step."""
    client.force_login(_staff_user("transfer_identity"))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")
    method, url, data = _transfer_steps(identity, target)[step]

    response = getattr(client, method)(url, data)

    assert response.status_code == 403
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize("logged_in", [False, True], ids=["anonymous", "not_staff"])
def test_admin_identities_transfer_requires_a_staff_user(client, logged_in):
    """The transfer permission alone should not transfer: a user who is not staff, or
    not logged in, is sent to the admin login. The admin site guards every step:
    the confirmation, which transfers, is enough to test."""
    if logged_in:
        user = UserFactory(is_staff=False)
        user.user_permissions.add(Permission.objects.get(codename="transfer_identity"))
        client.force_login(user)
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")
    _method, url, data = _transfer_steps(identity, target)["confirm"]

    response = client.post(url, data)

    assert response.status_code == 302
    assert response.url.startswith(reverse("admin:login"))
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_confirm_refuses_the_email(client):
    """The confirmation should only accept the target user resubmitted by pk:
    the email may have been reassigned between the preview and the confirm."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")

    response = client.post(
        _transfer_url(identity),
        {
            "to_user": target.email,
            "from_user": identity.user_id,
            "reason": "Support ticket",
            "confirm": "1",
        },
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    form = response.context["form"]
    assert form.errors == {
        "to_user": ["The target user no longer exists or is inactive."]
    }
    assert form["reason"].value() == "Support ticket"
    assert not IdentityTransfer.objects.exists()
    identity.refresh_from_db()
    assert identity.user == from_user


def test_admin_identities_transfer_confirm_shows_every_error(client):
    """An invalid confirmation should send back to the transfer form with all its
    errors, not only those of the target user."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory()

    response = client.post(
        _transfer_url(identity),
        {"to_user": target.pk, "reason": "Support ticket", "confirm": "1"},
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    # Only the confirmation error is shown, and the reason is kept.
    form = response.context["form"]
    assert form.errors == {"to_user": ["This field is required."]}
    assert form["reason"].value() == "Support ticket"
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_confirm_refuses_another_former_user(client):
    """An identity transferred to another user between the preview and the
    confirmation should not be moved: the admin never reviewed its new user."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    previewed_user = identity.user
    target = UserFactory(email="target@example.com")

    # The preview shows the former user, resubmitted by the confirmation.
    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "Support ticket"}
    )
    assert f'name="from_user" value="{previewed_user.pk}"' in response.content.decode()

    # Meanwhile, another admin transfers the identity to another user.
    other_user = UserFactory()
    identity.user = other_user
    identity.save()

    response = client.post(
        _transfer_url(identity),
        {
            "to_user": target.pk,
            "from_user": previewed_user.pk,
            "reason": "Support ticket",
            "confirm": "1",
        },
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    form = response.context["form"]
    assert list(form.errors) == ["to_user"]
    assert len(form.errors["to_user"]) == 1
    assert (
        "The identity was transferred to another user since the preview"
        in form.errors["to_user"][0]
    )
    assert form["reason"].value() == "Support ticket"
    identity.refresh_from_db()
    assert identity.user == other_user
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize("granted", [False, True], ids=["without", "with"])
def test_admin_identities_change_page_shows_the_transfer_button(client, granted):
    """The identity page links to the transfer page only for the users allowed to
    transfer."""
    client.force_login(
        _staff_user(
            "view_identityprovideruser", *(["transfer_identity"] if granted else [])
        )
    )
    identity = IdentityProviderUserFactory()

    response = client.get(
        reverse("admin:authentication_identityprovideruser_change", args=[identity.pk])
    )

    assert response.status_code == 200
    assert (_transfer_url(identity) in response.content.decode()) is granted
