"""A student's passport photograph: an ordinary file in SkulGen's media service,
attached to the student's registration (owner type `student_registration`, the
registration id as owner id, category `profile_photo`). The newest one that is
ready to show is the student's passport; older ones stay as history.
"""

from apps.media.constants import Status
from apps.media.models import MediaAsset
from apps.schools.models import Role

OWNER_TYPE = "student_registration"
CATEGORY = "profile_photo"


def current(school, registration_id: str) -> MediaAsset | None:
    return (
        MediaAsset.objects.filter(
            school=school,
            owner_type=OWNER_TYPE,
            owner_id=registration_id,
            category=CATEGORY,
            status=Status.AVAILABLE,
        )
        .order_by("-created_at")
        .first()
    )


#: Who sees every student's passport in the school: the same people who see
#: the registration itself (StudentRegistrationHandler.visible).
SCHOOL_WIDE_ROLES = {Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL}

#: A passport is a small JPEG (480 x 640); nothing bigger is ever sent from here.
MAX_BYTES = 6 * 1024 * 1024


def of_student(student) -> MediaAsset | None:
    """The current passport of a canonical Student, through their registration."""
    from .models import StudentRegistration

    registration = StudentRegistration.objects.filter(student=student).only("registration_id").first()
    return current(student.school, registration.registration_id) if registration else None


def may_see(membership, student) -> bool:
    """The school's owner, administrator and principal see any student's
    passport; a student their own; a parent only their own child's - so it can
    be printed on that child's report card. Support staff see them at a school
    with a fingerprint reader in use, to check a face at the gate."""
    from .models import GuardianLink

    from apps.owner.jobs import campus

    if membership.school_id != student.school_id:
        return False
    if membership.role in SCHOOL_WIDE_ROLES:
        # Unless the owner limited them to one campus: then only that campus's pupils.
        return campus.sees_student(membership, student)
    if membership.role == Role.STAFF:
        if not campus.sees_student(membership, student):
            return False
        # Support staff recording arrivals with the school's fingerprint reader check the face
        # against the photograph. Only at a school that has a reader in use.
        from apps.fingerprints.services import readers_in_use

        return bool(readers_in_use(membership.school_id))
    if membership.role == Role.STUDENT:
        return student.account_user_id is not None and student.account_user_id == membership.user_id
    if membership.role == Role.PARENT:
        return GuardianLink.objects.filter(student=student, account_user_id=membership.user_id).exists()
    return False
