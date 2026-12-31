"""Turn SkulGen Print orders on or off for a school, until the console has a switch for it (print.md 8, step 8)."""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.printing.models import PrintSchoolSetting
from apps.schools.models import School


class Command(BaseCommand):
    help = "Show, or turn on or off, whether a school may order printing: print_orders <school id> [on|off]."

    def add_arguments(self, parser):
        parser.add_argument("school", help="The school's id.")
        parser.add_argument("switch", nargs="?", choices=("on", "off"))

    def handle(self, *args, **options):
        school = School.objects.filter(id=options["school"]).first() if _uuid(options["school"]) else None
        if school is None:
            raise CommandError("There is no school with that id.")
        setting, _ = PrintSchoolSetting.objects.get_or_create(school=school)
        if options["switch"]:
            setting.enabled = options["switch"] == "on"
            setting.changed_at = timezone.now()
            setting.save(update_fields=["enabled", "changed_at"])
        self.stdout.write(f"SkulGen Print orders for {school.name}: {'on' if setting.enabled else 'off'}.")


def _uuid(value) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True
