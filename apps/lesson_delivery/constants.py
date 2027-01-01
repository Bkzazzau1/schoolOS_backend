"""Lesson plan signing and printing (docs/contracts/lesson-plan-signing.md)."""

#: The duty the owner gives in Jobs & Delegation to let someone sign lesson plans (apps/owner/jobs/constants.py).
SIGN_DUTY = "lessonplans.sign"

#: The screens (apps/access/catalog): the teacher's, where plans are written, and the owner's, where they are signed.
TEACHER_SCREEN = "teacher.lesson-plans"
OWNER_SCREEN = "owner.lesson-plans"

#: A signer's own signature: a private picture, `ownerType` "staff_signature", `ownerId` their membership id. The
#: newest one is what they sign with; older ones stay, because each signed plan keeps the one it was signed with.
SIGNATURE_OWNER = "staff_signature"
SIGNATURE_CATEGORY = "personal_signature"

#: The most a signature picture the app sends may weigh, and the size it is kept at.
SIGNATURE_MAX_BYTES = 2 * 1024 * 1024
SIGNATURE_MAX_SIDE = (1200, 400)

#: What people are told (apps/notifications).
WAITING_KIND = "lesson_plan_to_sign"
SIGNED_KIND = "lesson_plan_signed"
RETURNED_KIND = "lesson_plan_returned"

#: The most plans one PDF carries: a whole term of a busy timetable fits.
MAX_PLANS_PER_PDF = 400
