"""Schools, people and campaigns for the campaign tests."""

import itertools

from django.utils import timezone

from apps.accounts.models import LoginIdentity, LoginIdentityKind, User
from apps.billing.tests.base import verified_user
from apps.organizations.services import create_organization, provision_school
from apps.schools.models import Membership, SchoolType
from apps.schools.places import set_place

from ..models import Campaign

_numbers = itertools.count(1)


def school(name="BrightGate Academy", *, state="", lga="", school_type=SchoolType.SECONDARY, owner_email=None, owner_phone=""):
    """A school with its owner. Returns (school, owner membership)."""
    n = next(_numbers)
    owner = verified_user(owner_email or f"owner{n}@example.ng")
    if owner_phone:
        owner.phone = owner_phone
        owner.save(update_fields=["phone"])
    organization, _ = create_organization(actor=owner, name=f"{name} Group {n}")
    created, membership = provision_school(
        actor=owner, organization_id=organization.id, name=name, school_type=school_type, location="Somewhere"
    )
    if state or lga:
        set_place(created, state=state, lga=lga)
    return created, membership


def member(school, role, *, email=None, phone="", parent_phone=""):
    """Someone at the school in a role. parent_phone makes it a phone sign-in
    (a stand-in .invalid email, and the phone as their login identity)."""
    n = next(_numbers)
    if parent_phone:
        email = email or f"parent-{n}@phone.skulgen.invalid"
    user = User.objects.create_user(email or f"{role}{n}@example.ng", "a-long-test-password-1", phone=phone)
    if parent_phone:
        LoginIdentity.objects.create(
            user=user, kind=LoginIdentityKind.PARENT_PHONE, identifier=parent_phone,
            normalized_identifier="+234" + parent_phone[1:],
        )
    return Membership.objects.create(user=user, school=school, role=role)


def campaign(**fields) -> Campaign:
    unions = fields.pop("unions", [])
    schools = fields.pop("schools", [])
    defaults = {
        "title": "Pay for the year",
        "body": "Get two months free.",
        "audience_groups": ["owners", "leadership", "staff", "parents", "students"],
        "status": "sent",
        "effective_from": timezone.now() - timezone.timedelta(minutes=1),
    }
    defaults.update(fields)
    made = Campaign.objects.create(**defaults)
    made.unions.set(unions)
    made.schools.set(schools)
    return made
