"""Rewards on real SkulGen bills: free months and discounts come off term bills month by month, by the automatic cycle and by the
console's manual invoice alike, and are never spent twice."""

from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.academics.models import AcademicSession, AcademicTerm
from apps.billing.cycle import publish_school_billing_meter, run_subscription_cycle
from apps.billing.models import BillingInterval, BillingInvoice, InvoiceStatus
from apps.billing.services import capture_usage_snapshot, issue_latest_usage_invoice
from apps.billing.tests.base import BillingTestCase
from apps.promotions.models import RewardSource, RewardUse
from apps.promotions.rewards import RewardProblem, cancel, describe, give, months_in

TERM_FEE = 4_000_000  # the 1-100 students bracket the migrations seed


def make_term(school, *, starts_on, ends_on, code="t1"):
    session = AcademicSession.objects.create(
        school=school, code=f"session-{code}", name=f"Session {code}", starts_on=starts_on, ends_on=ends_on + timedelta(days=200)
    )
    return AcademicTerm.objects.create(session=session, code=code, name=f"Term {code}", sequence=1, starts_on=starts_on, ends_on=ends_on)


def census(school, count, *, key):
    return publish_school_billing_meter(
        school=school, billable_student_count=count, source="canonical_student_roster", source_version=f"test:{key}", measured_at=timezone.now()
    )


class WordsTests(BillingTestCase):
    def test_rewards_are_described_in_plain_words(self):
        self.assertEqual(describe(100, 1), "1 free month")
        self.assertEqual(describe(100, 3), "3 free months")
        self.assertEqual(describe(20, 1), "20% off for 1 month")
        self.assertEqual(describe(25, 6), "25% off for 6 months")

    def test_a_bill_is_measured_in_whole_months(self):
        start = timezone.make_aware(datetime(2027, 1, 6))
        self.assertEqual(months_in(start, start + timedelta(days=91)), 3)  # a 13-week term
        self.assertEqual(months_in(start, start + timedelta(days=10)), 1)  # never less than one
        self.assertEqual(months_in(start, start + timedelta(days=365)), 12)
        self.assertIsNone(months_in(None, start))

    def test_a_reward_must_be_sensible(self):
        for percent, months in ((0, 1), (101, 1), (50, 0), (50, 25), ("x", 1)):
            with self.assertRaises(RewardProblem):
                give(self.school, percent_off=percent, months=months, source=RewardSource.PROMO)
        with self.assertRaisesMessage(RewardProblem, "Say why"):
            give(self.school, percent_off=100, months=1, source=RewardSource.GRANTED)


class TermBillTests(BillingTestCase):
    """A 91-day term is 3 months; the school has 20 students, so its term costs ₦40,000."""

    def setUp(self):
        super().setUp()
        self.set_plan(interval=BillingInterval.TERM)
        today = timezone.localdate()
        self.term = make_term(self.school, starts_on=today - timedelta(days=10), ends_on=today + timedelta(days=80))
        census(self.school, 20, key="term-1")

    def bill(self):
        run_subscription_cycle(self.subscription.id)
        return BillingInvoice.objects.get(school=self.school, academic_term=self.term)

    def test_one_free_month_takes_a_third_off_a_three_month_term(self):
        reward = give(self.school, percent_off=100, months=1, source=RewardSource.PROMO)
        invoice = self.bill()
        self.assertEqual(invoice.amount_due_minor, TERM_FEE - TERM_FEE // 3)
        line = invoice.lines.get()
        self.assertEqual((line.gross_fee_minor, line.discount_minor), (TERM_FEE, TERM_FEE // 3))
        reward.refresh_from_db()
        self.assertEqual(reward.months_left, 0)
        use = RewardUse.objects.get(reward=reward)
        self.assertEqual((use.invoice, use.months, use.amount_minor), (invoice, 1, TERM_FEE // 3))
        self.assertEqual(invoice.metadata["rewards"], [{"rewardId": str(reward.id), "label": "1 free month", "months": 1, "amountMinor": TERM_FEE // 3}])

    def test_free_months_covering_the_whole_term_make_a_paid_zero_bill(self):
        give(self.school, percent_off=100, months=3, source=RewardSource.GRANTED, note="Launch partner")
        invoice = self.bill()
        self.assertEqual((invoice.amount_due_minor, invoice.status), (0, InvoiceStatus.PAID))

    def test_months_beyond_the_term_wait_for_the_next_bill(self):
        reward = give(self.school, percent_off=100, months=5, source=RewardSource.PROMO)
        self.assertEqual(self.bill().amount_due_minor, 0)
        reward.refresh_from_db()
        self.assertEqual(reward.months_left, 2)

    def test_each_month_takes_one_reward_most_generous_first(self):
        discount = give(self.school, percent_off=20, months=3, source=RewardSource.PROMO)
        free = give(self.school, percent_off=100, months=1, source=RewardSource.WELCOME)
        invoice = self.bill()
        # Month 1 free, months 2 and 3 at 20% off: (100 + 20 + 20) / 300 of the term.
        self.assertEqual(invoice.amount_due_minor, TERM_FEE - TERM_FEE * 140 // 300)
        free.refresh_from_db()
        discount.refresh_from_db()
        self.assertEqual((free.months_left, discount.months_left), (0, 1))
        self.assertEqual(sum(RewardUse.objects.filter(invoice=invoice).values_list("amount_minor", flat=True)), TERM_FEE * 140 // 300)

    def test_a_cancelled_reward_is_not_used_and_a_bill_is_never_made_twice(self):
        reward = give(self.school, percent_off=100, months=2, source=RewardSource.PROMO)
        cancel(reward, reason="Given by mistake")
        self.assertEqual(self.bill().amount_due_minor, TERM_FEE)
        self.assertEqual(self.bill().amount_due_minor, TERM_FEE)  # the cycle again: same bill, nothing spent
        self.assertFalse(RewardUse.objects.exists())

    def test_another_schools_rewards_are_never_used(self):
        from apps.announcements.tests import helpers

        other, _ = helpers.school("Other Academy")
        give(other, percent_off=100, months=3, source=RewardSource.PROMO)
        self.assertEqual(self.bill().amount_due_minor, TERM_FEE)


class ManualBillTests(BillingTestCase):
    """The console's "issue invoice" makes bills from a usage count; before the account has a billing period they have no dates."""

    def setUp(self):
        super().setUp()
        self.set_plan(automatic=False)

    def test_an_undated_bill_is_measured_by_the_schools_current_term(self):
        today = timezone.localdate()
        make_term(self.school, starts_on=today - timedelta(days=10), ends_on=today + timedelta(days=80))
        give(self.school, percent_off=100, months=1, source=RewardSource.PROMO)
        capture_usage_snapshot(self.organization, billable_student_count=20, source="manual_test")
        invoice = issue_latest_usage_invoice(self.organization)
        self.assertIsNone(invoice.period_start)
        self.assertEqual(invoice.amount_due_minor, TERM_FEE - TERM_FEE // 3)

    def test_with_no_term_either_the_rewards_wait_for_a_bill_that_can_be_measured(self):
        reward = give(self.school, percent_off=100, months=1, source=RewardSource.PROMO)
        capture_usage_snapshot(self.organization, billable_student_count=20, source="manual_test")
        self.assertEqual(issue_latest_usage_invoice(self.organization).amount_due_minor, TERM_FEE)
        reward.refresh_from_db()
        self.assertEqual(reward.months_left, 1)

    def test_a_dated_manual_bill_uses_its_own_period(self):
        start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
        self.subscription.current_period_start, self.subscription.current_period_end = start, start + timedelta(days=30)
        self.subscription.save(update_fields=["current_period_start", "current_period_end"])
        give(self.school, percent_off=50, months=6, source=RewardSource.PROMO)
        capture_usage_snapshot(self.organization, billable_student_count=20, source="manual_test")
        self.assertEqual(issue_latest_usage_invoice(self.organization).amount_due_minor, TERM_FEE // 2)
