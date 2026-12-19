"""The console's Marketing pages: writing, checking, testing, sending, ending and
copying campaigns - for SkulGen's own staff only."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.announcements import termii
from apps.announcements.models import Campaign
from apps.announcements.tests import helpers

User = get_user_model()
PASSWORD = "a-long-test-password-1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class MarketingAccessTests(TestCase):
    def test_only_skulgen_staff_get_in(self):
        self.client.force_login(User.objects.create_user("owner@school.ng", PASSWORD))
        for name in ("console:marketing", "console:campaign_new"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)
        self.client.force_login(User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True))
        self.assertEqual(self.client.get(reverse("console:marketing")).status_code, 200)

    def test_the_old_announcements_address_lands_on_marketing(self):
        response = self.client.get("/console/announcements/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("console:marketing"))


@override_settings(PUBLIC_BASE_URL="https://api.skulgen.test")
class MarketingConsoleTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.ops)
        self.school, self.owner = helpers.school("Kaduna Academy", state="kaduna", lga="Chikun", owner_email="owner@school.ng")
        self.other, _ = helpers.school("Kano Academy", state="kano")

    def form(self, **overrides):
        data = {
            "title": "Pay for the year",
            "body": "Get two months free.\nOffer ends Jan 31.",
            "by_popup": "on",
            "by_email": "on",
            "kind": "marketing",
            "audience_groups": ["owners"],
            "school_scope": "filtered",
            "states": ["kaduna"],
            "button_label": "See the offer",
            "button_url": "https://skulgen.com/offer",
        }
        data.update(overrides)
        return data

    def test_the_form_page_lists_states_lgas_and_schools(self):
        page = self.client.get(reverse("console:campaign_new"))
        self.assertContains(page, "Akwa Ibom")
        self.assertContains(page, "Chikun")
        self.assertContains(page, "Kano Academy")

    def test_writing_a_draft_with_a_picture_then_checking_who_it_reaches(self):
        data = self.form(picture=SimpleUploadedFile("offer.png", PNG, content_type="image/png"))
        response = self.client.post(reverse("console:campaign_new"), data)
        campaign = Campaign.objects.get()
        self.assertRedirects(response, reverse("console:campaign_detail", args=[campaign.id]))
        self.assertEqual((campaign.status, campaign.picture_type, campaign.states), ("draft", "image/png", ["kaduna"]))
        page = self.client.get(reverse("console:campaign_detail", args=[campaign.id]))
        self.assertContains(page, "Who it reaches, as things stand")
        self.assertContains(page, "Kaduna Academy")
        self.assertNotContains(page, "Kano Academy")
        self.assertContains(page, "Send now")

    def test_a_problem_keeps_what_was_typed(self):
        response = self.client.post(reverse("console:campaign_new"), self.form(button_url="", title="Keep me"))
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "A button needs both", status_code=400)
        self.assertContains(response, 'value="Keep me"', status_code=400)
        self.assertFalse(Campaign.objects.exists())

    def test_a_picture_that_is_not_png_or_jpeg_or_too_big_is_refused(self):
        bad = SimpleUploadedFile("offer.gif", b"GIF89a" + b"\x00" * 10, content_type="image/gif")
        response = self.client.post(reverse("console:campaign_new"), self.form(picture=bad))
        self.assertContains(response, "PNG or JPEG", status_code=400)
        huge = SimpleUploadedFile("big.png", PNG + b"\x00" * (1024 * 1024), content_type="image/png")
        response = self.client.post(reverse("console:campaign_new"), self.form(picture=huge))
        self.assertContains(response, "larger than 1 MB", status_code=400)

    def test_sending_a_test_email_then_the_campaign(self):
        self.client.post(reverse("console:campaign_new"), self.form())
        campaign = Campaign.objects.get()
        url = reverse("console:campaign_detail", args=[campaign.id])
        self.client.post(url, {"action": "test_email", "to": "me@skulgen.com"})
        self.assertEqual(mail.outbox[0].to, ["me@skulgen.com"])
        self.assertNotIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.client.post(url, {"action": "send"})
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, "scheduled")
        from apps.announcements import sending

        sending.run(budget_seconds=5)
        page = self.client.get(url)
        self.assertContains(page, "Numbers")
        self.assertEqual(mail.outbox[-1].to, ["owner@school.ng"])
        self.client.post(url, {"action": "end"})
        campaign.refresh_from_db()
        self.assertIsNotNone(campaign.effective_until)
        self.assertContains(self.client.get(reverse("console:marketing")), "ended")

    def test_a_draft_that_cannot_be_sent_says_why(self):
        self.client.post(reverse("console:campaign_new"), self.form(audience_groups=[], by_popup="", by_email=""))
        page = self.client.get(reverse("console:campaign_detail", args=[Campaign.objects.get().id]))
        self.assertContains(page, "Tick at least one way")
        self.assertNotContains(page, "Send now")

    @override_settings(TERMII_API_KEY="k", TERMII_BASE_URL="https://t.test", TERMII_SENDER_ID="SkulGen")
    def test_sending_a_test_text(self):
        self.client.post(reverse("console:campaign_new"), self.form(by_sms="on", sms_text="SkulGen: 2 months free."))
        campaign = Campaign.objects.get()
        with mock.patch.object(termii, "send", return_value="t-1") as send:
            self.client.post(reverse("console:campaign_detail", args=[campaign.id]), {"action": "test_sms", "phone": "08031234567"})
        send.assert_called_once_with("2348031234567", "SkulGen: 2 months free.")

    def test_a_sent_campaign_cannot_be_edited_but_can_be_copied(self):
        campaign = helpers.campaign(title="Old offer")
        response = self.client.get(reverse("console:campaign_edit", args=[campaign.id]))
        self.assertRedirects(response, reverse("console:campaign_detail", args=[campaign.id]))
        response = self.client.post(reverse("console:campaign_detail", args=[campaign.id]), {"action": "copy"})
        fresh = Campaign.objects.exclude(id=campaign.id).get()
        self.assertRedirects(response, reverse("console:campaign_edit", args=[fresh.id]))
        self.assertEqual((fresh.title, fresh.status), ("Old offer", "draft"))

    def test_editing_a_draft_keeps_its_picture_unless_removed(self):
        campaign = helpers.campaign(status="draft", effective_from=None, picture=PNG, picture_type="image/png")
        url = reverse("console:campaign_edit", args=[campaign.id])
        self.assertContains(self.client.get(url), "Remove this picture")
        self.client.post(url, self.form(title="New title"))
        campaign.refresh_from_db()
        self.assertEqual((campaign.title, campaign.picture_type), ("New title", "image/png"))
        self.client.post(url, self.form(remove_picture="on"))
        campaign.refresh_from_db()
        self.assertEqual(campaign.picture_type, "")

    def test_the_organization_page_sets_a_schools_state_and_lga(self):
        url = reverse("console:organization_detail", args=[self.other.organization_id])
        self.client.post(url, {"action": "set_place", "school_id": self.other.id, "state": "kano", "lga": "Fagge"})
        self.other.refresh_from_db()
        self.assertEqual((self.other.state, self.other.lga), ("kano", "Fagge"))
        self.client.post(url, {"action": "set_place", "school_id": self.other.id, "state": "nowhere", "lga": "x"})
        self.other.refresh_from_db()
        self.assertEqual(self.other.state, "kano")
