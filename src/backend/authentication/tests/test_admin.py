"""Tests for the Django admin login."""

from django.contrib import admin
from django.urls import reverse

from social_django.models import Association

from core.factories import UserFactory

from authentication.factories import SignInFactory
from authentication.models import SignInStatus


def test_admin_login_with_wrong_password_does_not_crash(client):
    """A failed login on the Django admin must display the form, not a 500 error."""
    response = client.post(
        reverse("admin:login"),
        {"username": "unknown@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 200
    assert response.context["form"].non_field_errors()


def test_association_admin_has_no_assoc_type_filter():
    """The association admin must not filter on `assoc_type`, which holds OIDC states."""
    assert admin.site.get_model_admin(Association).list_filter == ()


def test_sign_in_admin_lists_the_user_sign_ins(client):
    """The user page should link to its sign-ins, most recent first."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    user = UserFactory()
    first = SignInFactory(user=user)
    last = SignInFactory(user=user, status=SignInStatus.FAILURE)
    SignInFactory()

    response = client.get(reverse("admin:users_user_change", args=[user.pk]))
    sign_ins_url = (
        f"{reverse('admin:authentication_signin_changelist')}?user__id__exact={user.pk}"
    )
    assert sign_ins_url in response.content.decode()

    response = client.get(sign_ins_url)
    assert response.status_code == 200
    assert list(response.context["cl"].result_list) == [last, first]
