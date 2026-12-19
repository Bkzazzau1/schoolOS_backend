from django.core.management.base import BaseCommand

from apps.announcements import sending


class Command(BaseCommand):
    help = (
        "Starts campaigns whose time has come and sends their waiting emails and texts "
        "(apps.announcements.sending). Run every minute by skulgen-campaigns.timer."
    )

    def add_arguments(self, parser):
        parser.add_argument("--budget", type=float, default=50.0, help="Seconds to spend sending (default 50).")

    def handle(self, *args, **options):
        result = sending.run(budget_seconds=options["budget"])
        if any(result.values()):
            self.stdout.write(
                f"Started {result['started']}, sent or tried {result['handled']}, finished {result['finished']}."
            )
