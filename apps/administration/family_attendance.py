"""A Parent receives their own children's gate attendance - and nobody else's.

Gate check-ins are office records, read by school leadership only, so a Parent's
Attendance screen had nothing to show at a real school. A check-in names the
pupil and class it was recorded for (it carries no student id), so a Parent is
sent exactly the events whose pupil and class match one of the children the
school has linked to that Parent's own account, without the office's own note.
"""

from apps.schoollife.framework import SchoolLifeHandler
from apps.schools.models import Role
from apps.students.models import EnrollmentStatus, GuardianLink

_OFFICE_ONLY_FIELDS = ("note",)
_CACHE = "_family_attendance_children"


def _key(value) -> str:
    return " ".join(str(value or "").lower().split())


def _children(membership) -> set:
    """(name, class) of each linked child still enrolled, worked out once per request."""

    cached = getattr(membership, _CACHE, None)
    if cached is not None:
        return cached
    links = (
        GuardianLink.objects.filter(
            account_user_id=membership.user_id,
            student__school_id=membership.school_id,
        )
        .select_related("student")
        .prefetch_related("student__enrollments")
    )
    children = set()
    for link in links:
        for enrollment in link.student.enrollments.all():
            if enrollment.status == EnrollmentStatus.ACTIVE:
                children.add((_key(link.student.full_name), _key(enrollment.class_name)))
    setattr(membership, _CACHE, children)
    return children


class AttendanceEventHandler(SchoolLifeHandler):
    def visible(self, membership, payload):
        if membership.role != Role.PARENT:
            return super().visible(membership, payload)
        if not membership.is_active:
            return None
        child = (_key(payload.get("student")), _key(payload.get("className")))
        if not child[0] or child not in _children(membership):
            return None
        return {key: value for key, value in payload.items() if key not in _OFFICE_ONLY_FIELDS}
