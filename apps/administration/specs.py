"""The school office's own operational modules: attendance, notices, records, the public website.

Every one of these was already being written by the app and queued for sync - there was simply no
handler on this end to receive them, so they sat pending forever. Most are Administrator-only writes
(the app's own permissionsFor() never lets any other role act on them), so each spec keeps that shape
exactly rather than widening it to the broader MANAGERS tier used elsewhere. Reads go to school
leadership (Proprietor, Principal, Administrator) for oversight, since none of these are yet read by
any other role's screen - PRINCIPAL_TEACHER_NOTES, PUBLIC_WEBSITE and the Principal's own incident
records are the exceptions, explained next to each.

Reuses the same generic Spec/SchoolLifeHandler engine schoollife's modules use - the engine has no
schoollife-specific logic in it, so there is nothing to duplicate.
"""

from apps.schoollife.framework import MANAGERS, Spec

_ADMINISTRATOR = frozenset({"administrator"})
_PRINCIPAL = frozenset({"principal"})

ATTENDANCE_EVENTS = Spec(
    "administrator_attendance_event",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    # entityKey can be empty on a brand-new check-in (the app derives the real
    # storage id from time+student instead), so the payload cannot be required
    # to redundantly carry a matching id.
    id_field=None,
    required=("time", "student", "date"),
    campus_classes=("className",),
)

ATTENDANCE_CORRECTIONS = Spec(
    "administrator_attendance_correction",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    required=("id", "student", "requestedChange"),
    campus_classes=("className",),
)

ATTENDANCE_DEVICES = Spec(
    "administrator_attendance_device",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    # A device's storage id is its display name today ("Main Gate Face
    # Terminal"), which is not itself a safe sync id, so the payload is not
    # required to redundantly carry a matching id field.
    id_field=None,
    required=("name",),
)

NOTICES = Spec(
    "administrator_notice",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    required=("id", "title", "message"),
)

DOCUMENT_RECORDS = Spec(
    "administrator_document_record",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    required=("id", "document", "recordOwner", "kind"),
)

STAFF_ATTENDANCE = Spec(
    "administrator_staff_attendance",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    required=("id", "name", "role"),
)

PAYROLL_ATTENDANCE_SUMMARY = Spec(
    "payroll_attendance_summary",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    required=("id",),
)

# No write action reaches this yet - the app only ever seeds it locally and
# displays it, with nothing to press that would queue a mutation. Registered
# now so the day a real "add operations task" action ships, no backend work
# is needed for it. Its storage id is synthetic (operations-1, operations-2,
# ...), not one of the task's own fields, so the payload cannot be required
# to redundantly carry a matching id.
OPERATIONS_QUEUE = Spec(
    "administrator_operations_queue",
    manage=_ADMINISTRATOR,
    read=MANAGERS,
    id_field=None,
    required=("title",),
)

# The app's own note: "Private Principal note" - one Principal's confidential note about one
# teacher. Not even Proprietor or Administrator reads this; only the Principal who keeps it does.
PRINCIPAL_TEACHER_NOTES = Spec(
    "principal_teacher_note",
    manage=_PRINCIPAL,
    read=frozenset(),
    id_field="teacherId",
    required=("teacherId",),
)

# The one homepage record a school has, meant to be public-facing content - read by anyone in the
# school (or, once a real public site exists, by anyone at all), written by the Administrator only.
PUBLIC_WEBSITE = Spec(
    "public_website_settings",
    manage=_ADMINISTRATOR,
    id_field=None,
    required=("heroHeadline", "heroSupportingText"),
)

# A Principal-recorded incident case - behaviour, safeguarding, attendance, health & safety or property - and
# its own append-only audit trail. The same "not even the owner reads this" shape as PRINCIPAL_TEACHER_NOTES:
# nobody but the Principal who works a case sees it. The app itself further narrows what it shows to
# Secondary-section classes only (no Primary/Early Years incident feature exists yet); that is a feature scope
# limit the app enforces, not a security boundary this spec needs to duplicate - the Principal role is trusted
# with every incident case that exists. A case is never created through the app today (there is no "report an
# incident" flow yet); the Principal only adds notes and changes a case's status, and every note or status
# change also writes its own audit event, never edited or removed once written.
INCIDENT_CASE = Spec(
    "principal_recorded_incident_case",
    manage=_PRINCIPAL,
    read=frozenset(),
    required=("title", "category", "severity", "status", "context"),
)

INCIDENT_AUDIT = Spec(
    "principal_recorded_incident_audit",
    manage=_PRINCIPAL,
    read=frozenset(),
    required=("incidentId", "action", "actorMembershipId"),
)

# The Principal's own record of an announcement or reply they sent - their own "sent" log, the
# same "not even another manager reads this by default" shape PRINCIPAL_TEACHER_NOTES already
# established. The app was already pushing this on every send, but with no handler registered it
# could only ever be silently rejected outside DEBUG - registering it here just lets the
# Principal's own compose history sync across their own devices. What actually reaches a real
# audience is a separate, already-real write (parent_message, for a real announcement to Secondary
# guardians); this record is not that.
PRINCIPAL_OUTGOING_COMMUNICATION = Spec(
    "principal_outgoing_communication",
    manage=_PRINCIPAL,
    read=frozenset(),
    required=("kind", "message", "channel", "sectionScope"),
)

# The Principal's own contact card and notification choices, as edited on their Profile screen.
# Private to the Principal, like their notes: nobody else reads or changes them.
PRINCIPAL_ACCOUNT_PROFILE = Spec(
    "principal_account_profile",
    manage=_PRINCIPAL,
    read=frozenset(),
    id_field=None,
    required=("fullName", "displayName", "email", "phone"),
)

PRINCIPAL_NOTIFICATION_PREFERENCES = Spec(
    "principal_notification_preferences",
    manage=_PRINCIPAL,
    read=frozenset(),
    id_field=None,
    # The choices themselves are plain on/off switches; the app labels the record with its kind.
    required=("kind",),
)

SPECS = [
    ATTENDANCE_EVENTS,
    ATTENDANCE_CORRECTIONS,
    ATTENDANCE_DEVICES,
    NOTICES,
    DOCUMENT_RECORDS,
    STAFF_ATTENDANCE,
    PAYROLL_ATTENDANCE_SUMMARY,
    OPERATIONS_QUEUE,
    PRINCIPAL_TEACHER_NOTES,
    PUBLIC_WEBSITE,
    INCIDENT_CASE,
    INCIDENT_AUDIT,
    PRINCIPAL_OUTGOING_COMMUNICATION,
    PRINCIPAL_ACCOUNT_PROFILE,
    PRINCIPAL_NOTIFICATION_PREFERENCES,
]
