"""Promo codes and invite codes: making them, the rules for using them, and the inviting school's reward on the first real payment."""

from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.announcements.tests import helpers
from apps.billing import payments
from apps.billing.models import BillingInvoiceLine, PaymentAttempt, PaymentAttemptStatus
from apps.billing.services import capture_usage_snapshot, issue_latest_usage_invoice
from apps.billing.tests.base import BillingTestCase
from apps.organizations.models import OrganizationMembership, OrganizationRole
from apps.organizations.services import provision_school
from apps.promotions.codes import invite_code_for, normalize, save_promo, use_code
from apps.promotions.models import PromoCode, Referral, ReferralProgram, ReferralStatus, Reward, RewardSource
from apps.promotions.referrals import cancel_referral, save_program, share_text
from apps.promotions.rewards import RewardProblem
from apps.schools.models import School, SchoolType


def promo(**fields) -> PromoCode:
    data = {"code": "LAUNCH2027", "percent_off": 100, "months": 2}
    data.update(fields)
    return save_promo(data)


class PromoCodeTests(TestCase):
    def setUp(self):
        self.school, self.owner = helpers.school("Bright Future Academy")

    def test_a_code_is_stored_in_capitals_and_typed_any_way(self):
        code = promo(code="launch-2027")
        self.assertEqual(code.code, "LAUNCH2027")
        self.assertEqual(normalize(" launch 2027 "), "LAUNCH2027")
        result = use_code(self.school, "Launch-2027", actor=self.owner.user)
        self.assertEqual(result["kind"], "promo")
        self.assertEqual(result["message"], "Code LAUNCH2027 added. Bright Future Academy gets 2 free months on its SkulGen bills.")
        reward = Reward.objects.get(school=self.school)
        self.assertEqual((reward.percent_off, reward.months, reward.months_left, reward.source), (100, 2, 2, RewardSource.PROMO))
        self.assertEqual(code.redemptions.get().redeemed_by, self.owner.user)

    def test_making_a_code_checks_what_it_says(self):
        for fields, message in (
            ({"code": "AB"}, "4 to 20"),
            ({"code": "NO/SLASH"}, "4 to 20"),
            ({"percent_off": 0}, "1% to 100%"),
            ({"months": 30}, "from 1 to 24"),
            ({"max_uses": 0}, "At least one school"),
            ({"starts_on": timezone.localdate(), "ends_on": timezone.localdate() - timedelta(days=1)}, "cannot be before"),
        ):
            with self.subTest(fields=fields), self.assertRaisesMessage(RewardProblem, message):
                promo(**fields)
        promo()
        with self.assertRaisesMessage(RewardProblem, "already in use"):
            promo(months=1)
        with self.assertRaisesMessage(RewardProblem, "already in use"):
            promo(code=invite_code_for(self.school).code)

    def test_a_used_codes_letters_cannot_change_but_its_reward_can_for_later_schools(self):
        code = promo()
        use_code(self.school, "LAUNCH2027")
        with self.assertRaisesMessage(RewardProblem, "cannot change"):
            save_promo({"code": "OTHER2027", "percent_off": 100, "months": 2}, promo=code)
        save_promo({"code": "LAUNCH2027", "percent_off": 50, "months": 3}, promo=code)
        later, _ = helpers.school("Later Academy")
        use_code(later, "LAUNCH2027")
        self.assertEqual([(r.percent_off, r.months) for r in Reward.objects.order_by("created_at")], [(100, 2), (50, 3)])

    def test_when_a_code_cannot_be_used_the_school_is_told_why(self):
        today = timezone.localdate()
        promo(code="ONCEONLY")
        use_code(self.school, "ONCEONLY")
        cases = (
            ("ONCEONLY", {}, "has already used ONCEONLY"),
            ("NOSUCH99", {}, "There is no code NOSUCH99"),
            ("x", {}, "Check the code"),
        )
        for code, _, message in cases:
            with self.subTest(code=code), self.assertRaisesMessage(RewardProblem, message):
                use_code(self.school, code)
        PromoCode.objects.create(code="SWITCHED", percent_off=100, months=1, is_active=False)
        PromoCode.objects.create(code="LATER2027", percent_off=100, months=1, starts_on=today + timedelta(days=3))
        PromoCode.objects.create(code="OVER2026", percent_off=100, months=1, ends_on=today - timedelta(days=1))
        full = PromoCode.objects.create(code="FIRSTONE", percent_off=100, months=1, max_uses=1)
        use_code(helpers.school("First Academy")[0], full.code)
        for code, message in (("SWITCHED", "switched off"), ("LATER2027", "starts on"), ("OVER2026", "ended on"), ("FIRSTONE", "as many schools")):
            with self.subTest(code=code), self.assertRaisesMessage(RewardProblem, message):
                use_code(self.school, code)
        self.assertEqual(Reward.objects.filter(school=self.school).count(), 1)


class NewSchoolsOnlyTests(BillingTestCase):
    def test_a_new_schools_only_code_is_refused_once_the_school_has_had_a_bill(self):
        PromoCode.objects.create(code="NEWONLY1", percent_off=100, months=1, new_schools_only=True)
        never_billed, _ = helpers.school("Never Billed Academy")
        self.set_plan(automatic=False)
        capture_usage_snapshot(self.organization, billable_student_count=20, source="manual_test")
        issue_latest_usage_invoice(self.organization)
        self.assertTrue(BillingInvoiceLine.objects.filter(school=self.school).exists())
        with self.assertRaisesMessage(RewardProblem, "not had a SkulGen bill yet"):
            use_code(self.school, "NEWONLY1")
        use_code(never_billed, "NEWONLY1")


@override_settings(MARKETING_SITE_URLS=["https://skulgen.com"])
class InviteTests(TestCase):
    def setUp(self):
        self.inviter, self.inviter_owner = helpers.school("Kings College", owner_email="kings@example.ng")
        self.newcomer, self.newcomer_owner = helpers.school("Hope Academy", owner_email="hope@example.ng")
        self.code = invite_code_for(self.inviter).code

    def join(self, school=None, code=None, actor=None):
        with self.captureOnCommitCallbacks(execute=True):
            return use_code(school or self.newcomer, code or self.code, actor=actor or self.newcomer_owner.user)

    def test_every_school_has_one_invite_code_made_from_its_name(self):
        self.assertRegex(self.code, r"^KINGS\d{4}$")
        self.assertEqual(invite_code_for(self.inviter).code, self.code)
        self.assertRegex(invite_code_for(helpers.school("The St. Mary's School")[0]).code, r"^MARYS\d{4}$")
        self.assertIn(f"https://skulgen.com/?ref={self.code}", share_text(self.code, ReferralProgram.current()))

    def test_joining_with_an_invite_gives_the_welcome_reward_and_tells_the_inviter(self):
        result = self.join()
        self.assertEqual(result["kind"], "invite")
        self.assertEqual(
            result["message"],
            "Invite from Kings College added. Hope Academy gets 1 free month on its SkulGen bills, and Kings College gets 1 free month "
            "when Hope Academy pays its first SkulGen bill.",
        )
        referral = Referral.objects.get()
        self.assertEqual((referral.referrer, referral.referred, referral.status, referral.how), (self.inviter, self.newcomer, ReferralStatus.WAITING, "app"))
        welcome = Reward.objects.get(school=self.newcomer)
        self.assertEqual((welcome.source, welcome.months), (RewardSource.WELCOME, 1))
        self.assertFalse(Reward.objects.filter(school=self.inviter).exists())  # not until the first payment
        self.assertEqual([m.to for m in mail.outbox], [["kings@example.ng"]])
        self.assertEqual(mail.outbox[0].subject, "Hope Academy joined SkulGen with your invite")

    def test_an_invite_cannot_be_used_where_it_would_not_be_a_new_customer(self):
        same_account = provision_school(
            actor=self.inviter_owner.user, organization_id=self.inviter.organization_id, name="Kings Annex", school_type=SchoolType.PRIMARY, location="Zaria"
        )[0]
        runs_inviter = helpers.school("Side School")[0]
        side_owner = OrganizationMembership.objects.get(organization=runs_inviter.organization).user
        OrganizationMembership.objects.create(user=side_owner, organization=self.inviter.organization, role=OrganizationRole.ADMINISTRATOR)
        old = helpers.school("Old Academy")[0]
        School.objects.filter(id=old.id).update(created_at=timezone.now() - timedelta(days=31))
        old.refresh_from_db()
        for school, actor, message in (
            (self.inviter, self.inviter_owner.user, "this school's own invite code"),
            (same_account, self.inviter_owner.user, "your own SkulGen account"),
            (runs_inviter, side_owner, "your own SkulGen account"),
            (old, None, "first 30 days"),
        ):
            with self.subTest(school=school.name), self.assertRaisesMessage(RewardProblem, message):
                use_code(school, self.code, actor=actor)
        self.join()
        with self.assertRaisesMessage(RewardProblem, "already joined with an invite code"):
            use_code(self.newcomer, invite_code_for(helpers.school("Another")[0]).code)

    def test_invites_switched_off_or_from_a_closed_school_are_refused(self):
        save_program({"is_active": False, "referrer_percent_off": 100, "referrer_months": 1, "welcome_months": 1, "welcome_percent_off": 100})
        with self.assertRaisesMessage(RewardProblem, "switched off"):
            use_code(self.newcomer, self.code)
        save_program({"is_active": True, "referrer_percent_off": 100, "referrer_months": 1, "welcome_months": 1, "welcome_percent_off": 100})
        School.objects.filter(id=self.inviter.id).update(is_active=False)
        with self.assertRaisesMessage(RewardProblem, "no longer on SkulGen"):
            use_code(self.newcomer, self.code)

    def test_with_no_welcome_reward_only_the_inviter_is_promised_one(self):
        save_program({"is_active": True, "referrer_percent_off": 50, "referrer_months": 3, "welcome_months": "0"})
        result = self.join()
        self.assertEqual(result["message"], "Invite from Kings College added. Kings College gets 50% off for 3 months when Hope Academy pays its first SkulGen bill.")
        self.assertFalse(Reward.objects.filter(school=self.newcomer).exists())

    def test_cancelling_an_invite_cancels_what_is_left_of_the_welcome_reward(self):
        self.join()
        referral = Referral.objects.get()
        with self.assertRaisesMessage(RewardProblem, "Say why"):
            cancel_referral(referral, reason=" ")
        cancel_referral(referral, reason="Same proprietor")
        referral.refresh_from_db()
        self.assertEqual(referral.status, ReferralStatus.CANCELLED)
        self.assertEqual(Reward.objects.get(school=self.newcomer).status, "cancelled")
        with self.assertRaisesMessage(RewardProblem, "still waiting"):
            cancel_referral(referral, reason="Again")


class FirstPaymentTests(BillingTestCase):
    """The invited school is BillingTestCase's own BrightGate Academy; it pays a real bill through settle_payment_attempt."""

    def setUp(self):
        super().setUp()
        self.inviter, _ = helpers.school("Kings College", owner_email="kings@example.ng")
        with self.captureOnCommitCallbacks(execute=True):
            use_code(self.school, invite_code_for(self.inviter).code, actor=self.owner)
        mail.outbox.clear()
        self.set_plan(automatic=False)
        capture_usage_snapshot(self.organization, billable_student_count=20, source="manual_test")
        self.invoice = issue_latest_usage_invoice(self.organization)

    def pay(self, invoice, reference):
        attempt = PaymentAttempt.objects.create(
            invoice=invoice, provider="paystack", reference=reference, amount_minor=invoice.amount_due_minor,
            currency=invoice.currency, status=PaymentAttemptStatus.PENDING, initiated_by=self.owner,
        )
        with self.captureOnCommitCallbacks(execute=True):
            payments.settle_payment_attempt(
                attempt.reference, provider_code="paystack", source="provider_verify",
                provider_data={"status": "success", "amount": attempt.amount_minor, "currency": attempt.currency, "id": reference},
            )

    def test_the_first_real_payment_rewards_the_inviting_school_once(self):
        self.assertGreater(self.invoice.amount_due_minor, 0)
        self.pay(self.invoice, "ref-first")
        referral = Referral.objects.get()
        self.assertEqual((referral.status, referral.rewarding_invoice), (ReferralStatus.REWARDED, self.invoice))
        earned = Reward.objects.get(school=self.inviter)
        self.assertEqual((earned.source, earned.percent_off, earned.months, earned.referral), (RewardSource.REFERRAL, 100, 1, referral))
        self.assertEqual([m.to for m in mail.outbox], [["kings@example.ng"]])
        self.assertEqual(mail.outbox[0].subject, "You earned 1 free month on SkulGen")

        capture_usage_snapshot(self.organization, billable_student_count=21, source="manual_test_2")
        self.pay(issue_latest_usage_invoice(self.organization), "ref-second")
        self.assertEqual(Reward.objects.filter(school=self.inviter).count(), 1)

    def test_a_problem_rewarding_the_inviter_never_undoes_the_payment(self):
        from unittest import mock

        with mock.patch("apps.promotions.referrals.invoice_paid", side_effect=RuntimeError("boom")), self.assertLogs("apps.billing.payments", "ERROR"):
            self.pay(self.invoice, "ref-boom")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "paid")
