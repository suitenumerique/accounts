"""Tests for the transfer of an identity provider user in the Django admin."""

from unittest import mock

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Permission
from django.urls import reverse

import pytest
from pytest_django.asserts import assertRedirects  # pylint: disable=no-name-in-module

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory
from users.models import IdentityTransfer


def _transfer_url(identity):
    """Return the transfer page URL of the identity."""
    return reverse(
        "admin:authentication_identityprovideruser_transfer", args=[identity.pk]
    )


def _change_url(identity):
    """Return the admin page URL of the identity."""
    return reverse(
        "admin:authentication_identityprovideruser_change", args=[identity.pk]
    )


def _staff_user_with_permissions(*permissions):
    """Return a staff user with the given permissions only."""
    user = UserFactory(is_staff=True)
    user.user_permissions.add(*Permission.objects.filter(codename__in=permissions))
    return user


def _confirm_data(identity, target):
    """Return the data posted by the confirmation page."""
    return {
        "to_user": target.pk,
        "from_user": identity.user_id,
        "reason": "Support ticket",
        "confirm": "1",
    }


def test_admin_identities_change_page_shows_the_transfer_button(client):
    """The identity page should link to the transfer page for a user
    with all the needed permissions."""
    client.force_login(
        _staff_user_with_permissions(
            "view_identityprovideruser", "view_user", "transfer_identity"
        )
    )
    identity = IdentityProviderUserFactory()

    response = client.get(_change_url(identity))

    assert _transfer_url(identity) in response.content.decode()


def test_admin_identities_change_page_hides_the_transfer_button(client):
    """The identity page should not link to the transfer page without the permission."""
    client.force_login(
        _staff_user_with_permissions("view_identityprovideruser", "view_user")
    )
    identity = IdentityProviderUserFactory()

    response = client.get(_change_url(identity))

    assert response.status_code == 200
    assert _transfer_url(identity) not in response.content.decode()


def test_admin_identities_transfer_not_allowed(client):
    """Only the staff users allowed to transfer should display the transfer page and
    confirm a transfer."""
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    url = _transfer_url(identity)
    data = _confirm_data(identity, UserFactory())
    login_url = f"{reverse('admin:login')}?next={url}"

    # An anonymous user is sent to the admin login
    assertRedirects(client.get(url), login_url)
    assertRedirects(client.post(url, data), login_url)

    # So is a user who is not staff
    client.force_login(UserFactory(is_staff=False))
    assertRedirects(client.get(url), login_url)
    assertRedirects(client.post(url, data), login_url)

    # A staff user without the permissions is refused
    client.force_login(UserFactory(is_staff=True))
    assert client.get(url).status_code == 403
    assert client.post(url, data).status_code == 403

    # Nothing was transferred
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


@pytest.mark.parametrize(
    "missing", ["view_identityprovideruser", "view_user", "transfer_identity"]
)
def test_admin_identities_transfer_requires_the_permissions(client, missing):
    """A staff user missing one of the permissions should be refused."""
    permissions = {"view_identityprovideruser", "view_user", "transfer_identity"}
    client.force_login(_staff_user_with_permissions(*(permissions - {missing})))
    identity = IdentityProviderUserFactory()
    from_user = identity.user

    response = client.post(
        _transfer_url(identity), _confirm_data(identity, UserFactory())
    )

    assert response.status_code == 403
    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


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
    """An unknown identity should not be found."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))

    response = client.get(_transfer_url(IdentityProviderUserFactory.build()))

    assert response.status_code == 404


def test_admin_identities_transfer_second_page_previews_the_confirmation(client):
    """A valid target user should show the confirmation page with the two
    users' information."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory(user__full_name="Jane Doe")
    from_user = identity.user
    target = UserFactory(email="target@example.com", full_name="Jane Smith")

    response = client.post(
        _transfer_url(identity),
        {"to_user": target.pk, "reason": "Support ticket\nSecond line"},
    )

    assert response.status_code == 200
    assert (
        response.template_name
        == "admin/authentication/identityprovideruser/transfer_confirm.html"
    )
    content = response.content.decode()
    assert "target@example.com" in content
    assert str(target.sub) in content
    assert str(target.pk) in content
    assert "Jane Smith" in content
    assert from_user.email in content
    assert str(from_user.sub) in content
    assert str(from_user.pk) in content
    assert "Jane Doe" in content
    assert "Support ticket<br>Second line" in content
    # Nothing changes: this is only a confirmation page.
    assert not IdentityTransfer.objects.exists()
    identity.refresh_from_db()
    assert identity.user == from_user


def test_admin_identities_transfer_page_warns_on_same_provider(client):
    """The confirmation page should warn when the target user already has an identity."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory(uid="a-sub")
    target = IdentityProviderUserFactory(uid="b-sub").user

    response = client.post(
        _transfer_url(identity), {"to_user": target.pk, "reason": "ticket"}
    )

    content = response.content.decode()
    assert "already has an identity for this identity provider" in content
    assert "b-sub" in content
    # The target keeps its own identity and receives the transferred one.
    assert "2 identities." in content


def test_admin_identities_transfer_confirms(client):
    """Confirming should transfer the identity, redirect to its page and trace the
    transfer in the admin histories."""
    admin_user = _staff_user_with_permissions(
        "view_identityprovideruser", "view_user", "transfer_identity"
    )
    client.force_login(admin_user)
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(email="target@example.com")

    response = client.post(
        _transfer_url(identity), _confirm_data(identity, target), follow=True
    )

    assert response.redirect_chain == [(_change_url(identity), 302)]
    content = response.content.decode()
    assert (
        f"has been transferred from {from_user.email} to target@example.com." in content
    )
    identity.refresh_from_db()
    assert identity.user == target
    transfer = IdentityTransfer.objects.get()
    assert transfer.author == admin_user
    assert transfer.reason == "Support ticket"

    # The transfer appears in the admin history of the identity and of both users.
    entries = LogEntry.objects.filter(action_flag=CHANGE)
    assert {(entry.content_type.model, entry.object_id) for entry in entries} == {
        ("identityprovideruser", str(identity.pk)),
        ("user", str(from_user.pk)),
        ("user", str(target.pk)),
    }
    # The admin histories name the identity, the users and the transfer by
    # their pk only.
    assert {entry.change_message for entry in entries} == {
        f"The identity {identity.pk} has been transferred from the user "
        f"{from_user.pk} to the user {target.pk} (identity transfer {transfer.pk})."
    }


def test_admin_identities_transfer_is_cancelled_without_its_histories(client):
    """The identity should not be transferred when the admin histories can't be saved."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user

    with (
        mock.patch.object(LogEntry.objects, "log_actions", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        client.post(_transfer_url(identity), _confirm_data(identity, UserFactory()))

    identity.refresh_from_db()
    assert identity.user == from_user
    assert not IdentityTransfer.objects.exists()


def test_admin_identities_transfer_confirm_refuses_a_staff_user(client):
    """A staff target user should send back to the transfer form with the error, even
    for a superuser."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    identity = IdentityProviderUserFactory()
    from_user = identity.user
    target = UserFactory(is_staff=True)

    response = client.post(
        _transfer_url(identity), _confirm_data(identity, target), follow=True
    )

    assert response.redirect_chain == [(_transfer_url(identity), 302)]
    assert (
        "An identity can&#x27;t be transferred from or to a staff user."
        in response.content.decode()
    )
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
        _transfer_url(identity), {"to_user": target.pk, "reason": "Support ticket"}
    )
    assert f'name="from_user" value="{previewed_user.pk}"' in response.content.decode()

    data = _confirm_data(identity, target)

    # Meanwhile, another admin transfers the identity to another user.
    other_user = UserFactory()
    identity.user = other_user
    identity.save()

    response = client.post(_transfer_url(identity), data, follow=True)

    assert response.redirect_chain == [(_transfer_url(identity), 302)]
    assert (
        "The identity was transferred to another user since the preview"
        in response.content.decode()
    )
    identity.refresh_from_db()
    assert identity.user == other_user
    assert not IdentityTransfer.objects.exists()
