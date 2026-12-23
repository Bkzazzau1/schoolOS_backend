"""Campus isolation: what someone limited to one campus may see and change.

The owner limits a person to one campus through a job assignment (a campus, or a section that belongs to a
campus - see access.campus_scope_for). From then on the school's records about pupils follow the pupil's
class: a class belongs to one campus (AcademicClass.campus_id), and class names are unique in a school, so a
record that names a class names its campus. A person limited to a campus is not sent records about other
campuses' classes, and cannot change them. A class not yet given a campus belongs to nobody's campus: only
people with the whole school see it, until a whole-school administrator places it.

Nobody else changes: the owner, and anyone without a campus-limited assignment, keep the whole school.

A device that already held records before its person was limited keeps them until the app filters them out
(lib/core/tenancy/campus_scope.dart); the server stops sending new ones and refuses changes either way.
"""

from apps.core.errors import Rejected

from .access import campus_scope_for

_SCOPE = "_campus_scope"
_CLASSES = "_campus_classes"


def scope(membership) -> str | None:
    """The one campus this membership is limited to, or None for the whole school. Remembered on the
    membership object for the rest of the request (a pull asks once per record)."""
    if membership.role == "proprietor":
        return None
    if not hasattr(membership, _SCOPE):
        setattr(membership, _SCOPE, campus_scope_for(membership))
    return getattr(membership, _SCOPE)


def _class_campuses(membership) -> dict[str, str]:
    """Each class of the school (by name, case ignored) and its campus ('' when it has none)."""
    if not hasattr(membership, _CLASSES):
        from apps.academics.models import AcademicClass

        rows = AcademicClass.objects.filter(school_id=membership.school_id).values_list("name", "campus_id")
        setattr(membership, _CLASSES, {name.strip().casefold(): campus or "" for name, campus in rows})
    return getattr(membership, _CLASSES)


def forget_classes(membership) -> None:
    """A class was just written: the next question about classes reads them again."""
    if hasattr(membership, _CLASSES):
        delattr(membership, _CLASSES)


def class_campus(membership, class_name) -> str:
    """The campus of the class with this name ('' for no campus, or no such class)."""
    return _class_campuses(membership).get(str(class_name or "").strip().casefold(), "")


def sees_class(membership, class_name) -> bool:
    """Whether this membership may see records about this class. Always true for the whole school."""
    campus = scope(membership)
    return campus is None or class_campus(membership, class_name) == campus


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


def sees_student(membership, student) -> bool:
    """Whether this membership may see this pupil (apps.students.Student), by the class they are in now."""
    if scope(membership) is None:
        return True
    from apps.students.services import current_enrollment

    enrollment = current_enrollment(student)
    return sees_class(membership, enrollment.class_name if enrollment else "")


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
