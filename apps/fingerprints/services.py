"""Readers, registered fingerprints, and the records the app reads about them.

Synced records this feature writes (never containing a fingerprint):
- ``fingerprint_setup`` (id ``school``): how many readers SkulGen has activated for the
  school and how many are in use. Server-made.
- ``fingerprint_reader`` (id = the reader's own id): one per reader in use. The app makes
  it the first time a reader is connected; SkulGen removes it from its console.
- ``fingerprint_person`` (id ``student:<code>`` or ``staff:<membership id>``): whose
  fingers are registered, when, by whom, and who agreed. Server-made. The pupil's
  parents see their own child's; a member of staff sees their own.
- ``fingerprint_scan``: a recognition at the reader, sent by the app (see scans.py).

The templates themselves are fetched by a phone or tablet with a reader attached, from
``/schools/<id>/fingerprints/templates/`` - see views.py.
"""

import base64
import binascii
import re
import uuid

from django.db import transaction
from django.utils import timezone

from apps.administration.staff_clock import CLOCKING_ROLES
from apps.bankconnect.vault import VaultError, get_vault
from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.schools.models import Membership, Role
from apps.students.models import GuardianLink, Student, StudentStatus
from apps.sync.models import SyncRecord
from apps.terminals import store
from apps.terminals.models import Terminal

from .models import FingerprintPerson, FingerprintSetup, FingerprintTemplate, PersonKind

READER = "fingerprint_reader"
SETUP = "fingerprint_setup"
PERSON = "fingerprint_person"
SCAN = "fingerprint_scan"
SCHOOL_ID = "school"

#: Who registers fingerprints and connects new readers to the school.
ENROLLERS = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR})
#: Who may use a reader: at the gate, and to check who somebody is.
OPERATORS = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL, Role.STAFF})
#: Two fingers each: if one is cut or dirty, the other still works.
MAX_FINGERS = 2
MAX_READERS = 20
#: Plugged into an Android phone or tablet ("usb"), paired with one ("bluetooth"), or plugged into a
#: Windows computer and reached through the reader maker's helper program ("pc").
READER_KINDS = ("usb", "bluetooth", "pc")
READER_LABELS = {"usb": "USB reader", "bluetooth": "Bluetooth reader", "pc": "Computer reader"}
#: A reader's own template is a few hundred bytes.
TEMPLATE_BYTES = (64, 2048)
#: The reader's id as the app reports it: its serial number, letters and digits.
READER_ID = re.compile(r"^[A-Z0-9]{4,29}$")
#: The wall-terminal row each reader is given, so a member of staff recognised at a reader
#: lands in the same gate record as one recognised at a wall terminal. A wall terminal's
#: serial has no hyphen, so the two can never be confused.
ANCHOR_PREFIX = "FP-"
VAULT_DOMAIN = "fingerprints"

FINGER_NAMES = (
    "right thumb",
    "right index finger",
    "right middle finger",
    "right ring finger",
    "right little finger",
    "left thumb",
    "left index finger",
    "left middle finger",
    "left ring finger",
    "left little finger",
)


def now_iso() -> str:
    return timezone.now().isoformat().replace("+00:00", "Z")


# -- records the server writes --------------------------------------------------------------------


def read(school_id, entity_type: str, entity_id: str) -> dict | None:
    return store.read(school_id, entity_type, entity_id)


def readers_allowed(school_id) -> int:
    setup = FingerprintSetup.objects.filter(school_id=school_id).first()
    return setup.readers_allowed if setup else 0


def readers_in_use(school_id) -> list[dict]:
    return list(
        SyncRecord.objects.filter(school_id=school_id, entity_type=READER, deleted=False)
        .order_by("entity_id")
        .values_list("payload", flat=True)
    )


def reader_in_use(school_id, reader_id) -> dict | None:
    if not isinstance(reader_id, str) or not READER_ID.match(reader_id):
        return None
    return read(school_id, READER, reader_id)


def publish_setup(school_id) -> None:
    allowed = readers_allowed(school_id)
    used = len(readers_in_use(school_id))
    if allowed == 0 and used == 0 and read(school_id, SETUP, SCHOOL_ID) is None:
        return  # a school that never had readers has nothing to download
    store.write(school_id, SETUP, SCHOOL_ID, {"id": SCHOOL_ID, "readersAllowed": allowed, "readersInUse": used})


def anchor_for(school_id, reader_id: str, label: str) -> Terminal:
    """The terminal row a reader's staff recognitions are filed under."""
    serial = f"{ANCHOR_PREFIX}{reader_id}"
    terminal = Terminal.objects.select_for_update().filter(serial=serial).first()
    if terminal is None:
        return Terminal.objects.create(school_id=school_id, serial=serial, name=label[:64])
    if terminal.school_id != school_id or terminal.name != label[:64]:
        terminal.school_id = school_id
        terminal.name = label[:64]
        terminal.save(update_fields=["school", "name"])
    return terminal


# -- people ---------------------------------------------------------------------------------------


def person_key(kind: str, person_id: str) -> str:
    return f"{kind}:{person_id}"


def find_student(school_id, code) -> Student | None:
    if not isinstance(code, str) or not code.strip():
        return None
    return Student.objects.filter(school_id=school_id, student_code=code.strip(), status=StudentStatus.ACTIVE).first()


def as_uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def find_staff(school_id, membership_id) -> Membership | None:
    wanted = as_uuid(membership_id) if isinstance(membership_id, str) else None
    if wanted is None:
        return None
    return (
        Membership.objects.select_related("user")
        .filter(id=wanted, school_id=school_id, is_active=True, role__in=CLOCKING_ROLES)
        .first()
    )


def find_person(school_id, kind, person_id):
    """The pupil or member of staff, or a Rejected in words the school can act on."""
    if kind == PersonKind.STUDENT:
        found = find_student(school_id, person_id)
        if found is None:
            raise Rejected("That pupil is not on this school's roll.")
        return found
    if kind == PersonKind.STAFF:
        found = find_staff(school_id, person_id)
        if found is None:
            raise Rejected("That person is not on this school's staff.")
        return found
    raise Rejected("A fingerprint belongs to a pupil or a member of staff.")


def record_of(school_id, kind, person_id) -> FingerprintPerson | None:
    if kind == PersonKind.STUDENT:
        return FingerprintPerson.objects.filter(school_id=school_id, student__student_code=person_id).first()
    if kind == PersonKind.STAFF:
        wanted = as_uuid(person_id)
        return FingerprintPerson.objects.filter(school_id=school_id, membership_id=wanted).first() if wanted else None
    return None


def class_name_of(student: Student) -> str:
    enrollment = student.enrollments.filter(ended_at__isnull=True).order_by("-started_at").first()
    return enrollment.class_name if enrollment else ""


def name_of(person: FingerprintPerson) -> str:
    return person.student.full_name if person.student_id else display_name(person.membership)


def id_of(person: FingerprintPerson) -> str:
    return person.student.student_code if person.student_id else str(person.membership_id)


def detail_of(person: FingerprintPerson) -> str:
    if person.student_id:
        return class_name_of(person.student)
    return Role(person.membership.role).label if person.membership.role in Role.values else person.membership.role


def summary(person: FingerprintPerson) -> dict:
    fingers = sorted(person.templates.all(), key=lambda item: item.finger)
    return {
        "id": person_key(person.kind, id_of(person)),
        "kind": person.kind,
        "personId": id_of(person),
        "name": name_of(person),
        "detail": detail_of(person),
        "fingers": [
            {
                "finger": item.finger,
                "label": FINGER_NAMES[item.finger],
                "enrolledAt": item.enrolled_at.isoformat(),
                "enrolledByName": item.enrolled_by_name,
            }
            for item in fingers
        ],
        "consentFrom": person.consent_from,
        "consentRecordedByName": person.consent_recorded_by_name,
        "consentAt": person.consent_at.isoformat(),
    }


def publish_person(person: FingerprintPerson) -> dict:
    payload = summary(person)
    store.write(person.school_id, PERSON, payload["id"], payload)
    return payload


def is_own(membership, payload: dict) -> bool:
    """The registration is the person's own, or their own child's."""
    if payload.get("kind") == PersonKind.STAFF:
        return payload.get("personId") == str(membership.id)
    if payload.get("kind") == PersonKind.STUDENT and membership.role == Role.PARENT:
        return GuardianLink.objects.filter(
            account_user_id=membership.user_id,
            student__school_id=membership.school_id,
            student__student_code=payload.get("personId"),
        ).exists()
    return False


def on_campus(membership, kind, person_id) -> bool:
    """Whether this pupil or member of staff is on the campus the owner limited this membership to (always,
    for someone with the whole school). See apps.owner.jobs.campus."""
    from apps.owner.jobs import campus

    if kind == PersonKind.STUDENT:
        return campus.sees_student_code(membership, person_id)
    if kind == PersonKind.STAFF:
        return campus.sees_member(membership, person_id)
    return False


def require_on_campus(membership, kind, person_id) -> None:
    if not on_campus(membership, kind, person_id):
        raise Rejected("You look after one campus only, and this person is not on it.")


def may_see_person(membership, payload: dict) -> bool:
    """Whose registration a person may see: the school's operators anybody's on their campus, a parent
    their own child's, a member of staff their own."""
    if is_own(membership, payload):
        return True
    return membership.role in OPERATORS and on_campus(membership, payload.get("kind"), payload.get("personId"))


# -- templates ------------------------------------------------------------------------------------


def _context(school_id, kind: str, person_id: str, finger: int) -> dict:
    return {"domain": VAULT_DOMAIN, "school": str(school_id), "person": person_key(kind, person_id), "finger": finger}


def decode_template(raw) -> bytes:
    if not isinstance(raw, str):
        raise Rejected("The reader sent no fingerprint.")
    try:
        data = base64.b64decode(raw.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise Rejected("The reader's fingerprint could not be read. Try again.")
    low, high = TEMPLATE_BYTES
    if not low <= len(data) <= high or not any(data):
        raise Rejected("The reader's fingerprint could not be read. Try again.")
    return data


def seal(school_id, kind: str, person_id: str, finger: int, data: bytes) -> bytes:
    try:
        return get_vault().seal(_context(school_id, kind, person_id, finger), {"t": base64.b64encode(data).decode()})
    except VaultError:
        raise Rejected("Fingerprints cannot be stored on this server yet. Please contact SkulGen.")


def open_template(template: FingerprintTemplate, vault=None) -> str | None:
    """The template as base64, or None when it cannot be opened (logged, never raised)."""
    person = template.person
    context = _context(person.school_id, person.kind, id_of(person), template.finger)
    try:
        return (vault or get_vault()).open(context, bytes(template.sealed))["t"]
    except (VaultError, KeyError):
        return None


def enrol(
    *, membership, reader_id: str, kind: str, person_id: str, finger, template: str, consent_from: str
) -> dict:
    """Register one finger. Returns the person's summary as the app shows it."""
    if membership.role not in ENROLLERS:
        raise Rejected("Only the school owner or the administrator registers fingerprints.")
    reader = reader_in_use(membership.school_id, reader_id)
    if reader is None:
        raise Rejected("Connect one of the school's fingerprint readers first.")
    if isinstance(finger, bool) or not isinstance(finger, int) or not 0 <= finger <= 9:
        raise Rejected("Say which finger this is.")
    consent_from = " ".join(consent_from.split())[:120] if isinstance(consent_from, str) else ""
    data = decode_template(template)
    found = find_person(membership.school_id, kind, person_id)
    require_on_campus(membership, kind, person_id)
    with transaction.atomic():
        person = record_of(membership.school_id, kind, person_id)
        if person is None:
            if not consent_from:
                raise Rejected(
                    "Say who agreed to this: the pupil's parent or guardian, or the member of staff."
                    if kind == PersonKind.STUDENT
                    else "Say who agreed to this."
                )
            person = FingerprintPerson.objects.create(
                school_id=membership.school_id,
                kind=kind,
                student=found if kind == PersonKind.STUDENT else None,
                membership=found if kind == PersonKind.STAFF else None,
                consent_from=consent_from,
                consent_recorded_by=membership,
                consent_recorded_by_name=display_name(membership),
                consent_at=timezone.now(),
            )
        person = FingerprintPerson.objects.select_for_update().get(id=person.id)
        held = {item.finger for item in person.templates.all()}
        if finger not in held and len(held) >= MAX_FINGERS:
            raise Rejected(f"{name_of(person)} already has {MAX_FINGERS} fingers registered. Remove one first.")
        FingerprintTemplate.objects.update_or_create(
            person=person,
            finger=finger,
            defaults={
                "sealed": seal(membership.school_id, kind, id_of(person), finger, data),
                "reader_kind": reader.get("kind") or "usb",
                "enrolled_by": membership,
                "enrolled_by_name": display_name(membership),
                "enrolled_at": timezone.now(),
            },
        )
        return publish_person(person)


def remove(*, membership, kind: str, person_id: str, finger=None) -> dict | None:
    """Delete one finger, or all of them. Returns what is left (None when nothing is)."""
    person = record_of(membership.school_id, kind, person_id)
    if person is None:
        raise Rejected("No fingerprints are registered for this person.")
    payload = summary(person)
    if not is_own(membership, payload):
        if membership.role not in ENROLLERS:
            raise Rejected("Only the school owner, the administrator, or the person's own family can remove these fingerprints.")
        require_on_campus(membership, kind, person_id)
    with transaction.atomic():
        if finger is None:
            person.delete()
        else:
            if isinstance(finger, bool) or not isinstance(finger, int):
                raise Rejected("Say which finger to remove.")
            person.templates.filter(finger=finger).delete()
            if not person.templates.exists():
                person.delete()
                person = None
        if person is None or person.pk is None:
            store.remove(membership.school_id, PERSON, payload["id"])
            return None
        return publish_person(person)


def templates_for(school_id, membership=None) -> list[dict]:
    """Every registered person at the school, with their templates opened, for a reader. Only the campus's
    people for a membership the owner limited to one campus, so its reader recognises nobody else."""
    vault = get_vault()
    people = (
        FingerprintPerson.objects.filter(school_id=school_id)
        .select_related("student", "membership__user")
        .prefetch_related("templates")
    )
    found = []
    for person in people:
        if person.student_id and person.student.status != StudentStatus.ACTIVE:
            continue
        if person.membership_id and not person.membership.is_active:
            continue
        if membership is not None and not on_campus(membership, person.kind, id_of(person)):
            continue
        fingers = []
        for template in person.templates.all():
            opened = open_template(template, vault)
            if opened is not None:
                fingers.append({"finger": template.finger, "readerKind": template.reader_kind, "template": opened})
        if fingers:
            found.append(
                {
                    "id": person_key(person.kind, id_of(person)),
                    "kind": person.kind,
                    "personId": id_of(person),
                    "name": name_of(person),
                    "detail": detail_of(person),
                    "fingers": fingers,
                }
            )
    found.sort(key=lambda item: (item["name"].lower(), item["id"]))
    return found


def candidates(school_id, membership=None) -> dict:
    """Everybody whose fingers can be registered: the pupils on the roll and the staff (only the campus's,
    for a membership the owner limited to one campus)."""
    students = [
        {"id": student.student_code, "name": student.full_name, "detail": class_name_of(student)}
        for student in Student.objects.filter(school_id=school_id, status=StudentStatus.ACTIVE)
        .prefetch_related("enrollments")
        .order_by("first_name", "surname", "student_code")
    ]
    staff = [
        {
            "id": str(member.id),
            "name": display_name(member),
            "detail": Role(member.role).label if member.role in Role.values else member.role,
        }
        for member in Membership.objects.filter(school_id=school_id, is_active=True, role__in=CLOCKING_ROLES)
        .select_related("user")
        .order_by("user__first_name", "user__last_name", "id")
    ]
    if membership is not None:
        students = [item for item in students if on_campus(membership, PersonKind.STUDENT, item["id"])]
        staff = [item for item in staff if on_campus(membership, PersonKind.STAFF, item["id"])]
    return {"students": students, "staff": staff}


# -- SkulGen's console ----------------------------------------------------------------------------


class SetupProblem(ValueError):
    """Something an operator typed that cannot be done, in words they can act on."""


def set_readers_allowed(school, count) -> int:
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise SetupProblem("Give the number of readers as a whole number.")
    if not 0 <= count <= MAX_READERS:
        raise SetupProblem(f"A school can have between 0 and {MAX_READERS} readers.")
    with transaction.atomic():
        used = len(readers_in_use(school.id))
        if count < used:
            raise SetupProblem(
                f"{school.name} has {used} reader{'s' if used != 1 else ''} in use. Remove readers first, then lower the number."
            )
        FingerprintSetup.objects.update_or_create(school=school, defaults={"readers_allowed": count})
        publish_setup(school.id)
    return count


def add_readers(school, count: int) -> int:
    """A reader order delivered: the school may connect this many more readers."""
    with transaction.atomic():
        return set_readers_allowed(school, readers_allowed(school.id) + count)


def remove_reader(school, reader_id: str) -> None:
    with transaction.atomic():
        if read(school.id, READER, reader_id) is None:
            raise SetupProblem(f"Reader {reader_id} is not in use at {school.name}.")
        store.remove(school.id, READER, reader_id)
        publish_setup(school.id)


def readers_everywhere():
    """Every school with readers, for the console."""
    rows = []
    for setup in FingerprintSetup.objects.select_related("school").order_by("school__name"):
        readers = readers_in_use(setup.school_id)
        if setup.readers_allowed or readers:
            rows.append({"school": setup.school, "allowed": setup.readers_allowed, "readers": readers})
    return rows
