"""When a lead becomes a customer: someone with the lead's email address or phone number starts a school on SkulGen.

Called from apps.organizations.services.provision_school once the new school is saved. It must never stop a school being created, so
the caller runs it after the commit and swallows any error; a lead not marked is only a missed label, not lost data.
"""

import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.identity import normalize_phone

from .models import ActivityKind, Lead, LeadActivity, LeadStatus, OPEN_STATUSES

logger = logging.getLogger(__name__)


def leads_for(user):
    """Open leads that are this person: same email address, or same Nigerian phone number."""
    match = Q()
    if user.email:
        match |= Q(email__iexact=user.email)
    phone = normalize_phone(getattr(user, "phone", "") or "")
    if phone:
        match |= Q(phone_normalized=phone)
    if not match:
        return Lead.objects.none()
    return Lead.objects.filter(match, status__in=OPEN_STATUSES)


def school_created(school, user) -> int:
    """Mark the person's open leads as signed up with this school. Returns how many.

    If one of them came through another school's invite link and the new school has not used an invite code yet, it joins with
    that invite now (when the invite's rules allow it; when they do not, the lead says why)."""
    marked = 0
    invite_code = ""
    with transaction.atomic():
        for lead in leads_for(user).select_for_update():
            invite_code = invite_code or lead.referral_code
            lead.status = LeadStatus.SIGNED_UP
            lead.school = school
            lead.signed_up_at = timezone.now()
            lead.next_follow_up = None
            lead.last_activity_at = lead.signed_up_at
            lead.save()
            LeadActivity.objects.create(lead=lead, kind=ActivityKind.SYSTEM, text=f"Signed up for SkulGen and started {school.name}.")
            marked += 1
            if lead.owner_id:
                from . import emails

                transaction.on_commit(lambda lead=lead: emails.tell_owner_signed_up(lead))
        if invite_code:
            _join_invite(school, user, invite_code)
    return marked


def _join_invite(school, user, code: str) -> None:
    from apps.promotions.models import Referral, ReferralCode
    from apps.promotions.referrals import join_with
    from apps.promotions.rewards import RewardProblem

    invite = ReferralCode.objects.select_related("school").filter(code=code).first()
    if invite is None or Referral.objects.filter(referred=school).exists():
        return
    try:
        with transaction.atomic():
            join_with(school, invite, actor=user, how="website")
        text = f"{school.name} joined with {invite.school.name}'s invite ({code})."
    except RewardProblem as problem:
        text = f"{school.name} could not join with the invite {code}: {problem.message}"
    for lead in Lead.objects.filter(school=school, referral_code=code):
        LeadActivity.objects.create(lead=lead, kind=ActivityKind.SYSTEM, text=text)


def after_school_created(school, user) -> None:
    """The safe wrapper provision_school uses: runs after the school is committed, never raises."""

    def run():
        try:
            school_created(school, user)
        except Exception:  # noqa: BLE001 - a lead label must never break sign-up
            logger.exception("Could not match leads for the new school %s", school.id)

    transaction.on_commit(run)
