"""Schools inviting schools.

Every school has an invite code (apps.promotions.codes.invite_code_for). A new school that joins with it - typed when the school is
created, on its Subscription page in its first days, or brought in through skulgen.com/?ref=CODE - gets the programme's welcome
reward straight away. The inviting school gets its reward only when the new school pays its first SkulGen bill with real money
(apps.billing.payments calls invoice_paid), so inventing schools earns nothing.

Who may not use an invite: the school itself, a school in the same SkulGen account, someone who runs the inviting school's
account, a school already invited, a school older than JOIN_WINDOW_DAYS, or one that has already had a SkulGen bill.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Referral, ReferralCode, ReferralProgram, ReferralStatus, RewardSource
from .rewards import RewardProblem, cancel, check_terms, describe, give

JOIN_WINDOW_DAYS = 30


def site_link(code: str) -> str:
    site = settings.MARKETING_SITE_URLS[0] if settings.MARKETING_SITE_URLS else "https://skulgen.com"
    return f"{site}/?ref={code}"


def welcome_text(program: ReferralProgram) -> str:
    return describe(program.welcome_percent_off, program.welcome_months) if program.welcome_months else ""


def referrer_text(program: ReferralProgram) -> str:
    return describe(program.referrer_percent_off, program.referrer_months)


def share_text(code: str, program: ReferralProgram) -> str:
    welcome = welcome_text(program)
    gift = f" and your school gets {welcome}" if welcome else ""
    return (
        "We run our school on SkulGen: fees, results, attendance and a parents' app in one place. "
        f"Use my invite code {code} when you create your school in the SkulGen app{gift}. {site_link(code)}"
    )


def _problem(school, invite: ReferralCode, actor) -> str:
    from apps.organizations.models import OrganizationMembership

    from .codes import has_been_billed

    referrer = invite.school
    if referrer.id == school.id:
        return "That is this school's own invite code. Share it with other schools instead."
    same_account = referrer.organization_id is not None and referrer.organization_id == school.organization_id
    runs_referrer = (
        actor is not None
        and referrer.organization_id is not None
        and OrganizationMembership.objects.filter(user=actor, organization_id=referrer.organization_id, is_active=True).exists()
    )
    if same_account or runs_referrer:
        return "This invite code belongs to a school in your own SkulGen account, so it cannot be used here."
    if not referrer.is_active:
        return "The school that owns this invite code is no longer on SkulGen."
    if Referral.objects.filter(referred=school).exists():
        return f"{school.name} has already joined with an invite code."
    if school.created_at and school.created_at < timezone.now() - timedelta(days=JOIN_WINDOW_DAYS):
        return f"Invite codes can be used only in a school's first {JOIN_WINDOW_DAYS} days on SkulGen."
    if has_been_billed(school):
        return "Invite codes are for schools that have not had a SkulGen bill yet."
    return ""


@transaction.atomic
def join_with(school, invite: ReferralCode, *, actor=None, how: str = "app") -> dict:
    """Links the new school to the school that invited it and gives the welcome reward. Raises RewardProblem."""
    from . import emails

    program = ReferralProgram.current()
    if not program.is_active:
        raise RewardProblem("Invites are switched off at the moment, so the code was not added.")
    problem = _problem(school, invite, actor)
    if problem:
        raise RewardProblem(problem)
    referral = Referral.objects.create(referrer=invite.school, referred=school, code=invite.code, how=how, created_by=actor)
    welcome = welcome_text(program)
    if welcome:
        give(school, percent_off=program.welcome_percent_off, months=program.welcome_months, source=RewardSource.WELCOME, referral=referral)
    transaction.on_commit(lambda: emails.tell_referrer_joined(referral.id))
    later = f"{invite.school.name} gets {referrer_text(program)} when {school.name} pays its first SkulGen bill."
    if welcome:
        later = f"{school.name} gets {welcome} on its SkulGen bills, and {later}"
    return {"kind": "invite", "message": f"Invite from {invite.school.name} added. {later}"}


def invoice_paid(invoice) -> Referral | None:
    """A bill was paid with real money. If it is the first for a school that was invited, the inviting school is rewarded."""
    from . import emails

    if not invoice.school_id or invoice.amount_due_minor <= 0:
        return None
    referral = Referral.objects.select_for_update().filter(referred_id=invoice.school_id, status=ReferralStatus.WAITING).first()
    if referral is None:
        return None
    program = ReferralProgram.current()
    give(
        referral.referrer,
        percent_off=program.referrer_percent_off,
        months=program.referrer_months,
        source=RewardSource.REFERRAL,
        referral=referral,
    )
    referral.status = ReferralStatus.REWARDED
    referral.rewarded_at = timezone.now()
    referral.rewarding_invoice = invoice
    referral.save(update_fields=["status", "rewarded_at", "rewarding_invoice"])
    transaction.on_commit(lambda: emails.tell_referrer_rewarded(referral.id))
    return referral


@transaction.atomic
def cancel_referral(referral: Referral, *, actor=None, reason: str = "") -> Referral:
    """For an invite that should not count (the same proprietor under another name, say): the inviting school will not be rewarded,
    and whatever is left of the new school's welcome reward is cancelled."""
    reason = " ".join(str(reason or "").split())[:300]
    if referral.status != ReferralStatus.WAITING:
        raise RewardProblem("Only an invite still waiting for its first payment can be cancelled.")
    if not reason:
        raise RewardProblem("Say why the invite is being cancelled.")
    referral.status = ReferralStatus.CANCELLED
    referral.cancelled_reason = reason
    referral.save(update_fields=["status", "cancelled_reason"])
    for reward in referral.rewards.filter(source=RewardSource.WELCOME, cancelled_at__isnull=True, months_left__gt=0):
        cancel(reward, actor=actor, reason=f"The invite was cancelled: {reason}")
    return referral


def save_program(data: dict, *, actor=None) -> ReferralProgram:
    """The console's referral settings form. Raises RewardProblem."""
    referrer_percent, referrer_months = check_terms(data.get("referrer_percent_off"), data.get("referrer_months"))
    welcome_months_raw = str(data.get("welcome_months") or "0").strip()
    if welcome_months_raw in ("", "0"):
        welcome_percent, welcome_months = 100, 0
    else:
        welcome_percent, welcome_months = check_terms(data.get("welcome_percent_off"), welcome_months_raw)
    program = ReferralProgram.current()
    program.is_active = bool(data.get("is_active"))
    program.referrer_percent_off, program.referrer_months = referrer_percent, referrer_months
    program.welcome_percent_off, program.welcome_months = welcome_percent, welcome_months
    program.updated_by = actor
    program.save()
    return program


def summary_for(school) -> dict:
    """What a school's own Subscription page shows about invites."""
    from .codes import invite_code_for

    program = ReferralProgram.current()
    code = invite_code_for(school).code
    invited = Referral.objects.filter(referrer=school).select_related("referred").order_by("-created_at")
    joined_with = Referral.objects.filter(referred=school).select_related("referrer").first()
    return {
        "active": program.is_active,
        "code": code,
        "link": site_link(code),
        "shareText": share_text(code, program),
        "referrerReward": referrer_text(program),
        "welcomeReward": welcome_text(program),
        "invited": [
            {
                "school": r.referred.name,
                "status": r.status,
                "statusLabel": r.get_status_display(),
                "joinedAt": r.created_at.isoformat(),
            }
            for r in invited
        ],
        "invitedBy": joined_with.referrer.name if joined_with else None,
    }
