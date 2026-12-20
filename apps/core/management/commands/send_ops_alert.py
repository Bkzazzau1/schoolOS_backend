"""Email SkulGen's own operators about something on the server that needs a person - a nightly backup
that failed, for instance (deploy/skulgen-backup-alert.service). Goes to OPS_ALERT_EMAIL through the
same mail backend as every other SkulGen email."""

import sys

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Email SkulGen's operators (OPS_ALERT_EMAIL) about something on the server that needs a person."
    stealth_options = ("stdin",)  # tests hand in their own standard input

    def add_arguments(self, parser):
        parser.add_argument("--subject", required=True)
        parser.add_argument("--body", default="", help="The message. With --body-stdin, read from standard input instead.")
        parser.add_argument("--body-stdin", action="store_true")

    def handle(self, *args, subject, body, body_stdin, **options):
        recipient = (getattr(settings, "OPS_ALERT_EMAIL", "") or "").strip()
        if not recipient:
            raise CommandError("OPS_ALERT_EMAIL is not set; there is no one to tell.")
        if body_stdin:
            body = (options.get("stdin") or sys.stdin).read()
        subject = " ".join(subject.split())[:200]
        send_mail(
            subject=subject,
            message=(body.strip() or subject) + "\n\n- sent by SkulGen's server (send_ops_alert)\n",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            fail_silently=False,
        )
        self.stdout.write(f"Alert sent to {recipient}.")
