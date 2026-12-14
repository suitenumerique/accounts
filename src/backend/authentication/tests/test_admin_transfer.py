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

    assert "Unknown identity." in response.content.decode()


def test_admin_identities_transfer_second_page_previews_the_confirmation(client):
    """A valid target user should show the confirmation page with the two
    users' information."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")

    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "Support ticket"}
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
    assert "Support ticket" in content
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


def test_admin_identities_transfer_page_refuses_its_own_user(client):
    """The identity's own user should be refused on the transfer page."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()

    response = client.post(
        _transfer_url(identity),
        {"to_user": identity.user.email, "reason": "ticket"},
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_form.html"
    )
    assert "can&#x27;t be transferred to its own user" in response.content.decode()
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_page_refuses_inactive_user(client):
    """An inactive target user should be refused on the transfer page."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    target = UserFactory(is_active=False)

    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "ticket"}
    )

    assert response.status_code == 200
    assert "The target user must be active." in response.content.decode()
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_confirms(client):
    """Confirming should transfer the identity and redirect to the target's identities."""
    admin_user = UserFactory(is_staff=True, is_superuser=True)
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
    assert transfer.provider == identity.provider
    assert transfer.uid == identity.uid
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
    assert all("has been transferred" in entry.change_message for entry in entries)


def test_admin_identities_transfer_requires_the_permission(client):
    """A staff user without the transfer permission should be refused everywhere."""
    client.force_login(UserFactory(is_staff=True))
    identity = IdentityProviderUserFactory()

    response = client.get(_transfer_url(identity))

    assert response.status_code == 403
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_with_granted_permission(client):
    """A staff user with the granted permission should transfer like a superuser."""
    staff_user = UserFactory(is_staff=True)
    staff_user.user_permissions.add(
        Permission.objects.get(codename="transfer_identity")
    )
    client.force_login(staff_user)
    identity = IdentityProviderUserFactory()
    target = UserFactory(email="target@example.com")

    response = client.get(_transfer_url(identity))

    assert response.status_code == 200
    assert "target@example.com" not in response.content.decode()

    # First step: the target user is typed as an email.
    response = client.post(
        _transfer_url(identity), {"to_user": target.email, "reason": "Support ticket"}
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_confirm.html"
    )

    # Second step: the confirmation resubmits the target user by pk.
    response = client.post(
        _transfer_url(identity),
        {
            "to_user": target.pk,
            "from_user": identity.user_id,
            "reason": "Support ticket",
            "confirm": "1",
        },
    )

    assert response.status_code == 302
    identity.refresh_from_db()
    assert identity.user == target
    assert IdentityTransfer.objects.get(author=staff_user)


def test_admin_identities_transfer_confirm_refuses_the_email(client):
    """The confirmation should only accept the target user resubmitted by pk:
    the email may have been reassigned between the preview and the confirm."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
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
    assert (
        "The target user no longer exists or is inactive." in response.content.decode()
    )
    assert not IdentityTransfer.objects.exists()
    identity.refresh_from_db()
    assert identity.user != target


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
    assert (
        "The identity was transferred to another user since the preview"
        in response.content.decode()
    )
    identity.refresh_from_db()
    assert identity.user == other_user
    assert not IdentityTransfer.objects.exists()
