"""Sending a campaign: inbox messages, the email and SMS queue, ending it, and
the two links in its emails."""

import io
import json
import urllib.error
from unittest import mock
from zoneinfo import ZoneInfo

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.notifications.models import Notification

from .. import sending, services, termii
from ..models import CampaignDelivery, CampaignStatus
from . import helpers

TERMII = {
    "TERMII_API_KEY": "test-key",
    "TERMII_BASE_URL": "https://example.termii.test",
    "TERMII_SENDER_ID": "SkulGen",
    "TERMII_CHANNEL": "generic",
}
LAGOS = ZoneInfo("Africa/Lagos")
# Tomorrow, so a campaign sent "now" is already due by then.
_TOMORROW = (timezone.now() + timezone.timedelta(days=1)).astimezone(LAGOS)
NOON = _TOMORROW.replace(hour=12, minute=0, second=0, microsecond=0)
NIGHT = _TOMORROW.replace(hour=22, minute=0, second=0, microsecond=0)


@override_settings(PUBLIC_BASE_URL="https://api.skulgen.test", **TERMII)
class SendingTests(TestCase):
    def setUp(self):
        self.school, self.owner = helpers.school(owner_email="owner@school.ng", owner_phone="08030000001")
        self.teacher = helpers.member(self.school, "teacher", email="teacher@school.ng")
        self.parent = helpers.member(self.school, "parent", parent_phone="08030000002")

    def draft(self, **fields):
        fields.setdefault("status", "draft")
        fields.setdefault("effective_from", None)
        return helpers.campaign(**fields)

    def send_and_run(self, campaign, now=NOON):
        services.send(campaign)
        with mock.patch.object(termii, "send", return_value="termii-1") as sms:
            sending.run(now, budget_seconds=30)
        campaign.refresh_from_db()
        return sms

    def test_sending_only_schedules_then_the_sender_does_the_rest(self):
        campaign = self.draft(by_inbox=True, by_email=True, by_sms=True, sms_text="SkulGen: 2 months free.")
        services.send(campaign)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SCHEDULED)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

        with mock.patch.object(termii, "send", return_value="termii-1") as sms:
            sending.run(NOON, budget_seconds=30)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENT)
        self.assertEqual(Notification.objects.filter(kind="campaign").count(), 3)
        notification = Notification.objects.filter(kind="campaign").first()
        self.assertEqual(notification.data["campaignId"], str(campaign.id))
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["owner@school.ng", "teacher@school.ng"])
        self.assertEqual(sorted(call.args[0] for call in sms.call_args_list), ["2348030000001", "2348030000002"])
        self.assertEqual(campaign.reach["people"], 3)
        self.assertEqual(services.numbers(campaign)["email"]["sent"], 2)
        self.assertEqual(services.numbers(campaign)["sms"]["sent"], 2)
        self.assertEqual(services.numbers(campaign)["inbox"]["delivered"], 3)

    def test_a_campaign_set_for_later_waits_for_its_time(self):
        later = timezone.now() + timezone.timedelta(hours=2)
        campaign = self.draft(by_email=True, effective_from=later)
        services.send(campaign)
        sending.run(timezone.now(), budget_seconds=5)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SCHEDULED)
        self.assertEqual(len(mail.outbox), 0)
        sending.run(later + timezone.timedelta(minutes=1), budget_seconds=5)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENT)
        self.assertEqual(len(mail.outbox), 2)

    def test_marketing_email_has_an_unsubscribe_link_and_a_counted_button(self):
        campaign = self.draft(by_email=True, button_label="See the offer", button_url="https://skulgen.com/offer")
        self.send_and_run(campaign)
        message = mail.outbox[0]
        delivery = CampaignDelivery.objects.get(address=message.to[0])
        self.assertEqual(message.extra_headers["List-Unsubscribe"], f"<https://api.skulgen.test/m/u/{delivery.id}/>")
        self.assertEqual(message.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertIn(f"https://api.skulgen.test/m/c/{delivery.id}/", message.body)
        html = message.alternatives[0][0]
        self.assertIn("See the offer", html)
        self.assertIn(self.school.name, html)

    def test_a_service_notice_has_no_unsubscribe_and_reaches_people_who_turned_news_off(self):
        self.teacher.user.marketing_emails = False
        self.teacher.user.save(update_fields=["marketing_emails"])
        campaign = self.draft(by_email=True, is_marketing=False)
        self.send_and_run(campaign)
        self.assertEqual(len(mail.outbox), 2)
        self.assertNotIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.assertNotIn("/m/u/", mail.outbox[0].body)

    def test_people_who_turned_marketing_off_are_counted_not_sent(self):
        self.teacher.user.marketing_emails = False
        self.teacher.user.save(update_fields=["marketing_emails"])
        self.parent.user.marketing_sms = False
        self.parent.user.save(update_fields=["marketing_sms"])
        campaign = self.draft(by_email=True, by_sms=True, sms_text="Hi")
        sms = self.send_and_run(campaign)
        self.assertEqual([m.to[0] for m in mail.outbox], ["owner@school.ng"])
        self.assertEqual([c.args[0] for c in sms.call_args_list], ["2348030000001"])
        numbers = services.numbers(campaign)
        self.assertEqual((numbers["email"]["optedOut"], numbers["sms"]["optedOut"]), (1, 1))

    def test_texts_wait_for_the_morning_on_the_promotional_route(self):
        campaign = self.draft(by_sms=True, sms_text="Hi")
        sms = self.send_and_run(campaign, now=NIGHT)
        self.assertEqual(sms.call_count, 0)
        self.assertEqual(campaign.status, CampaignStatus.SENDING)
        self.assertEqual(services.numbers(campaign)["sms"]["waiting"], 2)
        with mock.patch.object(termii, "send", return_value="termii-2") as sms:
            sending.run(NOON + timezone.timedelta(days=1), budget_seconds=30)
        self.assertEqual(sms.call_count, 2)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENT)

    def test_ending_a_campaign_stops_what_it_has_not_sent(self):
        campaign = self.draft(by_popup=True, by_sms=True, sms_text="Hi")
        self.send_and_run(campaign, now=NIGHT)
        services.end(campaign)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENT)
        self.assertEqual(services.numbers(campaign)["sms"]["notSentEnded"], 2)
        with self.assertRaises(services.CampaignProblem):
            services.end(campaign)

    def test_a_failed_email_is_tried_again_then_given_up(self):
        campaign = self.draft(by_email=True, audience_groups=["staff"])
        services.send(campaign)
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=RuntimeError("Brevo refused")):
            for _ in range(sending.MAX_ATTEMPTS):
                sending.run(NOON, budget_seconds=5)
        delivery = CampaignDelivery.objects.get(campaign=campaign)
        self.assertEqual((delivery.status, delivery.attempts), ("failed", 3))
        self.assertIn("Brevo refused", delivery.detail)
        sending.run(NOON, budget_seconds=5)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENT)

    def test_a_text_termii_refuses_for_good_is_not_tried_again(self):
        campaign = self.draft(by_sms=True, sms_text="Hi", audience_groups=["owners"])
        services.send(campaign)
        with mock.patch.object(termii, "send", side_effect=termii.SmsError("Termii: Invalid Sender Id", permanent=True)):
            sending.run(NOON, budget_seconds=5)
        delivery = CampaignDelivery.objects.get(campaign=campaign)
        self.assertEqual((delivery.status, delivery.attempts), ("failed", 1))

    def test_a_scheduled_campaign_can_be_taken_back_and_a_draft_cannot_be_sent_twice(self):
        campaign = self.draft(by_email=True, effective_from=timezone.now() + timezone.timedelta(days=1))
        services.send(campaign)
        with self.assertRaises(services.CampaignProblem):
            services.send(campaign)
        services.unschedule(campaign)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.DRAFT)

    def test_it_cannot_be_sent_with_nothing_ticked_or_sms_not_connected(self):
        nothing = self.draft(by_popup=False, audience_groups=[])
        with self.assertRaises(services.CampaignProblem) as caught:
            services.send(nothing)
        self.assertIn("Tick at least one way", str(caught.exception))
        self.assertIn("Tick who it is for", str(caught.exception))
        with override_settings(TERMII_API_KEY=""):
            with self.assertRaises(services.CampaignProblem) as caught:
                services.send(self.draft(by_sms=True, sms_text="Hi"))
        self.assertIn("SMS is not connected", str(caught.exception))

    def test_copy_makes_a_new_draft(self):
        campaign = helpers.campaign(by_email=True, school_scope="chosen", schools=[self.school])
        fresh = services.copy(campaign)
        self.assertEqual(fresh.status, "draft")
        self.assertEqual(list(fresh.schools.all()), [self.school])


@override_settings(PUBLIC_BASE_URL="https://api.skulgen.test", SIGN_IN_WEB_URL="https://app.skulgen.test")
class EmailLinkTests(TestCase):
    def setUp(self):
        school, owner = helpers.school(owner_email="owner@school.ng")
        self.user = owner.user
        self.campaign = helpers.campaign(by_email=True, button_label="See it", button_url="https://skulgen.com/offer")
        self.delivery = CampaignDelivery.objects.create(
            campaign=self.campaign, channel="email", user=self.user, school=school, address="owner@school.ng",
            status="sent",
        )

    def test_the_button_is_counted_then_opens_its_link(self):
        response = self.client.get(f"/m/c/{self.delivery.id}/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://skulgen.com/offer")
        self.delivery.refresh_from_db()
        self.assertIsNotNone(self.delivery.clicked_at)

    def test_unsubscribe_asks_first_then_turns_marketing_email_off(self):
        page = self.client.get(f"/m/u/{self.delivery.id}/")
        self.assertContains(page, "Stop SkulGen news by email?")
        self.assertContains(page, "ow***@school.ng")
        self.user.refresh_from_db()
        self.assertTrue(self.user.marketing_emails)
        done = self.client.post(f"/m/u/{self.delivery.id}/", {"List-Unsubscribe": "One-Click"})
        self.assertContains(done, "You won't get SkulGen news by email")
        self.user.refresh_from_db()
        self.assertFalse(self.user.marketing_emails)
        self.assertTrue(self.user.marketing_sms)
        self.assertEqual(services.numbers(self.campaign)["email"]["unsubscribed"], 1)

    def test_an_unknown_link_is_not_found(self):
        self.assertEqual(self.client.get("/m/u/00000000-0000-0000-0000-000000000000/").status_code, 404)
        self.assertEqual(self.client.get("/m/c/00000000-0000-0000-0000-000000000000/").status_code, 404)


class _Answer(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@override_settings(**TERMII)
class TermiiTests(TestCase):
    def test_it_sends_what_termii_documents_and_returns_the_message_id(self):
        answer = _Answer(json.dumps({"code": "ok", "message_id": "3017", "message": "Successfully Sent"}).encode())
        with mock.patch("urllib.request.urlopen", return_value=answer) as urlopen:
            self.assertEqual(termii.send("2348030000001", "Hello"), "3017")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.termii.test/api/sms/send")
        self.assertEqual(request.get_header("User-agent"), "SkulGen/1.0 (+https://skulgen.com)")  # not Python's default name
        self.assertEqual(
            json.loads(request.data),
            {"api_key": "test-key", "to": "2348030000001", "from": "SkulGen", "sms": "Hello", "type": "plain", "channel": "generic"},
        )

    def test_a_refusal_is_permanent_but_a_server_error_is_not(self):
        def refusal(code):
            return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b'{"message": "Invalid Sender Id"}'))

        with mock.patch("urllib.request.urlopen", side_effect=refusal(400)):
            with self.assertRaises(termii.SmsError) as caught:
                termii.send("2348030000001", "Hello")
        self.assertTrue(caught.exception.permanent)
        self.assertIn("Invalid Sender Id", str(caught.exception))
        with mock.patch("urllib.request.urlopen", side_effect=refusal(503)):
            with self.assertRaises(termii.SmsError) as caught:
                termii.send("2348030000001", "Hello")
        self.assertFalse(caught.exception.permanent)

    @override_settings(TERMII_API_KEY="")
    def test_without_a_key_it_says_so(self):
        self.assertFalse(termii.is_configured())
        with self.assertRaises(termii.SmsError):
            termii.send("2348030000001", "Hello")
