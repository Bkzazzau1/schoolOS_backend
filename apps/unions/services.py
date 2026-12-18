"""What a chapter's administrator does to run the union: keep the register,
call meetings, post notices. Every action checks the signed-in person runs
that chapter (or one above it) - the same rule as approving member schools.
"""

from datetime import date, datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage, get_connection
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.core.errors import Rejected
from apps.transferverify.associations import _assert_association_admin, _association

from .models import ApplicationStatus, MeetingStatus, MemberStatus, UnionApplication, UnionMeeting, UnionMember, UnionNotice

#: Addresses per email. Members are blind-copied, so nobody sees anybody else's address.
_EMAIL_BATCH = 50


def _chapter(user, association_id):
    association = _association(association_id)
    _assert_association_admin(user, association)
    return association


def _clean(value, limit: int) -> str:
    return " ".join((value or "").split())[:limit]


# --- The register ----------------------------------------------------------


def _member_fields(payload: dict) -> dict:
    full_name = _clean(payload.get("full_name"), 200)
    if not full_name:
        raise Rejected("Enter the member's name.")
    email = (payload.get("email") or "").strip().lower()
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise Rejected("That email address is not valid.")
    phone = _clean(payload.get("phone"), 40)
    if phone and sum(ch.isdigit() for ch in phone) < 7:
        raise Rejected("That phone number is too short.")
    return {
        "full_name": full_name,
        "phone": phone,
        "email": email,
        "school_name": _clean(payload.get("school_name"), 200),
        "position": _clean(payload.get("position"), 80),
        "note": (payload.get("note") or "").strip()[:2000],
    }


def _assert_not_already_registered(association, fields: dict, *, excluding=None) -> None:
    """One person, one line on a chapter's register - told apart by phone or
    email, since two proprietors may well share a name."""
    same = Q()
    if fields["phone"]:
        same |= Q(phone=fields["phone"])
    if fields["email"]:
        same |= Q(email__iexact=fields["email"])
    if not same:
        return
    clash = UnionMember.objects.filter(same, association=association).exclude(status=MemberStatus.LEFT)
    if excluding is not None:
        clash = clash.exclude(id=excluding.id)
    other = clash.first()
    if other is not None:
        raise Rejected(f"{other.full_name} (member {other.number}) is already registered with that phone or email.")


@transaction.atomic
def register_member(*, user, association_id, payload: dict) -> UnionMember:
    return _add_to_register(_chapter(user, association_id), payload)


def _add_to_register(association, payload: dict) -> UnionMember:
    """The one way a line gets onto a register, whoever is adding it: typed
    in, approved from the public form, or read from a spreadsheet."""
    fields = _member_fields(payload)
    _assert_not_already_registered(association, fields)
    joined = payload.get("joined_on") or ""
    try:
        joined_on = joined if isinstance(joined, date) else (date.fromisoformat(joined) if joined else timezone.localdate())
    except ValueError:
        raise Rejected("Enter the joining date as YYYY-MM-DD.")
    # Lock the chapter row so two registrations at once cannot take the same number.
    type(association).objects.select_for_update().get(id=association.id)
    last = UnionMember.objects.filter(association=association).aggregate(Max("number"))["number__max"] or 0
    return UnionMember.objects.create(association=association, number=last + 1, joined_on=joined_on, **fields)


def _member(association, member_id) -> UnionMember:
    try:
        return UnionMember.objects.select_for_update().get(id=member_id, association=association)
    except (UnionMember.DoesNotExist, ValueError, TypeError, ValidationError):
        raise Rejected("That member is not on this chapter's register.")


@transaction.atomic
def update_member(*, user, association_id, member_id, payload: dict) -> UnionMember:
    association = _chapter(user, association_id)
    member = _member(association, member_id)
    fields = _member_fields(payload)
    _assert_not_already_registered(association, fields, excluding=member)
    for key, value in fields.items():
        setattr(member, key, value)
    member.save()
    return member


@transaction.atomic
def set_member_status(*, user, association_id, member_id, status: str) -> UnionMember:
    association = _chapter(user, association_id)
    member = _member(association, member_id)
    if status not in MemberStatus.values:
        raise Rejected("That is not a membership status.")
    member.status = status
    member.save(update_fields=["status", "updated_at"])
    return member


@transaction.atomic
def delete_member(*, user, association_id, member_id) -> str:
    """For a line entered by mistake. Someone who really was a member and
    has gone is marked Left, which keeps their number and history."""
    association = _chapter(user, association_id)
    member = _member(association, member_id)
    name = member.full_name
    member.delete()
    return name


def register(*, user, association_id, query: str = "", status: str = "") -> dict:
    association = _chapter(user, association_id)
    members = UnionMember.objects.filter(association=association)
    counts = {key: members.filter(status=key).count() for key in MemberStatus.values}
    if status in MemberStatus.values:
        members = members.filter(status=status)
    query = (query or "").strip()
    if query:
        members = members.filter(
            Q(full_name__icontains=query) | Q(phone__icontains=query) | Q(email__icontains=query)
            | Q(school_name__icontains=query) | Q(position__icontains=query)
        )
    return {"association": association, "members": list(members), "counts": counts}


# --- Meetings --------------------------------------------------------------


def _meeting_fields(payload: dict) -> dict:
    title = _clean(payload.get("title"), 200)
    if not title:
        raise Rejected("Give the meeting a title.")
    try:
        starts = datetime.fromisoformat(f"{payload.get('date', '')}T{payload.get('time') or '10:00'}")
    except ValueError:
        raise Rejected("Enter the meeting's date and time.")
    return {
        "title": title,
        "starts_at": timezone.make_aware(starts),
        "venue": _clean(payload.get("venue"), 250),
        "agenda": (payload.get("agenda") or "").strip()[:5000],
    }


@transaction.atomic
def schedule_meeting(*, user, association_id, payload: dict) -> UnionMeeting:
    association = _chapter(user, association_id)
    return UnionMeeting.objects.create(association=association, created_by=user, **_meeting_fields(payload))


def _meeting(association, meeting_id) -> UnionMeeting:
    try:
        return UnionMeeting.objects.select_for_update().get(id=meeting_id, association=association)
    except (UnionMeeting.DoesNotExist, ValueError, TypeError, ValidationError):
        raise Rejected("That meeting does not belong to this chapter.")


@transaction.atomic
def reschedule_meeting(*, user, association_id, meeting_id, payload: dict) -> UnionMeeting:
    association = _chapter(user, association_id)
    meeting = _meeting(association, meeting_id)
    if meeting.status != MeetingStatus.SCHEDULED:
        raise Rejected("Only a meeting that is still to come can be changed.")
    for key, value in _meeting_fields(payload).items():
        setattr(meeting, key, value)
    meeting.save()
    return meeting


@transaction.atomic
def close_meeting(*, user, association_id, meeting_id, outcome: str, minutes: str = "") -> UnionMeeting:
    """Marks a meeting held (with what was decided) or cancelled."""
    association = _chapter(user, association_id)
    meeting = _meeting(association, meeting_id)
    if outcome not in {MeetingStatus.HELD, MeetingStatus.CANCELLED}:
        raise Rejected("A meeting is either held or cancelled.")
    if meeting.status == MeetingStatus.CANCELLED:
        raise Rejected("This meeting was cancelled.")
    meeting.status = outcome
    if outcome == MeetingStatus.HELD:
        meeting.minutes = (minutes or "").strip()[:20000]
    meeting.save(update_fields=["status", "minutes"])
    return meeting


@transaction.atomic
def delete_meeting(*, user, association_id, meeting_id) -> str:
    association = _chapter(user, association_id)
    meeting = _meeting(association, meeting_id)
    title = meeting.title
    meeting.delete()
    return title


def meetings(*, user, association_id) -> dict:
    association = _chapter(user, association_id)
    rows = list(UnionMeeting.objects.filter(association=association))
    coming = sorted((m for m in rows if m.status == MeetingStatus.SCHEDULED), key=lambda m: m.starts_at)
    return {
        "association": association,
        "coming": coming,
        "past": [m for m in rows if m.status != MeetingStatus.SCHEDULED],
    }


# --- Notices ---------------------------------------------------------------


def email_is_connected() -> bool:
    return not settings.EMAIL_BACKEND.endswith("NotConfiguredBackend")


def notice_recipients(association, *, include_sub_chapters: bool) -> list[str]:
    """Active members with an email address, each address once."""
    chapters = [association, *(association.descendants() if include_sub_chapters else [])]
    found = (
        UnionMember.objects.filter(association__in=chapters, status=MemberStatus.ACTIVE)
        .exclude(email="")
        .values_list("email", flat=True)
    )
    return sorted({address.lower() for address in found})


def _email(association, subject: str, body: str, recipients: list[str]) -> tuple[int, str]:
    """Returns (how many addresses it was handed over for, why not - if not)."""
    if not recipients:
        return 0, "No active member has an email address on the register."
    if not email_is_connected():
        return 0, "Email sending is not connected on this server yet."
    sent = 0
    try:
        connection = get_connection()
        for start in range(0, len(recipients), _EMAIL_BATCH):
            batch = recipients[start:start + _EMAIL_BATCH]
            EmailMessage(
                subject=subject,
                body=f"{body}\n\n-- \n{association.name}\nSent through SkulGen.",
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[settings.DEFAULT_FROM_EMAIL],
                bcc=batch,
                connection=connection,
            ).send()
            sent += len(batch)
    except Exception as problem:  # a mail server can fail in any number of ways
        return sent, f"Email stopped after {sent} of {len(recipients)}: {type(problem).__name__}."
    return sent, ""


@transaction.atomic
def post_notice(*, user, association_id, title: str, body: str, include_sub_chapters: bool = True) -> UnionNotice:
    association = _chapter(user, association_id)
    title, body = _clean(title, 200), (body or "").strip()[:10000]
    if not title or not body:
        raise Rejected("A notice needs a title and a message.")
    notice = UnionNotice.objects.create(
        association=association, title=title, body=body,
        include_sub_chapters=include_sub_chapters, posted_by=user,
    )
    recipients = notice_recipients(association, include_sub_chapters=include_sub_chapters)
    notice.emailed_to, notice.email_problem = _email(association, f"[{association.name}] {title}", body, recipients)
    notice.save(update_fields=["emailed_to", "email_problem"])
    return notice


@transaction.atomic
def announce_meeting(*, user, association_id, meeting_id) -> UnionNotice:
    """Puts a coming meeting on the notice board (and in members' email)."""
    association = _chapter(user, association_id)
    meeting = _meeting(association, meeting_id)
    if meeting.status != MeetingStatus.SCHEDULED:
        raise Rejected("Only a meeting that is still to come can be announced.")
    when = timezone.localtime(meeting.starts_at).strftime("%A %d %B %Y, %I:%M %p")
    body = f"{meeting.title}\nWhen: {when}\nWhere: {meeting.venue or 'To be announced'}"
    if meeting.agenda:
        body += f"\n\nAgenda:\n{meeting.agenda}"
    return post_notice(
        user=user, association_id=association.id, title=f"Meeting: {meeting.title}", body=body,
        include_sub_chapters=False,
    )


@transaction.atomic
def delete_notice(*, user, association_id, notice_id) -> str:
    association = _chapter(user, association_id)
    try:
        notice = UnionNotice.objects.get(id=notice_id, association=association)
    except (UnionNotice.DoesNotExist, ValueError, TypeError, ValidationError):
        raise Rejected("That notice does not belong to this chapter.")
    title = notice.title
    notice.delete()
    return title


def notice_board(*, user, association_id) -> dict:
    association = _chapter(user, association_id)
    # A chapter's board also carries what the chapters above it addressed to everyone under them.
    above = [a.id for a in association.ancestors()]
    notices = UnionNotice.objects.select_related("association", "posted_by").filter(
        Q(association=association) | Q(association_id__in=above, include_sub_chapters=True)
    )
    return {
        "association": association,
        "notices": list(notices[:200]),
        "email_connected": email_is_connected(),
        "reach_here": len(notice_recipients(association, include_sub_chapters=False)),
        "reach_all": len(notice_recipients(association, include_sub_chapters=True)),
    }
