"""Email through Brevo's API: what is sent, and what happens when Brevo says no."""

import json
import urllib.error
from io import BytesIO
from unittest import mock

from django.core.mail import EmailMessage, EmailMultiAlternatives, get_connection
from django.test import SimpleTestCase, override_settings

from apps.core.brevo_mail import ENDPOINT, BrevoError

BACKEND = "apps.core.brevo_mail.BrevoAPIBackend"


class Answer:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@override_settings(EMAIL_BACKEND=BACKEND, BREVO_API_KEY="xkeysib-test", DEFAULT_FROM_EMAIL="SkulGen <hello@skulgen.com>")
class BrevoBackendTests(SimpleTestCase):
    def send(self, message):
        with mock.patch("urllib.request.urlopen", return_value=Answer()) as opened:
            count = message.send()
        request = opened.call_args.args[0]
        return count, request, json.loads(request.data)

    def test_a_plain_email_goes_to_brevo_with_the_key_and_every_address(self):
        message = EmailMultiAlternatives(
            "Your code", "Your SkulGen verification code is 123456", None, ["ada@school.ng"],
            bcc=["b@school.ng"], reply_to=["office@school.ng"],
        )
        count, request, body = self.send(message)
        self.assertEqual((count, request.full_url, request.get_header("Api-key")), (1, ENDPOINT, "xkeysib-test"))
        self.assertEqual(body["sender"], {"email": "hello@skulgen.com", "name": "SkulGen"})
        self.assertEqual((body["to"], body["bcc"]), ([{"email": "ada@school.ng"}], [{"email": "b@school.ng"}]))
        self.assertEqual(body["replyTo"], {"email": "office@school.ng"})
        self.assertEqual((body["subject"], body["textContent"]), ("Your code", "Your SkulGen verification code is 123456"))
        self.assertNotIn("htmlContent", body)

    def test_a_named_sender_and_an_html_version_are_kept(self):
        message = EmailMultiAlternatives("Hi", "text", "BrightGate via SkulGen <hello@skulgen.com>", ["a@b.ng"])
        message.attach_alternative("<p>html</p>", "text/html")
        _, _, body = self.send(message)
        self.assertEqual(body["sender"], {"email": "hello@skulgen.com", "name": "BrightGate via SkulGen"})
        self.assertEqual((body["textContent"], body["htmlContent"]), ("text", "<p>html</p>"))

    def test_a_refusal_is_raised_with_brevos_reason_unless_told_to_stay_quiet(self):
        refused = urllib.error.HTTPError(ENDPOINT, 400, "Bad Request", {}, BytesIO(b'{"message":"sender not valid"}'))
        with mock.patch("urllib.request.urlopen", side_effect=refused):
            with self.assertRaisesMessage(BrevoError, "sender not valid"):
                EmailMessage("s", "b", None, ["a@b.ng"]).send()
            self.assertEqual(EmailMessage("s", "b", None, ["a@b.ng"]).send(fail_silently=True), 0)

    def test_no_connection_is_a_clear_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")):
            with self.assertRaisesMessage(BrevoError, "Could not reach Brevo"):
                get_connection().send_messages([EmailMessage("s", "b", None, ["a@b.ng"])])
