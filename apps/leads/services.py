"""Everything that changes a lead, in one place, each change written on the lead's timeline.

Only SkulGen's own staff work leads (the console checks that); the one way in from outside is the website's demo form (`from_website`),
which never trusts what it is sent and never tells the sender whether anyone else already asked.
"""

import re
from datetime import date

from django.contrib.auth import get_user_model
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.identity import normalize_phone
from apps.schools.models import SchoolType
from apps.schools.places import STATE_LABELS

from .models import ActivityKind, ContactRole, Lead, LeadActivity, LeadSource, LeadStatus, MANUAL_KINDS, OPEN_STATUSES, SchoolSize


class LeadProblem(Exception):
    """Something a person must fix, in words they can act on."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _one_line(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def clean(data: dict) -> dict:
    """The lead's own details from a form, checked. Raises LeadProblem."""
    school_name = _one_line(data.get("school_name"), 200)
    if len(school_name) < 3:
        raise LeadProblem("Enter the school's name.")
    phone = _one_line(data.get("phone"), 40)
    if phone and not 7 <= len(_phone_digits(phone)) <= 15:
        raise LeadProblem("Enter a phone number we can call, such as 0803 123 4567.")
    email = _one_line(data.get("email"), 254).lower()
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise LeadProblem("Enter a valid email address, or leave it empty.")
    if not phone and not email:
        raise LeadProblem("Enter a phone number or an email address, so we can reach the school.")
    state = str(data.get("state") or "").strip()
    if state and state not in STATE_LABELS:
        raise LeadProblem("Choose the state from the list.")
    school_type = str(data.get("school_type") or "").strip()
    if school_type and school_type not in SchoolType.values:
        raise LeadProblem("Choose the type of school from the list.")
    role = str(data.get("contact_role") or "").strip()
    if role and role not in ContactRole.values:
        raise LeadProblem("Choose the contact's role from the list.")
    size = str(data.get("size") or "").strip()
    if size and size not in SchoolSize.values:
        raise LeadProblem("Choose the school's size from the list.")
    return {
        "school_name": school_name,
        "contact_name": _one_line(data.get("contact_name"), 200),
        "contact_role": role,
        "phone": phone,
        "phone_normalized": normalize_phone(phone) or "",
        "email": email,
        "state": state,
        "lga": _one_line(data.get("lga"), 100),
        "school_type": school_type,
        "size": size,
        "message": str(data.get("message") or "").strip()[:3000],
    }


def _touch(lead: Lead) -> None:
    lead.last_activity_at = timezone.now()
    lead.save(update_fields=["last_activity_at", "updated_at"])


def note(lead: Lead, kind: str, text: str, *, author=None) -> LeadActivity:
    """Record something on the lead's timeline: a call, a WhatsApp message, a note..."""
    if kind not in ActivityKind.values:
        raise LeadProblem("Choose what kind of contact it was.")
    if author is not None and kind not in MANUAL_KINDS:
        raise LeadProblem("Choose what kind of contact it was.")
    text = str(text or "").strip()[:4000]
    if not text:
        raise LeadProblem("Write what happened.")
    entry = LeadActivity.objects.create(lead=lead, kind=kind, text=text, author=author)
    _touch(lead)
    return entry


def _system(lead: Lead, text: str, actor=None) -> None:
    LeadActivity.objects.create(lead=lead, kind=ActivityKind.SYSTEM, text=text, author=actor)
    _touch(lead)


@transaction.atomic
def create(data: dict, *, source: str, actor=None, union=None, union_member=None, how: str = "") -> Lead:
    details = clean(data)
    lead = Lead.objects.create(**details, source=source, union=union, union_member=union_member, created_by=actor)
    how = how or {
        LeadSource.WEBSITE: "Asked for a demo on the website.",
        LeadSource.UNION: f"Imported from the {union.name if union else 'union'} register.",
        LeadSource.MANUAL: "Added in the console.",
    }[source]
    _system(lead, how, actor)
    return lead


@transaction.atomic
def update(lead: Lead, data: dict, *, actor) -> Lead:
    """Correct the lead's own details."""
    details = clean(data)
    changed = [field for field, value in details.items() if getattr(lead, field) != value]
    if not changed:
        return lead
    for field in changed:
        setattr(lead, field, details[field])
    lead.save()
    _system(lead, "Details updated.", actor)
    return lead


@transaction.atomic
def set_status(lead: Lead, status: str, *, actor, lost_reason: str = "") -> Lead:
    if status not in LeadStatus.values:
        raise LeadProblem("Choose a status from the list.")
    lost_reason = _one_line(lost_reason, 300)
    if status == LeadStatus.LOST and not lost_reason:
        raise LeadProblem("Say why the lead was lost: it helps us learn.")
    if status == lead.status and lost_reason == lead.lost_reason:
        return lead
    before = lead.get_status_display()
    lead.status = status
    lead.lost_reason = lost_reason if status == LeadStatus.LOST else ""
    if status not in OPEN_STATUSES:
        lead.next_follow_up = None  # nothing left to follow up
    lead.save()
    text = f"Status: {before} → {lead.get_status_display()}."
    if status == LeadStatus.LOST:
        text += f" Why: {lost_reason}"
    _system(lead, text, actor)
    return lead


@transaction.atomic
def assign(lead: Lead, owner, *, actor) -> Lead:
    if owner is not None and not (owner.is_staff and owner.is_active):
        raise LeadProblem("A lead can only be looked after by SkulGen staff.")
    if owner == lead.owner:
        return lead
    lead.owner = owner
    lead.save(update_fields=["owner", "updated_at"])
    _system(lead, f"Looked after by {_who(owner)}." if owner else "No longer assigned to anyone.", actor)
    return lead


@transaction.atomic
def follow_up(lead: Lead, when: date | None, *, actor) -> Lead:
    if when is not None and not lead.is_open:
        raise LeadProblem("This lead is closed. Reopen it (change its status) before planning a follow-up.")
    if when == lead.next_follow_up:
        return lead
    lead.next_follow_up = when
    lead.save(update_fields=["next_follow_up", "updated_at"])
    _system(lead, f"Follow up on {when:%d %b %Y}." if when else "Follow-up cleared.", actor)
    return lead


def _who(user) -> str:
    return (user.get_full_name() or user.email) if user else "nobody"


def staff_people():
    """Who a lead can be given to: SkulGen's own active staff."""
    return get_user_model().objects.filter(is_staff=True, is_active=True).order_by("first_name", "email")


# --- The website's "Request a demo" form ------------------------------------------------------------------------------------------


def open_lead_for(phone_normalized: str, email: str) -> Lead | None:
    """The open lead that is already this person, if any: same Nigerian phone number or same email address."""
    match = Q()
    if phone_normalized:
        match |= Q(phone_normalized=phone_normalized)
    if email:
        match |= Q(email__iexact=email)
    if not match:
        return None
    return Lead.objects.filter(match, status__in=OPEN_STATUSES).order_by("-created_at").first()


def _invite_code(raw) -> str:
    """An invite code from skulgen.com/?ref=CODE, if it is one (anything else is dropped)."""
    from apps.promotions.codes import normalize
    from apps.promotions.models import ReferralCode

    code = normalize(raw)[:20]
    return code if code and ReferralCode.objects.filter(code=code).exists() else ""


def _note_invite(lead: Lead, code: str) -> None:
    if not code or lead.referral_code:
        return
    from apps.promotions.models import ReferralCode

    invite = ReferralCode.objects.select_related("school").get(code=code)
    lead.referral_code = code
    lead.save(update_fields=["referral_code", "updated_at"])
    _system(lead, f"Came with {invite.school.name}'s invite code ({code}). When they start a school, it joins with that invite.")


#: Details a repeat request may fill in when the lead does not have them yet (never overwrites what staff wrote).
_FILL_IN = ("contact_name", "contact_role", "phone", "phone_normalized", "email", "state", "lga", "school_type", "size")


def from_website(data: dict) -> tuple[Lead, bool]:
    """A demo request from skulgen.com. Returns (lead, is_new). Raises LeadProblem.

    Asking twice does not make a second lead: the open lead with the same phone number or email address gets the request on its
    timeline instead. The team is told either way; the person is thanked only the first time.
    """
    from . import emails

    details = clean(data)
    invite = _invite_code(data.get("ref"))
    with transaction.atomic():
        lead = open_lead_for(details["phone_normalized"], details["email"])
        if lead is None:
            lead = create(data, source=LeadSource.WEBSITE)
            _note_invite(lead, invite)
            transaction.on_commit(lambda: emails.tell_team(lead.id, again=False))
            transaction.on_commit(lambda: emails.thank_requester(lead.id))
            return lead, True
        lead = Lead.objects.select_for_update().get(pk=lead.pk)
        _note_invite(lead, invite)
        filled = [field for field in _FILL_IN if not getattr(lead, field) and details[field]]
        for field in filled:
            setattr(lead, field, details[field])
        if filled:
            lead.save()
        text = "Asked for a demo again on the website."
        if details["school_name"].lower() != lead.school_name.lower():
            text += f" School given: {details['school_name']}."
        if details["message"]:
            text += f"\n\n{details['message']}"
        _system(lead, text)
        transaction.on_commit(lambda: emails.tell_team(lead.id, again=True))
        return lead, False


# --- A union's register of proprietors --------------------------------------------------------------------------------------------


def union_candidates(union, *, include_chapters: bool) -> dict:
    """What importing this union's register would do: the members who would become leads, and why the others would not."""
    from apps.schools.models import Membership, Role
    from apps.unions.models import MemberStatus, UnionMember
    from django.db.models.functions import Lower

    unions = [union, *(union.descendants() if include_chapters else [])]
    members = list(
        UnionMember.objects.filter(association__in=unions, status=MemberStatus.ACTIVE).select_related("association").order_by("association__name", "number")
    )
    already = set(Lead.objects.filter(union_member__in=members).values_list("union_member_id", flat=True))
    phones = {p for p in (normalize_phone(m.phone) for m in members) if p}
    emails = {m.email.strip().lower() for m in members if m.email.strip()}
    customers = Membership.objects.filter(role=Role.PROPRIETOR).annotate(email_lower=Lower("user__email"))
    customers = customers.filter(Q(user__phone__in=phones) | Q(email_lower__in=emails)).values_list("email_lower", "user__phone")
    customer_emails = {e for e, _ in customers if e}
    customer_phones = {p for _, p in customers if p}
    open_leads = Lead.objects.filter(status__in=OPEN_STATUSES).annotate(email_lower=Lower("email"))
    open_leads = open_leads.filter(Q(phone_normalized__in=phones) | Q(email_lower__in=emails)).values_list("email_lower", "phone_normalized")
    lead_emails = {e for e, _ in open_leads if e}
    lead_phones = {p for _, p in open_leads if p}

    plan = {"unions": unions, "members": len(members), "new": [], "already_leads": 0, "customers": 0, "no_contact": 0}
    for member in members:
        phone = normalize_phone(member.phone) or ""
        email = member.email.strip().lower()
        if member.id in already:
            plan["already_leads"] += 1
        elif (phone and phone in customer_phones) or (email and email in customer_emails):
            plan["customers"] += 1
        elif (phone and phone in lead_phones) or (email and email in lead_emails):
            plan["already_leads"] += 1
        elif not member.phone.strip() and not email:
            plan["no_contact"] += 1
        else:
            plan["new"].append(member)
    return plan


def import_union(union, *, include_chapters: bool, consent: bool, actor) -> dict:
    """Make a lead of every member of the union's register (and its chapters', if asked) who is not one yet and is not already on
    SkulGen. Only with the union's agreement, which the person importing confirms and the timeline keeps."""
    if not consent:
        raise LeadProblem("Tick the box to confirm the union agreed that SkulGen may contact its members.")
    with transaction.atomic():
        plan = union_candidates(union, include_chapters=include_chapters)
        made, skipped = 0, []
        for member in plan["new"]:
            data = {
                "school_name": member.school_name or f"{member.full_name} (school not named)",
                "contact_name": member.full_name,
                "contact_role": ContactRole.PROPRIETOR,
                "phone": member.phone,
                "email": member.email,
                "message": f"{member.association.name} member no. {member.number}" + (f", {member.position}" if member.position else "") + ".",
            }
            how = f"Imported from the {member.association.name} register. {_who(actor)} confirmed the union agreed SkulGen may contact its members."
            try:
                with transaction.atomic():
                    create(data, source=LeadSource.UNION, actor=actor, union=member.association, union_member=member, how=how)
            except LeadProblem as problem:
                skipped.append(f"{member.full_name}: {problem.message}")
                continue
            made += 1
    return {"imported": made, "skipped": skipped, "already_leads": plan["already_leads"], "customers": plan["customers"], "no_contact": plan["no_contact"]}
