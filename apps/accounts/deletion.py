"""Deleting a SkulGen account, at the account holder's own request.

What "deleted" means here:

* The login stops existing. The email address, name, password, extra login
  IDs (admission number, parent phone), push tokens and every open session are
  removed, and the row that is left is an unusable, unnamed placeholder. The
  original email address is free to register again.
* The person's roles are switched off everywhere (school memberships and
  organization memberships), and a staff login is unlinked from its staff
  record the same way a school owner would unlink it.
* A school's own records are **not** erased. A staff file, a student's
  results, a fee ledger - those belong to the school, which keeps them under
  its own obligations. The placeholder row exists only so that history
  ("marked by", "approved by") still points at something.

One case is refused: the only owner of an organization that still runs active
schools. Deleting that account would leave real schools with nobody able to
manage or pay for them, so the owner first hands the organization to someone
else or has it closed.
"""

import uuid

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.organizations.models import OrganizationMembership, OrganizationRole
from apps.schools.models import Membership

from .models import DeviceToken, LoginIdentity

SUPPORT_EMAIL = "hello@skulgen.com"


class AccountDeletionBlocked(APIException):
    status_code = 409
    default_code = "account_deletion_blocked"
    default_detail = "This account cannot be deleted yet."


def _sole_owner_blockers(user) -> list[str]:
    """Names of organizations this person alone owns that still run a school."""
    names = []
    owned = OrganizationMembership.objects.select_related("organization").filter(
        user=user, role=OrganizationRole.OWNER, is_active=True, organization__is_active=True,
    )
    for membership in owned:
        organization = membership.organization
        has_other_owner = (
            OrganizationMembership.objects.filter(
                organization=organization, role=OrganizationRole.OWNER, is_active=True, user__is_active=True,
            )
            .exclude(user=user)
            .exists()
        )
        if not has_other_owner and organization.schools.filter(is_active=True).exists():
            names.append(organization.name)
    return names


def check_can_delete(user) -> None:
    if user.is_staff or user.is_superuser:
        raise AccountDeletionBlocked(
            f"SkulGen operator accounts are removed by SkulGen itself. Email {SUPPORT_EMAIL}."
        )
    blockers = _sole_owner_blockers(user)
    if blockers:
        listed = ", ".join(blockers)
        raise AccountDeletionBlocked(
            f"You are the only owner of {listed}, which still runs at least one school. "
            f"Email {SUPPORT_EMAIL} to hand it to another owner or close it, then delete your account."
        )


def _unlink_staff_logins(user) -> None:
    # Imported here: apps.invitations imports from apps.accounts at module load.
    from apps.invitations.models import StaffLink
    from apps.invitations.service import InvitationError
    from apps.invitations.unlink import unlink

    links = StaffLink.objects.select_related("membership", "school").filter(membership__user=user)
    for link in list(links):
        try:
            unlink(link.school, link.staff_id, by=link.membership)
        except InvitationError:
            # Already unlinked by someone else in the meantime: nothing left to do.
            continue


@transaction.atomic
def delete_account(user, password) -> None:
    """Delete ``user``'s account. ``password`` proves it is really them."""
    if not isinstance(password, str) or not password or not user.check_password(password):
        raise ValidationError({"password": "That password is not correct."})
    check_can_delete(user)

    _unlink_staff_logins(user)
    Membership.objects.filter(user=user).update(is_active=False)

    # An organization nobody else owns and that runs no school has no one left
    # to belong to, so it closes with the account.
    for membership in OrganizationMembership.objects.select_related("organization").filter(
        user=user, role=OrganizationRole.OWNER, is_active=True,
    ):
        organization = membership.organization
        others = OrganizationMembership.objects.filter(
            organization=organization, role=OrganizationRole.OWNER, is_active=True, user__is_active=True,
        ).exclude(user=user)
        if not others.exists() and organization.is_active:
            organization.is_active = False
            organization.save(update_fields=["is_active", "updated_at"])
    OrganizationMembership.objects.filter(user=user).update(is_active=False)

    LoginIdentity.objects.filter(user=user).delete()
    DeviceToken.objects.filter(user=user).delete()
    for token in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=token)

    user.email = f"deleted-{uuid.uuid4().hex}@deleted.skulgen.invalid"
    user.first_name = "Deleted"
    user.last_name = "account"
    user.set_unusable_password()
    user.is_active = False
    user.must_change_password = False
    user.credential_version += 1
    user.email_verified_at = None
    user.email_verification_code_hash = ""
    user.email_verification_expires_at = None
    user.email_verification_sent_at = None
    user.email_verification_attempts = 0
    user.password_reset_code_hash = ""
    user.password_reset_expires_at = None
    user.password_reset_sent_at = None
    user.password_reset_attempts = 0
    user.phone = ""
    user.marketing_emails = False
    user.marketing_sms = False
    user.deleted_at = timezone.now()
    user.save()
