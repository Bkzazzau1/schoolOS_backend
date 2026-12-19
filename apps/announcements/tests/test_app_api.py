"""What the app sees: pop-ups for this person, the pop-up's seen/pressed reports,
campaign pictures, a person's SkulGen message settings, and a school's state and LGA."""

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.organizations.models import OrganizationMembership, OrganizationRole

from ..models import CampaignView
from . import helpers

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@override_settings(PUBLIC_BASE_URL="https://api.skulgen.test")
class PopupTests(APITestCase):
    def setUp(self):
        self.school, self.owner = helpers.school(state="kaduna")
        self.parent = helpers.member(self.school, "parent")
        self.other_school, self.other_owner = helpers.school("Other School", state="kano")

    def active(self, membership):
        self.client.force_authenticate(membership.user)
        response = self.client.get(f"/api/v1/schools/{membership.school_id}/announcements/active/")
        self.assertEqual(response.status_code, 200)
        return response.json()["announcements"]

    def test_a_pop_up_shows_only_to_the_people_and_schools_it_is_for(self):
        campaign = helpers.campaign(
            audience_groups=["owners"], school_scope="filtered", states=["kaduna"],
            button_label="See it", button_url="https://skulgen.com/x", picture=PNG, picture_type="image/png",
        )
        [shown] = self.active(self.owner)
        self.assertEqual(shown["id"], str(campaign.id))
        self.assertEqual(shown["buttonLabel"], "See it")
        self.assertEqual(shown["buttonUrl"], "https://skulgen.com/x")
        self.assertTrue(shown["pictureUrl"].startswith(f"https://api.skulgen.test/api/v1/campaigns/{campaign.id}/picture/"))
        self.assertIn("startsAt", shown)
        self.assertEqual(self.active(self.parent), [])
        self.assertEqual(self.active(self.other_owner), [])

    def test_drafts_campaigns_not_started_ended_or_without_a_pop_up_do_not_show(self):
        now = timezone.now()
        helpers.campaign(status="draft")
        helpers.campaign(status="scheduled", effective_from=now + timezone.timedelta(hours=1))
        helpers.campaign(effective_until=now - timezone.timedelta(seconds=1))
        helpers.campaign(by_popup=False, by_email=True)
        self.assertEqual(self.active(self.owner), [])

    def test_seen_and_pressed_are_recorded_once(self):
        campaign = helpers.campaign()
        self.client.force_authenticate(self.owner.user)
        base = f"/api/v1/schools/{self.school.id}/announcements/{campaign.id}"
        self.assertEqual(self.client.post(f"{base}/seen/").status_code, 204)
        self.assertEqual(self.client.post(f"{base}/seen/").status_code, 204)
        self.assertEqual(self.client.post(f"{base}/clicked/").status_code, 204)
        view = CampaignView.objects.get()
        self.assertEqual(view.membership, self.owner)
        self.assertIsNotNone(view.clicked_at)

    def test_reporting_a_pop_up_that_is_not_yours_is_not_found(self):
        campaign = helpers.campaign(audience_groups=["parents"])
        self.client.force_authenticate(self.owner.user)
        response = self.client.post(f"/api/v1/schools/{self.school.id}/announcements/{campaign.id}/seen/")
        self.assertEqual(response.status_code, 404)

    def test_someone_from_another_school_and_nobody_signed_in_are_refused(self):
        self.client.force_authenticate(self.other_owner.user)
        self.assertEqual(self.client.get(f"/api/v1/schools/{self.school.id}/announcements/active/").status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f"/api/v1/schools/{self.school.id}/announcements/active/").status_code, 401)

    def test_the_picture_is_served_to_anyone_and_a_missing_one_is_not_found(self):
        with_picture = helpers.campaign(picture=PNG, picture_type="image/png")
        response = self.client.get(f"/api/v1/campaigns/{with_picture.id}/picture/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response.content, PNG)
        self.assertEqual(self.client.get(f"/api/v1/campaigns/{helpers.campaign().id}/picture/").status_code, 404)


class MessagePreferencesTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user("ada@example.ng", "a-long-test-password-1")
        self.client.force_authenticate(self.user)

    def test_read_and_change(self):
        answer = self.client.get("/api/v1/me/messages/").json()
        self.assertEqual(answer, {"phone": "", "marketingEmails": True, "marketingSms": True, "email": "ada@example.ng", "emailUsable": True})
        answer = self.client.put(
            "/api/v1/me/messages/", {"phone": "+234 803 123 4567", "marketingEmails": False}, format="json"
        ).json()
        self.assertEqual((answer["phone"], answer["marketingEmails"], answer["marketingSms"]), ("08031234567", False, True))
        self.user.refresh_from_db()
        self.assertEqual(self.user.phone, "08031234567")
        self.assertFalse(self.user.marketing_emails)
        cleared = self.client.put("/api/v1/me/messages/", {"phone": ""}, format="json").json()
        self.assertEqual(cleared["phone"], "")

    def test_a_bad_number_or_switch_is_refused(self):
        self.assertEqual(self.client.put("/api/v1/me/messages/", {"phone": "12345"}, format="json").status_code, 400)
        self.assertEqual(self.client.put("/api/v1/me/messages/", {"marketingSms": "no"}, format="json").status_code, 400)

    def test_a_stand_in_email_is_not_shown_as_usable(self):
        user = User.objects.create_user("p1@phone.skulgen.invalid", "a-long-test-password-1")
        self.client.force_authenticate(user)
        answer = self.client.get("/api/v1/me/messages/").json()
        self.assertEqual((answer["email"], answer["emailUsable"]), ("", False))


class SchoolPlaceTests(APITestCase):
    def setUp(self):
        self.school, self.owner = helpers.school()
        self.organization = self.school.organization
        self.client.force_authenticate(self.owner.user)

    def url(self):
        return f"/api/v1/organizations/{self.organization.id}/schools/{self.school.id}/place/"

    def test_the_owner_sets_state_and_lga(self):
        response = self.client.put(self.url(), {"state": "kaduna", "lga": " Chikun "}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["school"]["stateLabel"], "Kaduna")
        self.assertEqual(response.json()["school"]["lga"], "Chikun")
        listed = self.client.get(f"/api/v1/organizations/{self.organization.id}/schools/").json()["schools"][0]
        self.assertEqual((listed["state"], listed["lga"]), ("kaduna", "Chikun"))

    def test_state_and_lga_are_both_needed_and_the_state_must_be_real(self):
        self.assertEqual(self.client.put(self.url(), {"state": "", "lga": "Chikun"}, format="json").status_code, 400)
        self.assertEqual(self.client.put(self.url(), {"state": "kaduna", "lga": ""}, format="json").status_code, 400)
        self.assertEqual(self.client.put(self.url(), {"state": "gotham", "lga": "x"}, format="json").status_code, 400)

    def test_a_billing_administrator_or_an_outsider_cannot(self):
        billing = User.objects.create_user("billing@example.ng", "a-long-test-password-1")
        OrganizationMembership.objects.create(
            user=billing, organization=self.organization, role=OrganizationRole.BILLING_ADMINISTRATOR
        )
        self.client.force_authenticate(billing)
        self.assertEqual(self.client.put(self.url(), {"state": "kaduna", "lga": "x"}, format="json").status_code, 403)
        _, outsider = helpers.school("Elsewhere")
        self.client.force_authenticate(outsider.user)
        self.assertEqual(self.client.put(self.url(), {"state": "kaduna", "lga": "x"}, format="json").status_code, 403)

    def test_a_new_school_can_be_created_with_its_place_and_without_it(self):
        url = f"/api/v1/organizations/{self.organization.id}/schools/"
        body = {"name": "Second Campus", "schoolType": "primary", "location": "Zaria", "state": "kaduna", "lga": "Zaria"}
        created = self.client.post(url, body, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual((created.json()["school"]["state"], created.json()["school"]["lga"]), ("kaduna", "Zaria"))
        older_app = self.client.post(url, {"name": "Third Campus", "schoolType": "primary", "location": "Zaria"}, format="json")
        self.assertEqual(older_app.status_code, 201)
        self.assertEqual(older_app.json()["school"]["state"], "")
        refused = self.client.post(url, {**body, "name": "Fourth", "state": "mordor"}, format="json")
        self.assertEqual(refused.status_code, 400)


class RegistrationPhoneTests(APITestCase):
    def setUp(self):
        # Registration is rate-limited per address; earlier tests' sign-ups must not count.
        cache.clear()

    def register(self, **extra):
        body = {
            "firstName": "Ada", "lastName": "Obi", "email": f"ada{len(extra)}@example.ng",
            "password": "a-long-test-password-1", "organizationName": "Ada Schools", **extra,
        }
        return self.client.post("/api/v1/auth/register/", body, format="json")

    def test_the_owner_may_give_a_phone_number(self):
        self.assertEqual(self.register(phone="0803 123 4567").status_code, 201)
        self.assertEqual(User.objects.get(email="ada1@example.ng").phone, "08031234567")

    def test_the_phone_is_optional_but_must_be_real_when_given(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(User.objects.get(email="ada0@example.ng").phone, "")
        self.assertEqual(self.register(phone="123").status_code, 400)
