"""Emails to the school that invited another. Sent after the change is saved; none of them ever raises.

  tell_referrer_joined     a school joined SkulGen with your invite code
  tell_referrer_rewarded   that school paid its first bill, so your free months (or discount) are ready
"""

import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from .models import Referral, ReferralProgram
from .referrals import referrer_text, site_link

logger = logging.getLogger(__name__)


def school_managers(school) -> list[str]:
    """The emails of the people who pay for this school: its account's owners and billing administrators (or, for an early school
    with no account, its proprietors)."""
    from apps.organizations.models import OrganizationMembership, OrganizationRole
    from apps.schools.models import Membership, Role

    if school.organization_id:
        found = OrganizationMembership.objects.filter(
            organization_id=school.organization_id,
            is_active=True,
            role__in=[OrganizationRole.OWNER, OrganizationRole.BILLING_ADMINISTRATOR],
        ).values_list("user__email", flat=True)
    else:
        found = Membership.objects.filter(school=school, role=Role.PROPRIETOR, is_active=True).values_list("user__email", flat=True)
    return sorted({email.strip() for email in found if email and email.strip()})


def _send(subject: str, lines: list[str], to: list[str]) -> bool:
    if not to:
        return False
    try:
        EmailMultiAlternatives(subject, "\n".join(lines) + "\n", settings.DEFAULT_FROM_EMAIL, to).send()
    except Exception as error:  # noqa: BLE001 - the invite is saved; the email is a courtesy
        logger.warning("Invite email %r could not be sent: %s", subject, type(error).__name__)
        return False
    return True


def _closing(referral: Referral) -> list[str]:
    return [
        "",
        f"Invite another school: share your code {referral.code} or this link: {site_link(referral.code)}",
        "Your invites and rewards are in the SkulGen app, under Subscription.",
        "",
        "The SkulGen team",
    ]


def tell_referrer_joined(referral_id) -> bool:
    referral = Referral.objects.select_related("referrer", "referred").filter(id=referral_id).first()
    if referral is None:
        return False
    reward = referrer_text(ReferralProgram.current())
    lines = [
        "Hello,",
        "",
        f"{referral.referred.name} has joined SkulGen with {referral.referrer.name}'s invite code. Thank you for telling them about us.",
        "",
        f"When {referral.referred.name} pays its first SkulGen bill, {referral.referrer.name} gets {reward}. "
        "It comes off your next SkulGen bill by itself.",
        *_closing(referral),
    ]
    return _send(f"{referral.referred.name} joined SkulGen with your invite", lines, school_managers(referral.referrer))


def tell_referrer_rewarded(referral_id) -> bool:
    referral = Referral.objects.select_related("referrer", "referred").filter(id=referral_id).first()
    if referral is None:
        return False
    reward = referral.rewards.filter(source="referral").first()
    earned = referrer_text(ReferralProgram.current()) if reward is None else _label(reward)
    lines = [
        "Hello,",
        "",
        f"{referral.referred.name}, which joined SkulGen with your invite, has paid its first bill. {referral.referrer.name} has earned "
        f"{earned}.",
        "",
        "It comes off your next SkulGen bill by itself: there is nothing to do.",
        *_closing(referral),
    ]
    return _send(f"You earned {earned} on SkulGen", lines, school_managers(referral.referrer))


def _label(reward) -> str:
    from .rewards import describe

    return describe(reward.percent_off, reward.months)
