"""Which pupils are a signed-in parent's own children.

A parent is tied to a child by a guardian link the school created. Fee records
(the fee schedule, receipts, an approved discount) are kept by the Finance
Office for the whole school; this is how those records know "this one is about
the asking parent's own child" without showing any family another's money.
"""

from apps.schools.models import Role

from .models import GuardianLink

_CACHE = "_own_children"


def own_children(membership) -> tuple[frozenset[str], frozenset[str]]:
    """(student ids, lower-cased names) of this parent's linked children; empty for anyone else."""
    cached = getattr(membership, _CACHE, None)
    if cached is None:
        if membership.role != Role.PARENT or not membership.is_active:
            cached = (frozenset(), frozenset())
        else:
            students = [
                link.student
                for link in GuardianLink.objects.filter(
                    account_user_id=membership.user_id, student__school_id=membership.school_id
                ).select_related("student")
            ]
            cached = (
                frozenset(student.student_code for student in students),
                frozenset(student.full_name.strip().casefold() for student in students),
            )
        setattr(membership, _CACHE, cached)
    return cached
