"""A student's passport photograph: an ordinary file in SkulGen's media service,
attached to the student's registration (owner type `student_registration`, the
registration id as owner id, category `profile_photo`). The newest one that is
ready to show is the student's passport; older ones stay as history.
"""

from apps.media.constants import Status
from apps.media.models import MediaAsset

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
