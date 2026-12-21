"""Closing (terminating) a school or a whole SkulGen account, and reopening it.

SkulGen's own staff do this from the console. What closing means:

* Everyone at a closed school loses access at once: every request for it is
  refused (``apps.core.permissions``), it drops off their account, and signing
  in tells them it was closed instead of failing silently.
* Billing stops: closed schools are not counted, metered or invoiced, and a
  closed account's subscription is set to Cancelled.
* Nothing is erased. Every record the school kept stays as it was, and
  reopening gives everyone their access back exactly as before.

Closing an account closes every school it runs. Closing an account's last open
school can close the account with it (the operator chooses), so its owner
cannot simply start another school under it.
"""

from django.db import transaction
from django.utils import timezone

from apps.billing.models import SubscriptionStatus
from apps.billing.services import admin_set_status, ensure_organization_subscription
from apps.schools.models import Membership, School

from .models import Organization, OrganizationAuditEvent, OrganizationMembership

SUPPORT_EMAIL = "hello@skulgen.com"
REASON_MAX_LENGTH = 500
_SOURCE = "console_closure"


class ClosureError(ValueError):
    """The close or reopen cannot be done as asked; the message says why."""


def _clean_reason(reason) -> str:
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise ClosureError("Say why it is being closed. The reason is kept in its history.")
    if len(reason) > REASON_MAX_LENGTH:
        raise ClosureError(f"Keep the reason under {REASON_MAX_LENGTH} characters.")
    return reason


def _audit(organization, *, actor, action, school=None, detail=None):
    if organization is None:
        return
    OrganizationAuditEvent.objects.create(
        organization=organization,
        actor=actor,
        action=action,
        target_type="school" if school is not None else "organization",
        target_id=str(school.id if school is not None else organization.id),
        detail={"by": getattr(actor, "email", ""), **(detail or {})},
    )


def _mark_school_closed(school: School, *, actor, reason: str, at) -> None:
    school.is_active = False
    school.closed_at = at
    school.closed_reason = reason
    school.closed_by = actor
    school.save(update_fields=["is_active", "closed_at", "closed_reason", "closed_by"])


def _mark_school_open(school: School) -> None:
    school.is_active = True
    school.closed_at = None
    school.closed_reason = ""
    school.closed_by = None
    school.save(update_fields=["is_active", "closed_at", "closed_reason", "closed_by"])


def _close_organization_row(organization: Organization, *, actor, reason: str, at, schools: list) -> None:
    subscription = ensure_organization_subscription(organization)
    organization.subscription_status_before_close = subscription.status
    organization.is_active = False
    organization.closed_at = at
    organization.closed_reason = reason
    organization.closed_by = actor
    organization.save(
        update_fields=[
            "is_active", "closed_at", "closed_reason", "closed_by",
            "subscription_status_before_close", "updated_at",
        ]
    )
    if subscription.status != SubscriptionStatus.CANCELLED:
        admin_set_status(subscription, SubscriptionStatus.CANCELLED, actor_user=actor, source=_SOURCE)
    _audit(
        organization,
        actor=actor,
        action="organization_closed",
        detail={
            "reason": reason,
            "schools": [{"id": str(school.id), "name": school.name} for school in schools],
            "subscriptionStatusBefore": organization.subscription_status_before_close,
        },
    )


def is_last_open_school(school: School) -> bool:
    """Whether closing this school would leave its account running no school."""
    organization = school.organization
    if organization is None or not organization.is_active or not school.is_active:
        return False
    return not organization.schools.filter(is_active=True).exclude(pk=school.pk).exists()


@transaction.atomic
def close_school(school: School, *, actor, reason, close_account_if_last: bool = True) -> bool:
    """Close one school. Returns True if its account was closed with it (it was
    the account's last open school and ``close_account_if_last`` was set)."""
    reason = _clean_reason(reason)
    school = School.objects.select_for_update().select_related("organization").get(pk=school.pk)
    if not school.is_active:
        raise ClosureError(f"{school.name} is already closed.")
    organization = school.organization
    closes_account = close_account_if_last and is_last_open_school(school)
    now = timezone.now()
    _mark_school_closed(school, actor=actor, reason=reason, at=now)
    _audit(organization, actor=actor, action="school_closed", school=school,
           detail={"reason": reason, "name": school.name})
    if closes_account:
        organization = Organization.objects.select_for_update().get(pk=organization.pk)
        _close_organization_row(organization, actor=actor, reason=reason, at=now, schools=[school])
    return closes_account


@transaction.atomic
def close_organization(organization: Organization, *, actor, reason) -> list[School]:
    """Close a whole account and every school it still runs. Returns those schools."""
    reason = _clean_reason(reason)
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    if not organization.is_active:
        raise ClosureError(f"{organization.name} is already closed.")
    now = timezone.now()
    schools = list(organization.schools.select_for_update().filter(is_active=True).order_by("name"))
    for school in schools:
        _mark_school_closed(school, actor=actor, reason=reason, at=now)
    _close_organization_row(organization, actor=actor, reason=reason, at=now, schools=schools)
    return schools


@transaction.atomic
def reopen_school(school: School, *, actor) -> None:
    """Reopen one school of an account that is itself open."""
    school = School.objects.select_for_update().select_related("organization").get(pk=school.pk)
    if school.is_active:
        raise ClosureError(f"{school.name} is already open.")
    organization = school.organization
    if organization is not None and not organization.is_active:
        raise ClosureError(f"The {organization.name} account is closed. Reopen the account instead.")
    closed_reason = school.closed_reason
    _mark_school_open(school)
    _audit(organization, actor=actor, action="school_reopened", school=school,
           detail={"name": school.name, "closedReason": closed_reason})


@transaction.atomic
def reopen_organization(organization: Organization, *, actor) -> list[School]:
    """Reopen an account, every school that was closed together with it, and the
    subscription status it had. Schools closed on their own before stay closed.
    Returns the schools reopened."""
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    if organization.is_active:
        raise ClosureError(f"{organization.name} is already open.")
    # Which schools closed with it is read from what closing recorded, never
    # guessed from timestamps: two closings can share one clock tick.
    closing = (
        OrganizationAuditEvent.objects.filter(organization=organization, action="organization_closed")
        .order_by("-at", "-id")
        .first()
    )
    closed_with_it = [entry.get("id") for entry in (closing.detail.get("schools") or [])] if closing else []
    schools = list(
        organization.schools.select_for_update()
        .filter(is_active=False, id__in=[school_id for school_id in closed_with_it if school_id])
        .order_by("name")
    )
    for school in schools:
        _mark_school_open(school)
    restore_status = organization.subscription_status_before_close
    closed_reason = organization.closed_reason
    organization.is_active = True
    organization.closed_at = None
    organization.closed_reason = ""
    organization.closed_by = None
    organization.subscription_status_before_close = ""
    organization.save(
        update_fields=[
            "is_active", "closed_at", "closed_reason", "closed_by",
            "subscription_status_before_close", "updated_at",
        ]
    )
    subscription = ensure_organization_subscription(organization)
    if (
        restore_status in SubscriptionStatus.values
        and restore_status != SubscriptionStatus.CANCELLED
        and subscription.status == SubscriptionStatus.CANCELLED
    ):
        admin_set_status(subscription, restore_status, actor_user=actor, source=_SOURCE)
    _audit(
        organization,
        actor=actor,
        action="organization_reopened",
        detail={
            "closedReason": closed_reason,
            "schools": [{"id": str(school.id), "name": school.name} for school in schools],
            "subscriptionStatusRestored": subscription.status,
        },
    )
    return schools


def closed_access_message(user, *, school_id=None) -> str | None:
    """What to tell someone whose access ended because SkulGen closed their school
    or account, or None when that is not why.

    With ``school_id``: about that one school. Without: at sign-in, only when
    everything the person belonged to has been closed (anyone with an open school
    or account still signs in as usual).
    """
    memberships = Membership.objects.filter(user=user, is_active=True)
    if school_id is not None:
        membership = (
            memberships.filter(school_id=school_id, school__is_active=False, school__closed_at__isnull=False)
            .select_related("school")
            .first()
        )
        if membership is None:
            return None
        return _closed_message(membership.school.name)

    if user.is_staff:
        return None
    if memberships.filter(school__is_active=True).exists():
        return None
    owned = OrganizationMembership.objects.filter(user=user, is_active=True)
    if owned.filter(organization__is_active=True).exists():
        return None
    closed_school = (
        memberships.filter(school__is_active=False, school__closed_at__isnull=False)
        .select_related("school")
        .order_by("-school__closed_at")
        .first()
    )
    if closed_school is not None:
        return _closed_message(closed_school.school.name)
    closed_account = (
        owned.filter(organization__is_active=False, organization__closed_at__isnull=False)
        .select_related("organization")
        .order_by("-organization__closed_at")
        .first()
    )
    if closed_account is not None:
        return _closed_message(closed_account.organization.name)
    return None


def _closed_message(name: str) -> str:
    return (
        f"{name}'s SkulGen account has been closed, so it can no longer be used. "
        f"If you think this is a mistake, speak to the school or email {SUPPORT_EMAIL}."
    )
