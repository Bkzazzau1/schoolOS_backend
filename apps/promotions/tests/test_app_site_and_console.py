"""Where codes are typed and seen: the app (its rewards page and creating a school), skulgen.com's invite links, and the console."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.announcements.tests import helpers
from apps.billing.tests.base import verified_user
from apps.leads.models import Lead
from apps.organizations.models import OrganizationMembership, OrganizationRole
from apps.promotions.codes import invite_code_for, save_promo, use_code
from apps.promotions.models import PromoCode, Referral, ReferralProgram, ReferralStatus, Reward
from apps.schools.models import Role, School

User = get_user_model()
SITE = "https://skulgen.com"


def owner_of(school):
    return OrganizationMembership.objects.get(organization=school.organization, role=OrganizationRole.OWNER).user


@override_settings(MARKETING_SITE_URLS=[SITE])
class RewardsApiTests(APITestCase):
    def setUp(self):
        self.school, _ = helpers.school("Hope Academy")
        self.owner = owner_of(self.school)
        self.url = f"/api/v1/schools/{self.school.id}/rewards/"
        save_promo({"code": "LAUNCH2027", "percent_off": 100, "months": 2})

    def as_(self, user):
        self.client.force_authenticate(user)

    def test_the_owner_sees_rewards_and_the_schools_invite_code(self):
        self.as_(self.owner)
        body = self.client.get(self.url).json()
        code = invite_code_for(self.school).code
        self.assertEqual(body["rewards"], [])
        self.assertEqual(body["monthsLeft"], 0)
        invites = body["invites"]
        self.assertEqual((invites["active"], invites["code"], invites["link"]), (True, code, f"{SITE}/?ref={code}"))
        self.assertEqual((invites["referrerReward"], invites["welcomeReward"]), ("1 free month", "1 free month"))
        self.assertIn(code, invites["shareText"])
        self.assertEqual((invites["invited"], invites["invitedBy"]), ([], None))

    def test_the_owner_adds_a_code_and_a_wrong_one_is_explained(self):
        self.as_(self.owner)
        response = self.client.post(self.url, {"code": "launch 2027"}, format="json")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["message"], "Code LAUNCH2027 added. Hope Academy gets 2 free months on its SkulGen bills.")
        self.assertEqual(body["monthsLeft"], 2)
        self.assertEqual(body["rewards"][0]["from"], "Promo code LAUNCH2027")
        self.assertEqual(body["codesUsed"][0]["code"], "LAUNCH2027")
        again = self.client.post(self.url, {"code": "LAUNCH2027"}, format="json")
        self.assertEqual((again.status_code, again.json()["message"]), (400, "Hope Academy has already used LAUNCH2027."))
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)

    def test_the_inviting_school_sees_who_joined_and_the_new_school_who_invited_it(self):
        inviter, _ = helpers.school("Kings College")
        use_code(self.school, invite_code_for(inviter).code)
        self.as_(owner_of(inviter))
        invited = self.client.get(f"/api/v1/schools/{inviter.id}/rewards/").json()["invites"]["invited"]
        self.assertEqual([(i["school"], i["status"]) for i in invited], [("Hope Academy", ReferralStatus.WAITING)])
        self.as_(self.owner)
        body = self.client.get(self.url).json()
        self.assertEqual(body["invites"]["invitedBy"], "Kings College")
        self.assertEqual(body["rewards"][0]["from"], "Welcome reward: invited by Kings College")

    def test_only_the_people_who_pay_for_the_school_may_see_or_add(self):
        billing = verified_user("billing@example.ng")
        OrganizationMembership.objects.create(user=billing, organization=self.school.organization, role=OrganizationRole.BILLING_ADMINISTRATOR)
        self.as_(billing)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        for user in (helpers.member(self.school, Role.TEACHER).user, owner_of(helpers.school("Elsewhere")[0])):
            self.as_(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.post(self.url, {"code": "LAUNCH2027"}, format="json").status_code, 403)
        self.assertFalse(Reward.objects.exists())


class CreateSchoolWithACodeTests(APITestCase):
    def setUp(self):
        self.school, _ = helpers.school("Hope Academy")
        self.owner = owner_of(self.school)
        self.client.force_authenticate(self.owner)
        self.url = f"/api/v1/organizations/{self.school.organization_id}/schools/"
        save_promo({"code": "LAUNCH2027", "percent_off": 100, "months": 2})

    def create(self, **extra):
        return self.client.post(self.url, {"name": "Hope Annex", "schoolType": "primary", "location": "Zaria", **extra}, format="json")

    def test_a_promo_code_typed_while_creating_the_school_gives_it_the_reward(self):
        response = self.create(code="launch2027")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["codeMessage"], "Code LAUNCH2027 added. Hope Annex gets 2 free months on its SkulGen bills.")
        annex = School.objects.get(name="Hope Annex")
        self.assertEqual(Reward.objects.get().school, annex)

    def test_a_code_that_cannot_be_used_stops_the_school_being_created(self):
        response = self.create(code="NOSUCH99")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["message"], "There is no code NOSUCH99. Check it and try again.")
        self.assertFalse(School.objects.filter(name="Hope Annex").exists())
        own_invite = invite_code_for(self.school).code
        response = self.create(code=own_invite)
        self.assertEqual(response.status_code, 400)
        self.assertIn("your own SkulGen account", response.json()["message"])
        self.assertFalse(School.objects.filter(name="Hope Annex").exists())

    def test_no_code_is_fine_and_older_apps_send_none(self):
        response = self.create()
        self.assertEqual((response.status_code, response.json()["codeMessage"]), (201, ""))


@override_settings(MARKETING_SITE_URLS=[SITE], DEMO_REQUESTS_PER_HOUR=8)
class InviteLinkTests(TestCase):
    """skulgen.com/?ref=CODE puts the code in the demo form; when that person starts a school, it joins with the invite."""

    def setUp(self):
        cache.clear()
        self.inviter, _ = helpers.school("Kings College")
        self.code = invite_code_for(self.inviter).code

    def request_demo(self, ref):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                "/demo-request/", {"school_name": "Hope Academy", "phone": "08031234567", "email": "hope@example.ng", "ref": ref}
            )

    def test_the_invite_follows_the_lead_into_the_new_school(self):
        self.assertEqual(self.request_demo(self.code.lower()).status_code, 303)
        lead = Lead.objects.get()
        self.assertEqual(lead.referral_code, self.code)
        self.assertTrue(lead.activities.filter(text__contains="Kings College's invite code").exists())
        with self.captureOnCommitCallbacks(execute=True):
            school, _ = helpers.school("Hope Academy", owner_email="hope@example.ng")
        referral = Referral.objects.get(referred=school)
        self.assertEqual((referral.referrer, referral.how), (self.inviter, "website"))
        self.assertTrue(Reward.objects.filter(school=school, source="welcome").exists())
        self.assertTrue(lead.activities.filter(text__contains="joined with Kings College's invite").exists())

    def test_a_made_up_code_is_dropped(self):
        self.request_demo("NOTREAL1")
        self.assertEqual(Lead.objects.get().referral_code, "")

    def test_a_school_that_cannot_use_the_invite_is_created_anyway_and_the_lead_says_why(self):
        self.request_demo(self.code)
        ReferralProgram.objects.update_or_create(pk=1, defaults={"is_active": False})
        with self.captureOnCommitCallbacks(execute=True):
            school, _ = helpers.school("Hope Academy", owner_email="hope@example.ng")
        self.assertFalse(Referral.objects.filter(referred=school).exists())
        self.assertTrue(Lead.objects.get().activities.filter(text__contains="could not join with the invite").exists())


class ConsoleTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", "a-long-test-password-1", is_staff=True)
        self.client.force_login(self.ops)
        self.school, _ = helpers.school("Hope Academy")

    def test_staff_make_switch_off_and_see_a_promo_code(self):
        response = self.client.post(reverse("console:promo_new"), {"code": "kano-meeting", "percent_off": "100", "months": "2", "note": "Kano proprietors"})
        promo = PromoCode.objects.get()
        self.assertRedirects(response, reverse("console:promo_detail", args=[promo.id]))
        self.assertEqual((promo.code, promo.created_by), ("KANOMEETING", self.ops))
        use_code(self.school, "KANOMEETING")
        page = self.client.get(reverse("console:promo_detail", args=[promo.id]))
        self.assertContains(page, "Hope Academy")
        self.assertContains(page, "2 free months")
        self.assertContains(self.client.get(reverse("console:promo_codes")), "KANOMEETING")
        self.client.post(reverse("console:promo_detail", args=[promo.id]), {"action": "switch_off"})
        promo.refresh_from_db()
        self.assertFalse(promo.is_active)
        bad = self.client.post(reverse("console:promo_new"), {"code": "X", "percent_off": "100", "months": "1"})
        self.assertContains(bad, "4 to 20 capital letters")
        edit = self.client.get(reverse("console:promo_edit", args=[promo.id]))
        self.assertContains(edit, "its letters stay as they are")

    def test_staff_set_invite_rewards_and_cancel_an_invite(self):
        inviter, _ = helpers.school("Kings College")
        use_code(self.school, invite_code_for(inviter).code)
        page = self.client.get(reverse("console:referrals"))
        self.assertContains(page, "Kings College")
        self.assertContains(page, "Waiting for first payment")
        self.client.post(
            reverse("console:referrals"),
            {"action": "program", "is_active": "on", "referrer_percent_off": "100", "referrer_months": "2", "welcome_percent_off": "50", "welcome_months": "3"},
        )
        program = ReferralProgram.current()
        self.assertEqual((program.referrer_months, program.welcome_percent_off, program.welcome_months, program.updated_by), (2, 50, 3, self.ops))
        referral = Referral.objects.get()
        self.client.post(reverse("console:referrals"), {"action": "cancel", "referral_id": str(referral.id), "reason": "Same proprietor"})
        referral.refresh_from_db()
        self.assertEqual((referral.status, referral.cancelled_reason), (ReferralStatus.CANCELLED, "Same proprietor"))

    def test_staff_give_and_cancel_a_schools_reward_on_its_page(self):
        url = reverse("console:school_detail", args=[self.school.id])
        self.assertContains(self.client.get(url), invite_code_for(self.school).code)
        self.client.post(url, {"action": "give_reward", "percent_off": "100", "months": "2", "note": "Sorry for the outage"})
        reward = Reward.objects.get(school=self.school)
        self.assertEqual((reward.source, reward.note, reward.granted_by), ("granted", "Sorry for the outage", self.ops))
        self.assertContains(self.client.get(url), "From SkulGen: Sorry for the outage")
        self.client.post(url, {"action": "cancel_reward", "reward_id": str(reward.id), "reason": "Wrong school"})
        reward.refresh_from_db()
        self.assertEqual(reward.status, "cancelled")
        refused = self.client.post(url, {"action": "give_reward", "percent_off": "100", "months": "1", "note": ""}, follow=True)
        self.assertContains(refused, "Say why SkulGen is giving this reward.")

    def test_the_pages_are_for_skulgen_staff_only(self):
        self.client.force_login(User.objects.create_user("owner@school.ng", "a-long-test-password-1"))
        for name in ("promo_codes", "promo_new", "referrals"):
            self.assertEqual(self.client.get(reverse(f"console:{name}")).status_code, 302)
