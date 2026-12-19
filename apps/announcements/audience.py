"""Who a campaign reaches: which schools, which people in them, and the email
address and phone number each person can be reached on.

A person's email is their sign-in email, unless it is a stand-in address the
server made for someone who signs in with a phone or admission number (those end
in ".invalid"). Their phone number is, in order: the number they gave SkulGen
themselves (User.phone), the number they sign in with as a parent, or the number
on their staff record. Owners, staff and parents usually have one; students
rarely do.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import LoginIdentity, LoginIdentityKind
from apps.core.identity import normalize_phone
from apps.schools.models import Membership, School
from apps.schools.places import lga_key

from .models import GROUP_ROLES, Campaign, SchoolScope

#: Characters in one SMS page (plain GSM text); longer messages cost a page per 153.
SMS_PAGE = 160
SMS_PAGE_MULTI = 153


def sms_pages(text: str) -> int:
    length = len(text or "")
    if length == 0:
        return 0
    return 1 if length <= SMS_PAGE else -(-length // SMS_PAGE_MULTI)


def usable_email(email: str | None) -> str:
    email = (email or "").strip().lower()
    return email if "@" in email and not email.endswith(".invalid") else ""


def international(phone: str | None) -> str:
    """08031234567 -> 2348031234567, the form Termii takes; "" if not a number."""
    local = normalize_phone(phone or "")
    return "234" + local[1:] if local else ""


def campaign_roles(campaign: Campaign) -> list[str]:
    return [role for group in campaign.audience_groups for role in GROUP_ROLES.get(group, ())]


def _union_school_ids(campaign: Campaign) -> set:
    from apps.transferverify.models import AssociationMembershipStatus, SchoolAssociationMembership

    union_ids = set()
    for union in campaign.unions.all():
        union_ids.add(union.id)
        union_ids.update(chapter.id for chapter in union.descendants())
    return set(
        SchoolAssociationMembership.objects.filter(
            association_id__in=union_ids, status=AssociationMembershipStatus.ACTIVE
        ).values_list("school_id", flat=True)
    )


def matching_schools(campaign: Campaign) -> list[School]:
    """Active schools the campaign is for, by name."""
    schools = School.objects.filter(is_active=True).order_by("name")
    if campaign.school_scope == SchoolScope.CHOSEN:
        return list(schools.filter(id__in=campaign.schools.values("id")))
    if campaign.school_scope != SchoolScope.FILTERED:
        return list(schools)
    if campaign.states:
        schools = schools.filter(state__in=campaign.states)
    if campaign.school_types:
        schools = schools.filter(school_type__in=campaign.school_types)
    if campaign.plan_statuses:
        schools = schools.filter(organization__subscription__status__in=campaign.plan_statuses)
    if campaign.unions.exists():
        schools = schools.filter(id__in=_union_school_ids(campaign))
    found = list(schools)
    if campaign.lgas:
        wanted = {lga_key(lga) for lga in campaign.lgas}
        found = [school for school in found if lga_key(school.lga) in wanted]
    return found


def school_matches(campaign: Campaign, school: School) -> bool:
    """matching_schools for one school, without listing every school."""
    if not school.is_active:
        return False
    if campaign.school_scope == SchoolScope.CHOSEN:
        return campaign.schools.filter(id=school.id).exists()
    if campaign.school_scope != SchoolScope.FILTERED:
        return True
    if campaign.states and school.state not in campaign.states:
        return False
    if campaign.school_types and school.school_type not in campaign.school_types:
        return False
    if campaign.lgas and lga_key(school.lga) not in {lga_key(lga) for lga in campaign.lgas}:
        return False
    if campaign.plan_statuses:
        from apps.billing.models import OrganizationSubscription

        status = (
            OrganizationSubscription.objects.filter(organization_id=school.organization_id)
            .values_list("status", flat=True)
            .first()
        )
        if status not in campaign.plan_statuses:
            return False
    if campaign.unions.exists():
        return school.id in _union_school_ids(campaign)
    return True


def is_for(campaign: Campaign, membership: Membership) -> bool:
    """Whether this person, in this role at this school, is someone the campaign is for."""
    return membership.role in campaign_roles(campaign) and school_matches(campaign, membership.school)


def live_popups_for(membership: Membership, *, as_of=None) -> list[Campaign]:
    """The pop-ups showing right now for this person, oldest first."""
    as_of = as_of or timezone.now()
    live = (
        Campaign.objects.filter(by_popup=True, effective_from__lte=as_of)
        .exclude(status="draft")
        .filter(Q(effective_until__isnull=True) | Q(effective_until__gt=as_of))
        .order_by("effective_from", "id")
    )
    return [campaign for campaign in live if is_for(campaign, membership)]


def memberships(campaign: Campaign, schools: list[School] | None = None) -> list[Membership]:
    schools = matching_schools(campaign) if schools is None else schools
    return list(
        Membership.objects.filter(
            school__in=schools,
            is_active=True,
            role__in=campaign_roles(campaign),
            user__is_active=True,
            user__deleted_at__isnull=True,
        )
        .select_related("user", "school")
        .order_by("school__name", "role", "id")
    )


def _parent_phones(user_ids) -> dict:
    found = {}
    for identity in LoginIdentity.objects.filter(user_id__in=user_ids, kind=LoginIdentityKind.PARENT_PHONE):
        found.setdefault(identity.user_id, identity.normalized_identifier)
    return found


def _staff_phones(member_list: list[Membership]) -> dict:
    """membership id -> the phone on that person's staff record at that school."""
    from apps.invitations.models import StaffLink
    from apps.staff.constants import DIRECTORY, PROFILE
    from apps.sync.models import SyncRecord

    links = list(StaffLink.objects.filter(membership__in=member_list))
    if not links:
        return {}
    payloads = defaultdict(dict)
    rows = SyncRecord.objects.filter(
        school_id__in={link.school_id for link in links},
        entity_type__in=[DIRECTORY, PROFILE],
        entity_id__in={link.staff_id for link in links},
        deleted=False,
    ).values_list("school_id", "entity_type", "entity_id", "payload")
    for school_id, entity_type, entity_id, payload in rows:
        payloads[(school_id, entity_id)][entity_type] = payload or {}
    found = {}
    for link in links:
        records = payloads.get((link.school_id, link.staff_id), {})
        personal = (records.get(PROFILE) or {}).get("personal") or {}
        phone = personal.get("phone") or (records.get(DIRECTORY) or {}).get("phone")
        if phone:
            found[link.membership_id] = phone
    return found


@dataclass
class Person:
    """One person a campaign reaches, however many schools or roles they hold."""

    user: object
    school: School
    memberships: list = field(default_factory=list)
    email: str = ""
    phone: str = ""


def people(member_list: list[Membership]) -> list[Person]:
    """The memberships folded into people, each with their best email and phone."""
    user_ids = {m.user_id for m in member_list}
    parent_phones = _parent_phones(user_ids)
    staff_phones = _staff_phones(member_list)
    by_user: dict = {}
    for membership in member_list:
        person = by_user.get(membership.user_id)
        if person is None:
            user = membership.user
            person = by_user[membership.user_id] = Person(user=user, school=membership.school)
            person.email = usable_email(user.email)
            person.phone = international(user.phone) or international(parent_phones.get(user.id))
        person.memberships.append(membership)
        if not person.phone:
            person.phone = international(staff_phones.get(membership.id))
    return list(by_user.values())


def reach_summary(campaign: Campaign) -> dict:
    """How far this campaign goes, as it stands now: for the console to show
    before sending, and kept on the campaign as what it reached when sent."""
    schools = matching_schools(campaign)
    member_list = memberships(campaign, schools)
    folks = people(member_list)
    marketing = campaign.is_marketing
    with_email = [p for p in folks if p.email]
    with_phone = [p for p in folks if p.phone]
    by_group = {}
    for group in campaign.audience_groups:
        roles = GROUP_ROLES.get(group, ())
        by_group[group] = len({m.user_id for m in member_list if m.role in roles})
    return {
        "schools": len(schools),
        "people": len(folks),
        "byGroup": by_group,
        "inbox": len(member_list) if campaign.by_inbox else 0,
        "emails": len({p.email for p in with_email if not (marketing and not p.user.marketing_emails)}),
        "emailsOptedOut": len({p.email for p in with_email if marketing and not p.user.marketing_emails}),
        "noEmail": len(folks) - len(with_email),
        "phones": len({p.phone for p in with_phone if not (marketing and not p.user.marketing_sms)}),
        "smsOptedOut": len({p.phone for p in with_phone if marketing and not p.user.marketing_sms}),
        "noPhone": len(folks) - len(with_phone),
        "smsPages": sms_pages(campaign.sms_text),
    }
