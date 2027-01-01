"""Who sees a school's attendance, and who decides how many registers a day a stage calls
(docs/contracts/attendance-register.md).

- The head of a stage sees its registers, read-only, and sets how many a day it calls (1, 2 or 3): the
  principal for Secondary, and a section head (a `sectionHead` job assignment) for their own stage, such as
  the Head of Nursery or Primary's Headmaster or Headmistress.
- The owner sees every stage and may set any. The administrator sees every stage but sets none.
- Someone limited to one campus sees only that campus's classes.
Class teachers call their own class's registers (apps/class_register/handlers.py); nobody else writes them.
"""

from apps.owner.jobs import campus
from apps.owner.jobs.access import stage_scope_for
from apps.schools.models import Role

_REMEMBERED = "_attendance_access"


def _same(a: str, b: str) -> bool:
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def own_stage(membership) -> str | None:
    """The one stage this person heads, if they head one."""
    if membership.role == Role.PRINCIPAL:
        return "secondary"
    cache = membership.__dict__.setdefault(_REMEMBERED, {})
    if "stage" not in cache:
        cache["stage"] = stage_scope_for(membership)
    return cache["stage"]


def heads_stage(membership, stage: str) -> bool:
    """Whether this person sets how many registers a day this stage calls."""
    if not membership.is_active:
        return False
    if membership.role == Role.PROPRIETOR:
        return True
    if membership.role in (Role.PARENT, Role.STUDENT, Role.ALUMNI):
        return False
    own = own_stage(membership)
    return own is not None and _same(own, stage)


def sees_stage(membership, stage: str) -> bool:
    """Whether this person sees this stage's registers."""
    if membership.is_active and membership.role == Role.ADMINISTRATOR:
        return True
    return heads_stage(membership, stage)


def sees_attendance(membership) -> bool:
    """Whether this person sees any stage's registers at all."""
    if not membership.is_active or membership.role in (Role.PARENT, Role.STUDENT, Role.ALUMNI):
        return False
    if membership.role in (Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL):
        return True
    return own_stage(membership) is not None


def sees_class(membership, academic_class) -> bool:
    return sees_stage(membership, academic_class.section) and campus.sees_academic_class(membership, academic_class)
