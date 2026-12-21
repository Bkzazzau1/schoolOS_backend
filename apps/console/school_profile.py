"""Everything SkulGen's own staff need to know about one school, gathered for the
console's school page, plus the short per-school figures the organization and
school lists show.

Each section of the page is gathered on its own, inside its own savepoint: one
that fails (an odd row in some app) is logged and shown as unavailable instead
of taking the whole page down.
"""

import logging
from collections import Counter
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone

from apps.academics.models import AcademicClass, AcademicSession, AcademicTerm, Subject
from apps.administration import staff_clock
from apps.bankconnect.models import BankTransaction, CollectionProviderConnection
from apps.billing.models import BillingInvoiceLine, InvoiceStatus
from apps.billing.pricing import active_enterprise_agreement_for, active_school_discount_for
from apps.billing.services import access_mode, ensure_organization_subscription
from apps.cbt.models import CbtTest
from apps.domains.models import SchoolDomain
from apps.invitations.models import StaffInvitation, StaffLink
from apps.lesson_attendance.models import LessonAttendanceRegister
from apps.media.constants import Status as MediaStatus
from apps.media.models import MediaAsset, MediaDerivative
from apps.notifications.models import Notification
from apps.organizations.closure import is_last_open_school
from apps.organizations.models import OrganizationAuditEvent, OrganizationMembership
from apps.receivables.models import Family, FamilyCollectionAccount
from apps.report_cards.models import ReportCard
from apps.schools.models import Membership, Role, School
from apps.schools.places import STATE_LABELS
from apps.staff import constants as staff_constants
from apps.students import passport
from apps.students.models import (
    AdmissionApplication,
    EnrollmentStatus,
    GuardianLink,
    RegistrationStatus,
    Student,
    StudentEnrollment,
    StudentRegistration,
    StudentStatus,
)
from apps.students.services import billable_student_count
from apps.sync.models import MutationLog, SyncRecord
from apps.terminals.models import Terminal
from apps.terminals.store import ORDER as GATE_ORDER
from apps.transferverify.models import (
    BadDebtClassification,
    NetworkSearchAudit,
    SchoolAssociationMembership,
    StudentBiometricTemplate,
)

logger = logging.getLogger(__name__)

#: People who run or work at the school (not its students, parents or alumni).
STAFF_ROLES = (
    Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL, Role.ACCOUNTANT,
    Role.TEACHER, Role.STAFF, Role.DRIVER,
)
_ROLE_ORDER = {role: index for index, role in enumerate(STAFF_ROLES)}
RECENT_DAYS = 30
STAFF_LOGINS_SHOWN = 80


def _since(days: int):
    return timezone.now() - timedelta(days=days)


def _person(user) -> dict:
    name = user.get_full_name().strip()
    email = "" if user.email.endswith(".invalid") else user.email
    return {"name": name or email or "(no name)", "email": email, "phone": user.phone}


def _gather(name, gather, school):
    try:
        with transaction.atomic():
            return gather(school)
    except Exception:  # one broken section must never take the page down
        logger.exception("console school page: the %s section failed for school %s", name, school.pk)
        return {"unavailable": True}


# --------------------------------------------------------------------------- lists


def with_list_figures(schools):
    """Annotate a School queryset with what the lists show for each school."""
    return schools.annotate(
        active_students=Count("students", filter=Q(students__status=StudentStatus.ACTIVE), distinct=True),
        login_count=Count("memberships", filter=Q(memberships__is_active=True), distinct=True),
        last_active_at=Max("memberships__last_seen_at"),
    )


# ------------------------------------------------------------------------ sections


def _people(school) -> dict:
    memberships = Membership.objects.filter(school=school)
    active = memberships.filter(is_active=True)
    counts = dict(active.values_list("role").annotate(n=Count("id")))
    roles = [{"role": value, "label": label, "count": counts.get(value, 0)} for value, label in Role.choices]

    staff = sorted(
        active.filter(role__in=STAFF_ROLES).select_related("user")[:STAFF_LOGINS_SHOWN],
        key=lambda m: (_ROLE_ORDER.get(m.role, 99), m.user.get_full_name().lower()),
    )
    staff_rows = [
        {
            **_person(m.user),
            "role": m.get_role_display(),
            "last_seen_at": m.last_seen_at,
            "joined_at": m.created_at,
            "never_signed_in": m.user.must_change_password,
            "email_verified": m.user.email_verified_at is not None,
        }
        for m in staff
    ]
    latest = active.filter(last_seen_at__isnull=False).select_related("user").order_by("-last_seen_at").first()

    owners = []
    if school.organization_id:
        for om in (
            OrganizationMembership.objects.filter(organization_id=school.organization_id, is_active=True)
            .select_related("user")
            .order_by("role", "created_at")
        ):
            owners.append({
                **_person(om.user),
                "role": om.get_role_display(),
                "email_verified": om.user.email_verified_at is not None,
                "last_sign_in": om.user.last_login,
                "marketing": om.user.marketing_emails or om.user.marketing_sms,
            })

    guardians = GuardianLink.objects.filter(student__school=school)
    return {
        "roles": roles,
        "login_total": sum(row["count"] for row in roles),
        "staff_logins": staff_rows,
        "staff_logins_more": max(0, active.filter(role__in=STAFF_ROLES).count() - len(staff_rows)),
        "owners": owners,
        "last_active_at": latest.last_seen_at if latest else None,
        "last_active_by": (_person(latest.user)["name"] + f" ({latest.get_role_display()})") if latest else "",
        "active_last_7_days": active.filter(last_seen_at__gte=_since(7)).count(),
        "guardians": guardians.count(),
        "guardians_with_login": guardians.filter(account_user__isnull=False).count(),
        "guardian_phones": guardians.exclude(phone="").values("phone").distinct().count(),
    }


def _gender_label(raw: str) -> str:
    value = (raw or "").strip().lower()
    if value in {"m", "male", "boy"}:
        return "Male"
    if value in {"f", "female", "girl"}:
        return "Female"
    return "Not given" if not value else raw.strip().title()


def _students(school) -> dict:
    students = Student.objects.filter(school=school)
    status_counts = dict(students.values_list("status").annotate(n=Count("id")))
    statuses = [
        {"label": label, "count": status_counts.get(value, 0)}
        for value, label in StudentStatus.choices
        if status_counts.get(value, 0) or value == StudentStatus.ACTIVE
    ]
    active = students.filter(status=StudentStatus.ACTIVE)
    genders = Counter(_gender_label(g) for g in active.values_list("gender", flat=True))
    classes = list(
        StudentEnrollment.objects.filter(school=school, status=EnrollmentStatus.ACTIVE)
        .values("academic_section", "class_name")
        .annotate(count=Count("id"))
        .order_by("academic_section", "class_name")
    )
    with_passport = (
        MediaAsset.objects.filter(
            school=school, owner_type=passport.OWNER_TYPE, category=passport.CATEGORY,
            status=MediaStatus.AVAILABLE,
        )
        .values("owner_id").distinct().count()
    )
    applications = dict(
        AdmissionApplication.objects.filter(school=school).values_list("stage").annotate(n=Count("id"))
    )
    return {
        "active": active.count(),
        "total_ever": sum(status_counts.values()),
        "statuses": statuses,
        "billable": billable_student_count(school),
        "genders": sorted(genders.items(), key=lambda item: (-item[1], item[0])),
        "classes": classes,
        "with_login": active.filter(account_user__isnull=False).count(),
        "with_passport": with_passport,
        "new_recently": students.filter(created_at__gte=_since(RECENT_DAYS)).count(),
        "registrations_in_progress": StudentRegistration.objects.filter(
            school=school, status=RegistrationStatus.IN_PROGRESS
        ).count(),
        "applications": sum(applications.values()),
    }


def _sync_records(school, entity_type):
    return SyncRecord.objects.filter(school=school, entity_type=entity_type, deleted=False)


def _staff(school) -> dict:
    directory = _sync_records(school, staff_constants.DIRECTORY)
    place = _sync_records(school, staff_clock.PLACE).filter(entity_id="school").first()
    place_payload = place.payload if place and isinstance(place.payload, dict) else {}
    return {
        "on_file": directory.count(),
        "files_missing_documents": directory.filter(payload__fileStatus="Missing document").count(),
        "with_login": StaffLink.objects.filter(school=school, membership__is_active=True).count(),
        "invitations_pending": StaffInvitation.objects.filter(
            school=school, status=StaffInvitation.Status.PENDING
        ).count(),
        "applications_pending": _sync_records(school, staff_constants.PROPOSAL)
        .filter(payload__status="pending").count(),
        "clock_ins_recently": _sync_records(school, staff_clock.DAY)
        .filter(updated_at__gte=_since(RECENT_DAYS)).count(),
        "clock_wifi_networks": len(place_payload.get("wifi") or []),
        "clock_location_set": bool(place_payload.get("lat") and place_payload.get("lng")),
    }


def _academics(school) -> dict:
    session = AcademicSession.objects.filter(school=school, status="active").first()
    term = (
        AcademicTerm.objects.filter(session=session, status="active").first() if session else None
    )
    return {
        "session": session,
        "term": term,
        "sessions": AcademicSession.objects.filter(school=school).count(),
        "classes": AcademicClass.objects.filter(school=school, is_active=True).count(),
        "subjects": Subject.objects.filter(school=school, is_active=True).count(),
        "report_cards_released": ReportCard.objects.filter(school=school, state="released").count(),
        "cbt_tests_published": CbtTest.objects.filter(school=school, state="published").count(),
        "attendance_registers_recently": LessonAttendanceRegister.objects.filter(
            school=school, state="submitted", lesson_date__gte=_since(RECENT_DAYS).date()
        ).count(),
    }


def _activity(school) -> dict:
    changes = MutationLog.objects.filter(school=school)
    last = changes.select_related("membership__user").order_by("-created_at").first()
    return {
        "last_change_at": last.created_at if last else None,
        "last_change_by": (
            f"{_person(last.membership.user)['name']} ({last.membership.get_role_display()})" if last else ""
        ),
        "changes_7_days": changes.filter(created_at__gte=_since(7)).count(),
        "changes_recently": changes.filter(created_at__gte=_since(RECENT_DAYS)).count(),
        "changes_total": changes.count(),
        "records": SyncRecord.objects.filter(school=school, deleted=False).count(),
        "notifications_recently": Notification.objects.filter(
            school=school, created_at__gte=_since(RECENT_DAYS)
        ).count(),
    }


def _storage(school) -> dict:
    assets = MediaAsset.objects.filter(school=school, deleted_at__isnull=True).exclude(status=MediaStatus.RETIRED)
    by_type = list(
        assets.values("media_type").annotate(count=Count("id"), bytes=Sum("byte_size")).order_by("-bytes")
    )
    originals = sum(row["bytes"] or 0 for row in by_type)
    previews = (
        MediaDerivative.objects.filter(asset__school=school, asset__deleted_at__isnull=True)
        .aggregate(total=Sum("byte_size"))["total"] or 0
    )
    return {
        "files": sum(row["count"] for row in by_type),
        "bytes": originals + previews,
        "by_type": by_type,
        "previews_bytes": previews,
    }


def _billing(school) -> dict:
    organization = school.organization
    subscription = ensure_organization_subscription(organization) if organization else None
    lines = BillingInvoiceLine.objects.filter(school=school).select_related("invoice")
    latest_line = lines.order_by("-created_at").first()
    billed = lines.aggregate(total=Sum("fixed_fee_minor"))["total"] or 0
    paid = lines.filter(invoice__status=InvoiceStatus.PAID).aggregate(total=Sum("fixed_fee_minor"))["total"] or 0
    return {
        "subscription": subscription,
        "access_mode": access_mode(subscription) if subscription else "",
        "census": school.enrollment_censuses.order_by("-period_start").first(),
        "latest_line": latest_line,
        "invoice_lines": lines.count(),
        "billed_minor": billed,
        "paid_minor": paid,
        "currency": latest_line.currency if latest_line else "NGN",
        "discount": active_school_discount_for(school),
        "enterprise": active_enterprise_agreement_for(school),
    }


def _fee_collection(school) -> dict:
    connection = (
        CollectionProviderConnection.objects.filter(school=school)
        .order_by("-is_active_provider", "-created_at")
        .first()
    )
    credits = BankTransaction.objects.filter(
        school=school, direction="credit", is_sandbox=False, transaction_date__gte=_since(RECENT_DAYS)
    ).aggregate(count=Count("id"), total=Sum("amount_minor"))
    return {
        "connection": connection,
        "credits_recently": credits["count"] or 0,
        "credited_recently_minor": credits["total"] or 0,
        "families": Family.objects.filter(school=school).count(),
        "family_accounts_active": FamilyCollectionAccount.objects.filter(school=school, status="active").count(),
    }


def _add_ons(school) -> dict:
    orders = [
        {"status": (record.payload or {}).get("status", ""), "quantity": (record.payload or {}).get("quantity"),
         "ordered_at": (record.payload or {}).get("orderedAt", "")}
        for record in _sync_records(school, GATE_ORDER).order_by("-updated_at")[:10]
    ]
    unions = [
        {
            "name": m.association.name,
            "parent": m.association.parent.name if m.association.parent_id else "",
            "status": m.get_status_display(),
            "since": m.decided_at or m.requested_at,
        }
        for m in SchoolAssociationMembership.objects.filter(school=school)
        .select_related("association", "association__parent")
        .order_by("-requested_at")
    ]
    return {
        "terminals": list(Terminal.objects.filter(school=school).order_by("name", "serial")),
        "terminal_orders": orders,
        "unions": unions,
        "domains": list(SchoolDomain.objects.filter(school=school).order_by("-is_primary", "host")),
        "biometric_enrolments": StudentBiometricTemplate.objects.filter(enrolled_school=school).count(),
        "debts_published": BadDebtClassification.objects.filter(
            school=school, published_at__isnull=False
        ).count(),
        "network_searches_recently": NetworkSearchAudit.objects.filter(
            searching_school=school, searched_at__gte=_since(RECENT_DAYS)
        ).count(),
    }


def _history(school) -> dict:
    if not school.organization_id:
        return {"events": []}
    events = OrganizationAuditEvent.objects.filter(organization_id=school.organization_id).filter(
        Q(target_id=str(school.id)) | Q(target_type="organization")
    ).select_related("actor")[:25]
    return {"events": list(events)}


_SECTIONS = (
    ("people", _people),
    ("students", _students),
    ("staff", _staff),
    ("academics", _academics),
    ("activity", _activity),
    ("storage", _storage),
    ("billing", _billing),
    ("fees", _fee_collection),
    ("add_ons", _add_ons),
    ("history", _history),
)


def school_profile(school: School) -> dict:
    profile = {name: _gather(name, gather, school) for name, gather in _SECTIONS}
    profile["state_label"] = STATE_LABELS.get(school.state, "")
    profile["is_last_open_school"] = is_last_open_school(school)
    return profile


def organization_figures(organization) -> dict:
    """Totals across an organization's open schools, for its page's headline."""
    schools = organization.schools.filter(is_active=True)
    memberships = Membership.objects.filter(school__in=schools, is_active=True)
    return {
        "open_schools": schools.count(),
        "closed_schools": organization.schools.filter(is_active=False).count(),
        "active_students": Student.objects.filter(school__in=schools, status=StudentStatus.ACTIVE).count(),
        "billable_students": StudentEnrollment.objects.filter(
            school__in=schools, status=EnrollmentStatus.ACTIVE, is_billable=True
        ).count(),
        "staff_logins": memberships.filter(role__in=STAFF_ROLES).count(),
        "parent_logins": memberships.filter(role=Role.PARENT).count(),
        "last_active_at": memberships.aggregate(at=Max("last_seen_at"))["at"],
        "paid_minor": organization.billing_invoices.filter(status=InvoiceStatus.PAID)
        .aggregate(total=Sum("amount_paid_minor"))["total"] or 0,
    }
