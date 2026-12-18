"""Keep each Teacher's private pupil roster in step with the canonical records.

A roster changes when the Teacher's responsibilities change (a teaching or
class-teacher assignment starts, ends or is handed over) and when the pupils of
one of those classes change (enrolment, class change, leaving, a corrected name
or guardian).
"""

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.academics.models import EnrollmentAcademicContext, TeachingAssignment
from apps.schools.models import Membership, Role
from apps.students.models import GuardianLink, Student, StudentEnrollment

from .models import ClassTeacherAssignment
from .roster import (
    publish_rosters_for_enrollment,
    publish_rosters_for_student,
    publish_teacher_class_roster,
)


@receiver(post_save, sender=TeachingAssignment)
@receiver(post_save, sender=ClassTeacherAssignment)
def refresh_roster_when_responsibility_changes(sender, instance, **kwargs):
    # A handover archives the outgoing Teacher's row (ended) and repoints the
    # live row, so both Teachers pass through here.
    publish_teacher_class_roster(instance.teacher_membership)


@receiver(post_save, sender=ClassTeacherAssignment)
def tell_families_who_the_class_teacher_is(sender, instance, **kwargs):
    # Each family's private record names their child's class teacher.
    from apps.students.parent_sync import publish_parent_family_links_for_student

    contexts = EnrollmentAcademicContext.objects.filter(
        academic_class=instance.academic_class, session=instance.session
    ).select_related("enrollment__student")
    for context in contexts:
        publish_parent_family_links_for_student(context.enrollment.student)


@receiver(post_save, sender=StudentEnrollment)
def refresh_roster_when_enrollment_changes(sender, instance, **kwargs):
    publish_rosters_for_enrollment(instance)


@receiver(post_save, sender=EnrollmentAcademicContext)
def refresh_roster_when_class_context_changes(sender, instance, **kwargs):
    publish_rosters_for_enrollment(instance.enrollment)


@receiver(post_save, sender=Student)
def refresh_roster_when_pupil_details_change(sender, instance, created, **kwargs):
    if created:
        return
    publish_rosters_for_student(instance)


@receiver(post_save, sender=GuardianLink)
@receiver(post_delete, sender=GuardianLink)
def refresh_roster_when_guardian_changes(sender, instance, **kwargs):
    publish_rosters_for_student(instance.student)


@receiver(post_save, sender=Membership)
def clear_roster_when_teacher_leaves(sender, instance, created, **kwargs):
    if created or instance.role != Role.TEACHER or instance.is_active:
        return
    publish_teacher_class_roster(instance)
