"""Console Marketing > Growth: schools joining and where from, free starts turning into paying schools, schools
that stop paying, and leads - read from the records, with SkulGen's own schools left out."""

import uuid
from datetime import datetime

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.announcements.tests import helpers
from apps.billing.models import BillingInvoice, InvoiceStatus, SchoolFreeStart, UsageSnapshot
from apps.billing.services import ensure_organization_subscription
from apps.console import growth
from apps.leads.models import Lead, LeadSource, LeadStatus
from apps.promotions.models import PromoCode, PromoRedemption, Referral, Reward, RewardSource
from apps.schools.management.commands import seed_play_review, seed_test_school
from apps.schools.models import School

User = get_user_model()
PASSWORD = "a-long-test-password-1"


def at(year, month, day, hour=12):
    return timezone.make_aware(datetime(year, month, day, hour))


NOW = at(2026, 12, 15)


class GrowthAccessTests(TestCase):
    def test_only_skulgen_staff_see_growth_and_it_sits_with_marketing(self):
        self.client.force_login(User.objects.create_user("owner@school.ng", PASSWORD))
        response = self.client.get(reverse("console:growth"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True))
        response = self.client.get(reverse("console:growth"))
        self.assertContains(response, "<h1>Growth</h1>", html=True)
        self.assertContains(response, 'href="/console/marketing/growth/"')
        self.assertContains(self.client.get(reverse("console:growth") + "?months=nonsense"), "Last 12 months")

    def test_the_own_schools_are_the_ones_the_seed_commands_make(self):
        self.assertIn((seed_play_review.SCHOOL_NAME, seed_play_review.ORGANIZATION_NAME), growth.OWN_SCHOOLS)
        made = seed_test_school.Command
        self.assertIn((made.SCHOOL_NAME, made.ORGANIZATION_NAME), growth.OWN_SCHOOLS)


class GrowthReportTests(TestCase):
    def setUp(self):
        self.invited = self.school("Invited Academy", joined=at(2026, 10, 3), free_until=at(2026, 11, 2))
        self.from_website = self.school("Website Academy", joined=at(2026, 10, 20), free_until=at(2026, 11, 19))
        self.with_promo = self.school("Promo Academy", joined=at(2026, 12, 5), free_until=at(2027, 1, 4))
        self.on_their_own = self.school("Own Way Academy", joined=at(2026, 11, 1), free_until=at(2026, 12, 1))
        self.rewarded = self.school("Reward Academy", joined=at(2026, 11, 8), free_until=at(2026, 12, 8))
        self.closed = self.school("Closed Academy", joined=at(2026, 9, 9))
        School.objects.filter(id=self.closed.id).update(closed_at=at(2026, 12, 2))
        # SkulGen's own school: whatever it does, it is never counted.
        self.review = self.school(growth.OWN_SCHOOLS[0][0], joined=at(2026, 12, 1), organization=growth.OWN_SCHOOLS[0][1])
        self.invoice(self.review, paid_at=at(2026, 12, 2), amount=4_000_000, start=at(2026, 12, 2), end=at(2027, 3, 2))

        Referral.objects.create(referrer=self.closed, referred=self.invited, code="CLOSED1")
        Lead.objects.create(
            school_name="Website Academy", source=LeadSource.WEBSITE, status=LeadStatus.SIGNED_UP,
            school=self.from_website, signed_up_at=at(2026, 10, 20),
        )
        Lead.objects.filter(school=self.from_website).update(created_at=at(2026, 10, 12))
        Lead.objects.create(school_name="Lost School", source=LeadSource.UNION, status=LeadStatus.LOST, lost_reason="Too dear")
        Lead.objects.filter(school_name="Lost School").update(created_at=at(2026, 12, 3))
        Lead.objects.create(school_name="Maybe School", source=LeadSource.MANUAL)
        Lead.objects.filter(school_name="Maybe School").update(created_at=at(2026, 11, 14))
        promo = PromoCode.objects.create(code="TERM1", percent_off=50, months=1)
        reward = Reward.objects.create(school=self.with_promo, percent_off=50, months=1, months_left=1, source=RewardSource.PROMO, promo_code=promo)
        PromoRedemption.objects.create(promo_code=promo, school=self.with_promo, reward=reward)

        # Paid in November for a term that runs past today: a paying school.
        self.invoice(self.invited, paid_at=at(2026, 11, 10), amount=4_000_000, start=at(2026, 11, 10), end=at(2027, 2, 10))
        # Paid in November for a month that ended on 6 December, and not renewed: stopped paying in December.
        self.invoice(self.from_website, paid_at=at(2026, 11, 6), amount=2_000_000, start=at(2026, 11, 6), end=at(2026, 12, 6))
        # A bill covered entirely by a free month: paid time, but no money - not a first payment, not paying.
        self.invoice(self.rewarded, paid_at=at(2026, 12, 8), amount=0, start=at(2026, 12, 8), end=at(2027, 1, 8))
        # An open bill is never paid time.
        self.invoice(self.on_their_own, paid_at=None, amount=0, start=at(2026, 12, 1), end=at(2027, 3, 1), status=InvoiceStatus.OPEN)

        self.report = growth.growth_report(months=6, now=NOW)
        self.month = {row["month"].month: row for row in self.report["rows"]}

    def school(self, name, *, joined, free_until=None, organization=None):
        created, _ = helpers.school(name)
        if organization:
            created.organization.name = organization
            created.organization.save(update_fields=["name"])
        School.objects.filter(id=created.id).update(created_at=joined)
        if free_until:
            SchoolFreeStart.objects.create(school=created, ends_at=free_until)
        return School.objects.get(id=created.id)

    def invoice(self, school, *, paid_at, amount, start, end, status=InvoiceStatus.PAID):
        with transaction.atomic():
            subscription = ensure_organization_subscription(school.organization)
        snapshot = UsageSnapshot.objects.create(
            organization=school.organization, subscription=subscription, period_start=start, period_end=end,
            active_school_count=1, billable_student_count=50, source="test",
        )
        return BillingInvoice.objects.create(
            organization=school.organization, subscription=subscription, school=school, usage_snapshot=snapshot,
            number=f"TEST-{uuid.uuid4().hex[:10]}", currency="NGN", amount_due_minor=amount, amount_paid_minor=amount,
            status=status, period_start=start, period_end=end, paid_at=paid_at,
        )

    def test_six_calendar_months_ending_with_this_one(self):
        self.assertEqual([row["month"].month for row in self.report["rows"]], [7, 8, 9, 10, 11, 12])
        self.assertTrue(self.month[12]["current"])
        self.assertFalse(self.month[11]["current"])

    def test_schools_joining_each_month_without_skulgens_own(self):
        self.assertEqual([self.month[m]["joined"] for m in (9, 10, 11, 12)], [1, 2, 2, 1])
        self.assertEqual(self.report["totals"]["joined"], 6)
        self.assertEqual(self.report["own_schools_left_out"], 1)
        self.assertEqual(self.month[10]["height_pct"], 100)
        self.assertEqual(self.month[12]["height_pct"], 50)

    def test_free_starts_first_payments_and_paying_schools(self):
        self.assertEqual(self.month[11]["free_starts_ended"], 2)  # invited (2 Nov), website (19 Nov)
        self.assertEqual(self.month[12]["free_starts_ended"], 2)  # own way (1 Dec), rewarded (8 Dec); promo ends in January
        self.assertEqual(self.month[11]["first_payments"], 2)
        self.assertEqual(self.month[12]["first_payments"], 0)  # the free-month bill and the review school do not count
        self.assertEqual(self.month[10]["paying_at_end"], 0)
        self.assertEqual(self.month[11]["paying_at_end"], 2)
        self.assertEqual(self.month[12]["paying_at_end"], 1)  # so far: the website school's month ran out on 6 December
        totals = self.report["totals"]
        self.assertEqual(totals["paying_now"], 1)
        self.assertEqual(totals["first_payments"], 2)
        self.assertEqual((totals["converted"], totals["free_starts_ended"], totals["conversion_rate"]), (2, 4, 50))
        self.assertEqual(totals["in_free_start"], 1)

    def test_stopping_and_closing(self):
        self.assertEqual(self.month[12]["stopped"], 1)
        self.assertEqual(self.month[12]["stopped_rate"], 50)  # 1 of the 2 paying when December began
        self.assertEqual(self.month[11]["stopped"], 0)
        self.assertEqual(self.report["totals"]["stopped"], 1)
        self.assertEqual(self.month[12]["closed"], 1)

    def test_where_schools_came_from_and_how_many_paid(self):
        by_source = {row["key"]: row for row in self.report["by_source"]}
        self.assertEqual(by_source["invite"]["joined"], 1)
        self.assertEqual((by_source["invite"]["paid"], by_source["invite"]["rate"]), (1, 100))
        self.assertEqual((by_source["website"]["joined"], by_source["website"]["paid"]), (1, 1))
        self.assertEqual((by_source["promo"]["joined"], by_source["promo"]["still_free"], by_source["promo"]["rate"]), (1, 1, None))
        # Own way, rewarded and closed came on their own; none paid real money.
        self.assertEqual((by_source["own"]["joined"], by_source["own"]["paid"], by_source["own"]["rate"]), (3, 0, 0))
        self.assertEqual(sum(row["joined"] for row in self.report["by_source"]), self.report["totals"]["joined"])

    def test_leads_by_source(self):
        self.assertEqual(self.month[10]["new_leads"], 1)
        self.assertEqual(self.month[10]["leads_signed_up"], 1)
        self.assertEqual(self.month[11]["new_leads"], 1)
        self.assertEqual(self.month[12]["new_leads"], 1)
        leads = {row["label"]: row for row in self.report["leads"]}
        self.assertEqual((leads["Website demo request"]["new"], leads["Website demo request"]["signed_up"], leads["Website demo request"]["rate"]), (1, 1, 100))
        self.assertEqual((leads["Union register"]["lost"], leads["Union register"]["rate"]), (1, 0))
        self.assertEqual(leads["Added by SkulGen"]["open"], 1)

    def test_the_page_shows_the_figures(self):
        self.client.force_login(User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True))
        response = self.client.get(reverse("console:growth"), {"months": 24})
        self.assertContains(response, "Last 24 months")
        self.assertContains(response, "Invited by a school")
        self.assertContains(response, "Free start to paid")
        self.assertNotContains(response, "Play Review Academy")
        self.assertContains(response, "own schools (the Google Play review school and the SkulGen Test School) are always left out")
