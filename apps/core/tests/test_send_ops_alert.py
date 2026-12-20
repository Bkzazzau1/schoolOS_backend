import io

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


@override_settings(OPS_ALERT_EMAIL="ops@example.com", DEFAULT_FROM_EMAIL="SkulGen <hello@example.com>")
class SendOpsAlertTests(SimpleTestCase):
    def test_the_operators_are_emailed_the_message(self):
        out = io.StringIO()
        call_command("send_ops_alert", subject="SkulGen nightly backup FAILED", body="pg_dump: connection refused", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["ops@example.com"])
        self.assertEqual(sent.subject, "SkulGen nightly backup FAILED")
        self.assertIn("pg_dump: connection refused", sent.body)
        self.assertIn("ops@example.com", out.getvalue())

    def test_the_message_can_come_from_standard_input(self):
        call_command(
            "send_ops_alert", subject="Backup failed", body_stdin=True,
            stdin=io.StringIO("skulgen-backup: FAILED: not enough free disk\n"), stdout=io.StringIO(),
        )
        self.assertIn("not enough free disk", mail.outbox[0].body)

    def test_a_subject_cannot_carry_extra_header_lines(self):
        call_command("send_ops_alert", subject="Backup\nBcc: someone@example.com failed", stdout=io.StringIO())
        self.assertEqual(mail.outbox[0].subject, "Backup Bcc: someone@example.com failed")
        self.assertEqual(mail.outbox[0].bcc, [])

    @override_settings(OPS_ALERT_EMAIL="")
    def test_with_no_one_to_tell_it_says_so(self):
        with self.assertRaises(CommandError):
            call_command("send_ops_alert", subject="x", stdout=io.StringIO())
        self.assertEqual(mail.outbox, [])
