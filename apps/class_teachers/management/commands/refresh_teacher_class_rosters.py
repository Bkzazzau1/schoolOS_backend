from django.core.management.base import BaseCommand

from apps.class_teachers.roster import publish_teacher_class_roster
from apps.schools.models import Membership, Role


class Command(BaseCommand):
    help = (
        "Republish every Teacher's private pupil roster from the canonical "
        "assignments and enrolments. Safe to run repeatedly."
    )

    def handle(self, *args, **options):
        count = 0
        teachers = Membership.objects.filter(role=Role.TEACHER).select_related(
            "school", "user"
        )
        for teacher in teachers.iterator():
            publish_teacher_class_roster(teacher)
            count += 1
        self.stdout.write(
            self.style.SUCCESS(f"Teacher class rosters refreshed: {count} teachers.")
        )
