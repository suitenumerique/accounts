"""Factories for the users app."""

import factory

from core.factories import UserFactory

from authentication.factories import IdentityProviderUserFactory
from users.models import IdentityTransfer


class IdentityTransferFactory(factory.django.DjangoModelFactory):
    """Factory for the trace of an identity transfer."""

    class Meta:
        model = IdentityTransfer

    identity = factory.SubFactory(IdentityProviderUserFactory)
    from_user = factory.SubFactory(UserFactory)
    # The identity belongs to the target user since the transfer.
    to_user = factory.SelfAttribute("identity.user")
    author = factory.SubFactory(UserFactory, is_staff=True)
    reason = factory.Faker("sentence")
