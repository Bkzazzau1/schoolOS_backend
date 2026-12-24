"""Campus isolation: what someone limited to one campus may see and change.

The owner limits a person to one campus through a job assignment (a campus, or a section that belongs to a
campus - see access.campus_scope_for). From then on the school's records follow:

- a pupil's class: a class belongs to one campus (AcademicClass.campus_id), and class names are unique in a
  school, so a record that names a class, or a pupil (by their current class), names its campus. A class with no
  campus of its own is on the campus of its stage's section (the owner places sections on campuses in Campus
  Comparison), when every section of that stage is on that one campus;
- a staff member's own campus, set by the owner on their staff record (the staff directory's `campusId`), or else
  the campus of the section their record names (by the section's name or its stage);
- a family's children: a family with at least one child on the campus is that campus's family, siblings
  elsewhere included, since the family's money is one account.

A person limited to a campus is not sent records about other campuses, and cannot change them. A class or a
staff member not yet given a campus belongs to nobody's campus: only people with the whole school see it,
until someone with the whole school places it.

Nobody else changes: the owner, and anyone without a campus-limited assignment, keep the whole school.

A device that already held records before its person was limited starts afresh from the server when the
limit is set or changed (the pull says the campus; lib/core/sync/sync_puller.dart); the server sends only what is theirs, and
refuses changes to anything else either way.
"""

from apps.core.errors import Rejected

from .access import campus_scope_for

_SCOPE = "_campus_scope"
_CLASSES = "_campus_classes"
_CLASS_IDS = "_campus_class_ids"
_STUDENTS = "_campus_students"
_STAFF = "_campus_staff"
_MEMBERS = "_campus_members"
_FAMILIES = "_campus_families"
_STAGES = "_campus_stages"
_SECTION_NAMES = "_campus_section_names"


def scope(membership) -> str | None:
    """The one campus this membership is limited to, or None for the whole school. Remembered on the
    membership object for the rest of the request (a pull asks once per record)."""
    if membership.role == "proprietor":
        return None
    if not hasattr(membership, _SCOPE):
        setattr(membership, _SCOPE, campus_scope_for(membership))
    return getattr(membership, _SCOPE)


def _remembered(membership, name, build):
    if not hasattr(membership, name):
        setattr(membership, name, build())
    return getattr(membership, name)


def _forget(membership, *names) -> None:
    for name in names:
        if hasattr(membership, name):
            delattr(membership, name)


def sees_campus(membership, campus_id) -> bool:
    """Whether something placed on this campus ('' or None for no campus) is this membership's to see."""
    limited_to = scope(membership)
    return limited_to is None or (campus_id or "") == limited_to


def require_campus(membership, campus_id, *, what: str = "this record") -> None:
    if not sees_campus(membership, campus_id):
        raise Rejected(f"You look after one campus only, and {what} is not on it.")


def real_campus(school, campus_id) -> str:
    """The campus id, if it names one of this school's campuses ('' for none); otherwise Rejected."""
    campus_id = str(campus_id or "").strip()
    if not campus_id:
        return ""
    from apps.structure.constants import CAMPUS
    from apps.sync.models import SyncRecord

    if not SyncRecord.objects.filter(school=school, entity_type=CAMPUS, entity_id=campus_id, deleted=False).exists():
        raise Rejected("Choose a real campus.")
    return campus_id


# -- classes ---------------------------------------------------------------------------------------


def _key(class_name) -> str:
    return str(class_name or "").strip().casefold()


def _sections(membership) -> list[dict]:
    from apps.structure.constants import SECTION
    from apps.sync.models import SyncRecord

    rows = SyncRecord.objects.filter(school_id=membership.school_id, entity_type=SECTION, deleted=False)
    return [payload or {} for payload in rows.values_list("payload", flat=True)]


def _one_campus_each(pairs) -> dict[str, str]:
    """key -> campus for every key whose entries all name the same campus ('' counts as a campus of its own, so a
    key split between a campus and none has no campus)."""
    found: dict[str, set] = {}
    for key, campus_id in pairs:
        if key:
            found.setdefault(key, set()).add(campus_id or "")
    return {key: next(iter(campuses)) for key, campuses in found.items() if len(campuses) == 1}


def _stage_campuses(membership) -> dict[str, str]:
    """Each stage (Nursery, Primary, Secondary, ...) whose sections are all on one campus, and that campus."""
    return _remembered(
        membership, _STAGES, lambda: _one_campus_each((_key(s.get("stage")), s.get("campusId")) for s in _sections(membership))
    )


def effective_class_campus(membership, campus_id, section) -> str:
    """A class's campus: its own, or else its stage's (a class's `section` is its stage, as in
    access.require_stage_access). '' when it has neither."""
    return campus_id or _stage_campuses(membership).get(_key(section), "")


def _class_campuses(membership) -> dict[str, str]:
    """Each class of the school (by name, case ignored) and its campus ('' when it has none)."""

    def build():
        from apps.academics.models import AcademicClass

        rows = AcademicClass.objects.filter(school_id=membership.school_id).values_list("name", "section", "campus_id")
        return {_key(name): effective_class_campus(membership, campus, section) for name, section, campus in rows}

    return _remembered(membership, _CLASSES, build)


def forget_classes(membership) -> None:
    """A class was just written: the next question about classes reads them again."""
    _forget(membership, _CLASSES, _CLASS_IDS, _STAGES)


def class_campus(membership, class_name) -> str:
    """The campus of the class with this name ('' for no campus, or no such class)."""
    return _class_campuses(membership).get(_key(class_name), "")


def sees_class(membership, class_name) -> bool:
    """Whether this membership may see records about this class. Always true for the whole school."""
    return scope(membership) is None or sees_campus(membership, class_campus(membership, class_name))


def sees_class_id(membership, class_id) -> bool:
    """The same, for a class named by its id."""
    if scope(membership) is None:
        return True

    def build():
        from apps.academics.models import AcademicClass

        rows = AcademicClass.objects.filter(school_id=membership.school_id).values_list("id", "section", "campus_id")
        return {str(pk): effective_class_campus(membership, campus, section) for pk, section, campus in rows}

    return sees_campus(membership, _remembered(membership, _CLASS_IDS, build).get(str(class_id or ""), ""))


def sees_academic_class(membership, academic_class) -> bool:
    return scope(membership) is None or (
        academic_class is not None
        and sees_campus(membership, effective_class_campus(membership, academic_class.campus_id, academic_class.section))
    )


def sees_class_payload(membership, payload) -> bool:
    """Whether a synced class record (its own `campusId` and `section`) is on this membership's campus."""
    return scope(membership) is None or sees_campus(
        membership, effective_class_campus(membership, payload.get("campusId"), payload.get("section"))
    )


def sees_record(membership, payload, *class_fields: str) -> bool:
    """Whether a record naming these class fields is within this membership's campus. A record that names
    no class at all is not about one campus, so it stays as it was."""
    if scope(membership) is None:
        return True
    named = [payload.get(name) for name in class_fields if str(payload.get(name) or "").strip()]
    return all(sees_class(membership, name) for name in named)


def sees_any(membership, payload, *class_fields: str) -> bool:
    """Whether at least one class this record names is on this membership's campus (a move from one
    campus to another is seen from both ends)."""
    if scope(membership) is None:
        return True
    named = [payload.get(name) for name in class_fields if str(payload.get(name) or "").strip()]
    return not named or any(sees_class(membership, name) for name in named)


def require_class(membership, class_name, *, what: str = "this class") -> None:
    """Raises Rejected unless this membership's campus (if any) holds this class."""
    if not sees_class(membership, class_name):
        raise Rejected(f"You look after one campus only, and {what} is not on it.")


def require_record(membership, payload: dict | None, *class_fields: str, what: str = "this record") -> None:
    """Raises Rejected unless every class this record names is on this membership's campus."""
    if payload is None:
        return
    for name in class_fields:
        value = str(payload.get(name) or "").strip()
        if value:
            require_class(membership, value, what=f"{what} ({value})")


# -- pupils ----------------------------------------------------------------------------------------


def _pupil_classes(membership) -> tuple[dict[str, str], dict[str, str]]:
    """(student code -> current class, student id -> current class), by each pupil's current enrolment
    (the latest active one, as apps.students.services.current_enrollment)."""

    def build():
        from apps.students.models import EnrollmentStatus, StudentEnrollment

        by_code, by_id = {}, {}
        rows = (
            StudentEnrollment.objects.filter(student__school_id=membership.school_id, status=EnrollmentStatus.ACTIVE)
            .order_by("started_at")
            .values_list("student_id", "student__student_code", "class_name")
        )
        for student_id, code, class_name in rows:  # the latest enrolment wins
            by_id[str(student_id)] = class_name
            by_code[code] = class_name
        return by_code, by_id

    return _remembered(membership, _STUDENTS, build)


def sees_student(membership, student) -> bool:
    """Whether this membership may see this pupil (apps.students.Student), by the class they are in now."""
    if scope(membership) is None:
        return True
    return sees_class(membership, _pupil_classes(membership)[1].get(str(student.id), ""))


def sees_student_id(membership, student_id) -> bool:
    """The same, for a pupil named by their id."""
    if scope(membership) is None:
        return True
    return sees_class(membership, _pupil_classes(membership)[1].get(str(student_id or ""), ""))


def sees_student_code(membership, code) -> bool:
    """The same, for a pupil named by their student code (what synced records carry as `studentId`)."""
    if scope(membership) is None:
        return True
    return sees_class(membership, _pupil_classes(membership)[0].get(str(code or ""), ""))


def require_student_code(membership, code, *, what: str = "this pupil") -> None:
    if not sees_student_code(membership, code):
        raise Rejected(f"You look after one campus only, and {what} is not on it.")


def sees_pupil(membership, payload, code_field: str = "studentId", class_field: str | None = "className") -> bool:
    """Whether a record about one pupil is on this membership's campus: by the pupil's current class when the
    record names a pupil on the roll, otherwise by the class it names (when it has a class field)."""
    if scope(membership) is None:
        return True
    by_code = _pupil_classes(membership)[0]
    code = str(payload.get(code_field) or "")
    if code in by_code:
        return sees_class(membership, by_code[code])
    return class_field is not None and sees_class(membership, payload.get(class_field))


def require_pupil(membership, payload: dict | None, code_field: str = "studentId", class_field: str | None = "className",
                  *, what: str = "this pupil") -> None:
    if payload is not None and not sees_pupil(membership, payload, code_field, class_field):
        raise Rejected(f"You look after one campus only, and {what} is not on it.")


def student_ids(membership) -> set | None:
    """The ids of the pupils on this membership's campus, for filtering a query; None for the whole school."""
    if scope(membership) is None:
        return None
    return {pk for pk, class_name in _pupil_classes(membership)[1].items() if sees_class(membership, class_name)}


# -- staff -----------------------------------------------------------------------------------------


def staff_campus(membership, payload) -> str:
    """A staff record's campus: its own `campusId`, or else the campus of the section it names. The staff form's
    "Section or work area" is typed freely, so it may name a section ("Primary School") or its stage ("Primary"):
    either counts, as long as every section it could mean is on one campus (Campus Comparison counts staff the
    same way, lib/features/proprietor/data/owner_campuses.dart). '' when it has neither."""
    payload = payload or {}
    own = payload.get("campusId") or ""
    if own:
        return own
    names = _remembered(membership, _SECTION_NAMES, lambda: _one_campus_each(_section_keys(_sections(membership))))
    return names.get(_key(payload.get("section")), "")


def _section_keys(sections):
    for section in sections:
        for field in ("name", "stage"):
            yield _key(section.get(field)), section.get("campusId")


def _staff_campuses(membership) -> dict[str, str]:
    """Each staff record (by staff id) and its campus ('' when it has none), from the staff directory."""

    def build():
        from apps.staff.constants import DIRECTORY
        from apps.sync.models import SyncRecord

        rows = SyncRecord.objects.filter(school_id=membership.school_id, entity_type=DIRECTORY, deleted=False)
        return {entity_id: staff_campus(membership, payload) for entity_id, payload in rows.values_list("entity_id", "payload")}

    return _remembered(membership, _STAFF, build)


def sees_staff(membership, staff_id) -> bool:
    """Whether this membership may see this staff member's records, by the campus on their staff record."""
    if scope(membership) is None:
        return True
    return sees_campus(membership, _staff_campuses(membership).get(str(staff_id or ""), ""))


def sees_member(membership, member_id) -> bool:
    """The same, for a staff member named by their login (membership id): their linked staff record's campus."""
    if scope(membership) is None:
        return True

    def build():
        from apps.staff.constants import PROFILE
        from apps.sync.models import SyncRecord

        rows = SyncRecord.objects.filter(school_id=membership.school_id, entity_type=PROFILE, deleted=False)
        staff = _staff_campuses(membership)
        linked = {}
        for entity_id, payload in rows.values_list("entity_id", "payload"):
            member = (payload or {}).get("linkedMembershipId")
            if member:
                linked[str(member)] = staff.get(entity_id, "")
        return linked

    return sees_campus(membership, _remembered(membership, _MEMBERS, build).get(str(member_id or ""), ""))


def forget_staff(membership) -> None:
    """A staff record was just written: the next question about staff reads them again."""
    _forget(membership, _STAFF, _MEMBERS, _SECTION_NAMES)


def layout(membership) -> str | None:
    """A short fingerprint of where the school's classes and staff sit, for someone limited to one campus (None
    for the whole school). The sync pull sends it: when the owner moves a class, section or staff member, it
    changes, and the device pulls everything again, so records of what just joined the campus reach it."""
    if scope(membership) is None:
        return None
    import hashlib
    import json

    placed = {"classes": sorted(_class_campuses(membership).items()), "staff": sorted(_staff_campuses(membership).items())}
    return hashlib.sha256(json.dumps(placed, separators=(",", ":")).encode()).hexdigest()[:16]


# -- families --------------------------------------------------------------------------------------


def family_ids(membership) -> set[str] | None:
    """The families (apps.receivables, by id) with at least one child on this membership's campus now;
    None for the whole school."""
    pupils = student_ids(membership)
    if pupils is None:
        return None

    def build():
        from apps.receivables.models import FamilyStudent

        rows = FamilyStudent.objects.filter(school_id=membership.school_id, is_active=True, student_id__in=pupils)
        return {str(family_id) for family_id in rows.values_list("family_id", flat=True)}

    return _remembered(membership, _FAMILIES, build)


def sees_family(membership, family_id) -> bool:
    ids = family_ids(membership)
    return ids is None or str(family_id) in ids


def require_family(membership, family_id, *, what: str = "this family") -> None:
    if not sees_family(membership, family_id):
        raise Rejected(f"You look after one campus only, and {what} has no child on it.")
