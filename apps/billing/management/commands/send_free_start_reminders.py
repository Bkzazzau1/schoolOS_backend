"""Emails schools whose 30 days free are ending: a week before, and the day before. Run daily (skulgen-plan-reminders.timer)."""

from django.core.management.base import BaseCommand

from apps.billing.plan_emails import send_due_reminders


class Command(BaseCommand):
    help = "Email schools whose SkulGen free start ends within a week, or tomorrow."

    def handle(self, *args, **options):
        sent = send_due_reminders()
        self.stdout.write(f"Sent {sent['week']} week reminders and {sent['day']} day-before reminders.")
