import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.smartcollect import jobs, lifecycle, switching


class Command(BaseCommand):
    help = (
        "Carry out the provider calls Smart Money Collection has queued (making and retiring families' collection accounts, store accounts "
        "included), end grace "
        "periods that are over, look again at any planned provider switch, and cancel parents' store orders left unpaid too long. Run once "
        "from cron, or as a worker with --loop."
    )

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running, waiting between rounds (a worker).")
        parser.add_argument("--interval", type=int, default=15, help="Seconds to wait between rounds with --loop (default 15).")
        parser.add_argument("--limit", type=int, default=None, help="Run at most this many jobs per round.")

    def round(self, limit):
        from apps.schoolstore import accounts as store_accounts, orders as store_orders

        ran = jobs.drain(limit=limit)
        ran += store_accounts.drain(limit=limit)  # families' store account numbers waiting to be made
        moved = lifecycle.process_grace()
        from apps.schools.models import School

        for school in School.objects.filter(pk__in=switching.ProviderSwitch.objects.filter(status__in=("scheduled", "ready_to_switch")).values("school_id")):
            switching.refresh(school)
        expired = store_orders.expire_unpaid()  # their held items go back on the shelf
        return ran, moved, expired

    def handle(self, *args, **options):
        while True:
            ran, moved, expired = self.round(options["limit"])
            self.stdout.write(
                f"{timezone.now():%H:%M:%S} jobs run: {ran}, accounts past their grace period: {moved}, unpaid store orders cancelled: {expired}"
            )
            if not options["loop"]:
                return
            time.sleep(options["interval"])
