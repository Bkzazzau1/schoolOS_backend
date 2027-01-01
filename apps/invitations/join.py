"""Staff who register themselves from a link, for the owner to approve (docs/contracts/staff-join.md).

The owner, principal or administrator either copies the school's shared link (to paste into a WhatsApp group, or
anywhere) or sends a link to one email address. The person opens it in any browser and fills in everything about
themselves, the password they will sign in with included. From a shared link they then enter a code emailed to
them, which proves the email is theirs; an emailed link proves that already. The registration then waits as a
staff proposal in "Staff awaiting your approval": the owner chooses the role and approves it
(apps/staff/proposals/service.py), which makes the login with their own password and fills their staff file.
Nobody is staff, and no login exists, until then.
"""

import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors import Rejected
from apps.core.identity import normalize_nin, normalize_phone
from apps.core.validation import is_email
from apps.domains.services import link_host
from apps.notifications.services import notify_many
from apps.owner.jobs import campus
from apps.schools.models import Membership
from apps.staff import identity
from apps.staff.constants import PENDING, PROPOSAL, REVIEWED, STUDY_LEVELS
from apps.staff.profiles import sections
from apps.sync import records
from apps.sync.models import SyncRecord

from .models import StaffJoinLink, StaffLink, StaffRegistration
from .service import InvitationError
from .tokens import hash_token, join_token

User = get_user_model()
Kind, LinkStatus, RegStatus = StaffJoinLink.Kind, StaffJoinLink.Status, StaffRegistration.Status

SHARED_DAYS = 30
EMAIL_DAYS = 14
CODE_MINUTES = 30
CODE_TRIES = 5
#: Codes one registration can be sent, the first included: 25 tries at most, and at most 5 emails to anyone.
CODES_EACH = 5
RESEND_AFTER = timedelta(seconds=60)
#: A registration whose code was never entered is deleted after this: it holds a NIN and bank details.
ABANDONED_AFTER = timedelta(days=2)
INVALID = ("join_invalid", "This link does not work any more. Ask the school for a new one.", 404)
#: The work area for someone who does not work in one section: the office, the gate, the kitchen...
WHOLE_SCHOOL = "Office / whole school"
GENDERS = ("Female", "Male")


# -- links ------------------------------------------------------------------------------------------------------------

def url_for(link: StaffJoinLink) -> str:
    host = settings.INVITATION_LINK_HOST or link_host(link.school) or settings.INVITATION_FALLBACK_HOST
    if not host:
        raise InvitationError("no_host", "This school has no web address yet.", 409)
    return f"{settings.INVITATION_LINK_SCHEME}://{host}/join/{join_token(link.id)}/"


def _new_link(school, kind: str, *, email: str = "", by=None, days: int) -> StaffJoinLink:
    link_id = uuid.uuid4()
    return StaffJoinLink.objects.create(
        id=link_id, school=school, kind=kind, email=email, token_hash=hash_token(join_token(link_id)),
        expires_at=timezone.now() + timedelta(days=days), created_by=by,
    )


def shared_link(school, *, by=None, fresh: bool = False) -> StaffJoinLink:
    """The school's shared link: the one in use, or a new one when there is none, it ran out, or `fresh` asks for
    a new one (which stops the old link working)."""
    for _ in range(2):
        try:
            with transaction.atomic():
                current = (StaffJoinLink.objects.select_for_update()
                           .filter(school=school, kind=Kind.SHARED, status=LinkStatus.ACTIVE).first())
                if current is not None and current.is_usable and not fresh:
                    return current
                if current is not None:
                    current.status = LinkStatus.REVOKED
                    current.save(update_fields=["status"])
                return _new_link(school, Kind.SHARED, by=by, days=SHARED_DAYS)
        except IntegrityError:  # someone made one at the same moment: use theirs
            fresh = False
    raise InvitationError("busy", "Try again in a moment.", 409)


def turn_off_shared(school) -> bool:
    return bool(StaffJoinLink.objects.filter(school=school, kind=Kind.SHARED, status=LinkStatus.ACTIVE)
                .update(status=LinkStatus.REVOKED))


def _already_staff(school, email: str) -> bool:
    return StaffLink.objects.filter(school=school, membership__user__email__iexact=email).exists()


def invite(school, email: str, *, by) -> StaffJoinLink:
    """Send a link to one email address. A new invitation to the same address replaces the old one."""
    email = (email or "").strip().lower()
    if not is_email(email):
        raise Rejected("Enter a valid email address.")
    if _already_staff(school, email):
        raise Rejected(f"{email} is already on your staff.")
    with transaction.atomic():
        StaffJoinLink.objects.filter(school=school, kind=Kind.EMAIL, email=email, status=LinkStatus.ACTIVE).update(
            status=LinkStatus.REVOKED)
        link = _new_link(school, Kind.EMAIL, email=email, by=by, days=EMAIL_DAYS)
    from . import join_mail

    # Saved already, so sent now: the school sees at once whether it went.
    join_mail.send_invitation(link.id)
    link.refresh_from_db()
    return link


def resend(school, link_id) -> StaffJoinLink:
    link = _email_link(school, link_id)
    if not link.is_usable:
        raise Rejected("This invitation has run out or was used. Send a new one.")
    from . import join_mail

    join_mail.send_invitation(link.id)
    link.refresh_from_db()
    return link


def cancel(school, link_id) -> None:
    link = _email_link(school, link_id)
    if link.status == LinkStatus.ACTIVE:
        link.status = LinkStatus.REVOKED
        link.save(update_fields=["status"])


def _email_link(school, link_id) -> StaffJoinLink:
    try:
        link = StaffJoinLink.objects.filter(school=school, kind=Kind.EMAIL, id=uuid.UUID(str(link_id))).first()
    except ValueError:
        link = None
    if link is None:
        raise InvitationError("not_found", "That invitation was not found.", 404)
    return link


def describe_invitation(link: StaffJoinLink) -> dict:
    if link.status == LinkStatus.USED:
        state = "registered"
    elif link.status == LinkStatus.REVOKED:
        state = "cancelled"
    elif not link.is_usable:
        state = "expired"
    else:
        state = "notSent" if link.send_error or link.sent_at is None else "sent"
    return {
        "id": str(link.id), "email": link.email, "status": state,
        "sentAt": link.sent_at.isoformat() if link.sent_at else None, "expiresAt": link.expires_at.isoformat(),
        "url": url_for(link) if state in ("sent", "notSent") else None,
    }


def forget_abandoned() -> int:
    """Delete registrations whose email was never confirmed, once they are old enough. Run whenever someone
    registers or a school opens its invitations, so nothing needs a schedule."""
    return StaffRegistration.objects.filter(
        status=RegStatus.UNCONFIRMED, created_at__lt=timezone.now() - ABANDONED_AFTER).delete()[0]


def overview(school) -> dict:
    forget_abandoned()
    shared = (StaffJoinLink.objects.filter(school=school, kind=Kind.SHARED, status=LinkStatus.ACTIVE).first())
    shared = shared if shared is not None and shared.is_usable else None
    since = timezone.now() - timedelta(days=60)
    invitations = StaffJoinLink.objects.filter(school=school, kind=Kind.EMAIL, created_at__gte=since)[:50]
    return {
        "sharedLink": {"url": url_for(shared), "expiresAt": shared.expires_at.isoformat()} if shared else None,
        "invitations": [describe_invitation(link) for link in invitations],
        "waitingForCode": StaffRegistration.objects.filter(
            school=school, status=RegStatus.UNCONFIRMED, created_at__gte=since).count(),
    }


def find_link(token: str, *, request_school=None) -> StaffJoinLink:
    """The link for this secret, or one "not valid" error for every kind of bad link."""
    link = StaffJoinLink.objects.select_related("school").filter(token_hash=hash_token(token or "")).first()
    if link is None or not link.is_usable or not link.school.is_active:
        raise InvitationError(*INVALID)
    if request_school is not None and request_school.id != link.school_id:
        raise InvitationError(*INVALID)
    return link


def work_areas(school) -> list[str]:
    """Where a new staff member can say they will work: the school's own sections, or the whole school."""
    names = {
        str((payload or {}).get("name") or "").strip()
        for payload in SyncRecord.objects.filter(school=school, entity_type="academic_section", deleted=False)
        .values_list("payload", flat=True)
    }
    return sorted(name for name in names if name) + [WHOLE_SCHOOL]


# -- registering ------------------------------------------------------------------------------------------------------

def _required(form: dict, key: str, what: str, limit: int) -> str:
    value = str(form.get(key) or "").strip()
    if not value:
        raise Rejected(f"Enter {what}.")
    if len(value) > limit:
        raise Rejected(f"{what[0].upper()}{what[1:]} is too long.")
    return value


def _cleaned(link: StaffJoinLink, form: dict) -> tuple[str, str, dict]:
    """Checks everything they entered. Returns (name, email, details); raises Rejected with what to fix."""
    school = link.school
    name = _required(form, "name", "your full name", 120)
    email = link.email if link.kind == Kind.EMAIL else str(form.get("email") or "").strip().lower()
    if not is_email(email):
        raise Rejected("Enter a valid email address.")
    phone = normalize_phone(str(form.get("phone") or ""))
    if phone is None:
        raise Rejected("Enter a valid Nigerian phone number, for example 0803 123 4567.")
    nin = normalize_nin(str(form.get("nin") or ""))
    if nin is None:
        raise Rejected("Enter your NIN: exactly 11 digits.")
    job = _required(form, "jobTitle", "the job you were hired for", 100)
    work_area = str(form.get("workArea") or "").strip()
    if work_area not in work_areas(school):
        raise Rejected("Choose where in the school you will work.")
    gender = str(form.get("gender") or "").strip()
    if gender not in GENDERS:
        raise Rejected("Choose your gender.")
    personal = sections.personal({
        "phone": phone, "nin": nin, "email": email, "gender": gender,
        **{key: str(form.get(key) or "").strip()
           for key in ("address", "dateOfBirth", "stateOfOrigin", "nextOfKinName", "nextOfKinPhone")},
    })
    for key, what in (("dateOfBirth", "your date of birth"), ("address", "your home address"),
                      ("stateOfOrigin", "your state of origin"), ("nextOfKinName", "your next of kin's name"),
                      ("nextOfKinPhone", "your next of kin's phone number")):
        if not personal[key]:
            raise Rejected(f"Enter {what}.")
    year = str(form.get("year") or "").strip()
    if not year.isdigit():
        raise Rejected("Enter the year you finished your highest qualification, for example 2015.")
    academics = sections.academics([{
        "level": str(form.get("level") or ""), "institution": str(form.get("institution") or "").strip(),
        "course": str(form.get("course") or "").strip(), "year": int(year), "grade": "",
    }]) if str(form.get("level") or "") in STUDY_LEVELS else None
    if academics is None:
        raise Rejected("Choose your highest qualification.")
    payment = sections.payment({key: str(form.get(key) or "").strip() for key in sections.PAYMENT_KEYS})
    if not payment["accountNumber"]:
        raise Rejected("Enter the bank account your salary should be paid into.")
    return name, email, {"phone": phone, "nin": nin, "jobTitle": job, "workArea": work_area,
                         "personal": personal, "academics": academics, "payment": payment}


def _check_password(form: dict, name: str, email: str) -> str:
    password = str(form.get("password") or "")
    if password != str(form.get("password2") or ""):
        raise Rejected("The two passwords are not the same.")
    first, _, last = name.partition(" ")
    try:
        validate_password(password, User(email=email, first_name=first[:150], last_name=last[:150]))
    except ValidationError as problem:
        raise Rejected("Choose a stronger password. " + " ".join(problem.messages))
    return make_password(password)


def register(link: StaffJoinLink, form: dict) -> StaffRegistration:
    """Keep what they entered. From an emailed link it goes straight to the owner; from the shared link it waits for
    the code emailed to them. Raises Rejected with a message for them."""
    school = link.school
    forget_abandoned()
    name, email, details = _cleaned(link, form)
    user = User.objects.filter(email__iexact=email).first()
    if user is not None and (user.is_staff or user.print_partner_links.exists()):
        raise Rejected("This email address cannot be used to join a school. Use another one.")
    if _already_staff(school, email):
        raise Rejected("You are already on this school's staff. Sign in to SkulGen instead.")
    try:
        identity.check_available(school, "proposal", "", phone=details["phone"], nin=details["nin"])
    except identity.Duplicate:
        raise Rejected("This phone number or NIN is already used by someone at this school. "
                       "If that is you, contact the school office.")
    password_hash = _check_password(form, name, email)

    with transaction.atomic():
        earlier = (StaffRegistration.objects.select_for_update()
                   .filter(school=school, email__iexact=email, status__in=[RegStatus.UNCONFIRMED, RegStatus.PENDING])
                   .first())
        if earlier is not None and earlier.status == RegStatus.PENDING:
            raise Rejected("You have already registered. The school will email you once they have looked at it.")
        reg = earlier or StaffRegistration(school=school)
        reg.link, reg.email, reg.name, reg.password_hash, reg.details = link, email, name, password_hash, details
        reg.save()
        if link.kind == Kind.EMAIL:
            link.status = LinkStatus.USED
            link.save(update_fields=["status"])
            _reach_owner(reg)
        else:
            code = _new_code(reg)
            from . import join_mail

            transaction.on_commit(lambda: join_mail.send_code(reg.id, code))
    return reg


def _code_hash(reg: StaffRegistration, code: str) -> str:
    return hashlib.sha256(f"{reg.id}:{code}".encode()).hexdigest()


def _new_code(reg: StaffRegistration) -> str:
    if reg.codes_sent >= CODES_EACH:
        raise Rejected("We cannot send any more codes for this registration. Ask the school to email you an "
                       "invitation instead, or try again in two days.")
    code = f"{secrets.randbelow(10**6):06d}"
    now = timezone.now()
    reg.code_hash, reg.code_expires_at, reg.code_sent_at, reg.code_attempts = (
        _code_hash(reg, code), now + timedelta(minutes=CODE_MINUTES), now, 0)
    reg.codes_sent += 1
    reg.save(update_fields=["code_hash", "code_expires_at", "code_sent_at", "code_attempts", "codes_sent"])
    return code


def waiting_for_code(reg_id) -> StaffRegistration | None:
    try:
        return StaffRegistration.objects.select_related("school").filter(
            id=uuid.UUID(str(reg_id)), status=RegStatus.UNCONFIRMED).first()
    except ValueError:
        return None


def resend_code(reg: StaffRegistration) -> None:
    if reg.code_sent_at and timezone.now() - reg.code_sent_at < RESEND_AFTER:
        raise Rejected("Wait a minute before asking for another code.")
    code = _new_code(reg)
    from . import join_mail

    join_mail.send_code(reg.id, code)


def confirm_code(reg_id, code: str) -> StaffRegistration:
    """The code they were emailed: right, and the registration reaches the owner."""
    with transaction.atomic():
        reg = StaffRegistration.objects.select_for_update().filter(id=reg_id, status=RegStatus.UNCONFIRMED).first()
        if reg is None:
            raise Rejected("This registration is not waiting for a code.")
        if reg.code_attempts >= CODE_TRIES:
            raise Rejected("Too many wrong codes. Ask for a new code.")
        if reg.code_expires_at is None or reg.code_expires_at <= timezone.now():
            raise Rejected("This code has run out. Ask for a new one.")
        reg.code_attempts += 1
        reg.save(update_fields=["code_attempts"])  # counted even when wrong
        right = hmac.compare_digest(reg.code_hash, _code_hash(reg, "".join(str(code or "").split())))
    if not right:
        raise Rejected("That code is not right. Check the email and try again.")
    with transaction.atomic():
        reg = StaffRegistration.objects.select_for_update().get(id=reg_id)
        if reg.status != RegStatus.UNCONFIRMED:
            return reg
        reg.code_hash = ""
        _reach_owner(reg)
    return reg


def proposal_id_for(reg: StaffRegistration) -> str:
    return f"PROP-SELF-{reg.id.hex[:20]}"


def _reach_owner(reg: StaffRegistration) -> None:
    """The registration becomes a staff proposal waiting for approval. In the caller's transaction."""
    school, d, now = reg.school, reg.details, timezone.now()
    proposal_id = proposal_id_for(reg)
    try:
        identity.check_available(school, "proposal", proposal_id, phone=d["phone"], nin=d["nin"])
    except identity.Duplicate:
        raise Rejected("This phone number or NIN is already used by someone at this school. "
                       "If that is you, contact the school office.")
    identity.set_claims(school, "proposal", proposal_id, reg.name, phone=d["phone"], nin=d["nin"])
    inviter = reg.link.created_by if reg.link_id and reg.link.created_by_id else None
    personal = d["personal"]
    records.write(school, PROPOSAL, proposal_id, {
        "name": reg.name, "roleTitle": d["jobTitle"], "systemRole": "", "workArea": d["workArea"],
        "email": reg.email, "phone": d["phone"], "nin": d["nin"], "gross": 0, "deductions": 0,
        "appointmentOfStaffId": "", "campusId": (campus.scope(inviter) or "") if inviter else "",
        "status": PENDING, "proposedByMembershipId": str(inviter.id) if inviter else "",
        "proposedByRole": inviter.role if inviter else "", "proposedAt": now.isoformat(),
        # They registered themselves: what they said about themselves, for whoever approves (never bank details).
        "selfRegistered": True, "selfRegistrationId": str(reg.id),
        "details": {
            **{key: personal.get(key, "") for key in ("gender", "dateOfBirth", "stateOfOrigin", "address",
                                                     "nextOfKinName", "nextOfKinPhone")},
            "academics": d["academics"],
        },
    }, by=None)
    reg.status, reg.confirmed_at, reg.proposal_id = RegStatus.PENDING, now, proposal_id
    reg.save(update_fields=["status", "confirmed_at", "proposal_id", "code_hash"])
    owners = Membership.objects.filter(school=school, role="proprietor", is_active=True).select_related("school")
    notify_many(
        owners, "staff_proposal", "New staff registration",
        f"{reg.name} registered as {d['jobTitle']}. Choose their role and approve them in Staff Profiles.",
        {"proposalId": proposal_id},
    )


# -- the owner's decision (called from apps/staff/proposals/service.py, inside its transaction) ------------------

def registration_for(school, proposal: dict) -> StaffRegistration | None:
    """The self-registration behind a proposal, locked, or None for an ordinary proposal."""
    reg_id = proposal.get("selfRegistrationId")
    if not reg_id:
        return None
    reg = StaffRegistration.objects.select_for_update().filter(school=school, id=reg_id).first()
    if reg is None or reg.status != RegStatus.PENDING:
        raise Rejected("This registration is no longer waiting for approval.")
    return reg


def fill_profile(reg: StaffRegistration, profile: dict) -> dict:
    """A new staff file, filled with what they entered. Their registration is complete, and the owner has seen it."""
    d = reg.details
    return {**profile, "personal": {**profile["personal"], **d["personal"]}, "academics": d["academics"],
            "payment": d["payment"], "onboardingStatus": REVIEWED, "onboardingEmail": reg.email}


def activate(reg: StaffRegistration, staff_id: str, role: str) -> bool:
    """Their login: made with the password they chose, or, when the email already has a SkulGen account, that
    account (they proved the email is theirs). Returns True when it was an existing account."""
    from .accept import _finish_linking

    user = User.objects.filter(email__iexact=reg.email).first()
    existing = user is not None
    if user is None:
        first, _, last = reg.name.partition(" ")
        user = User.objects.create_user(reg.email, None, first_name=first[:150], last_name=last.strip()[:150],
                                        email_verified_at=timezone.now())
        user.password = reg.password_hash
        user.save(update_fields=["password"])
    elif user.is_staff or user.print_partner_links.exists():
        raise Rejected("This person's email belongs to a SkulGen account that cannot join a school.")
    try:
        _finish_linking(reg.school, staff_id, user, role, joined_message="registered themselves and can now sign in.")
    except InvitationError as error:
        raise Rejected(error.message)
    reg.status, reg.staff_id, reg.decided_at = RegStatus.APPROVED, staff_id, timezone.now()
    reg.password_hash, reg.details = "", {}
    reg.save(update_fields=["status", "staff_id", "decided_at", "password_hash", "details"])
    return existing


def decline(reg: StaffRegistration) -> None:
    reg.status, reg.decided_at, reg.password_hash, reg.details = RegStatus.DECLINED, timezone.now(), "", {}
    reg.save(update_fields=["status", "decided_at", "password_hash", "details"])
