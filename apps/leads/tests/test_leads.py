"""Leads: the website's demo form, the pipeline, union registers, and a lead becoming a customer by signing up."""

from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.announcements.tests import helpers
from apps.leads import services
from apps.leads.models import ActivityKind, Lead, LeadSource, LeadStatus
from apps.schools.models import School
from apps.transferverify import associations
from apps.unions.models import MemberStatus, UnionMember

User = get_user_model()
PASSWORD = "a-long-test-password-1"
SITE = "https://skulgen.com"


def form(**overrides):
    data = {
        "school_name": "Bright Future Academy",
        "contact_name": "Mrs Ada Obi",
        "contact_role": "proprietor",
        "phone": "0803 123 4567",
        "email": "ada@brightfuture.ng",
        "state": "kaduna",
        "lga": "Chikun",
        "school_type": "primary",
        "size": "100_300",
        "message": "We have 250 pupils and want to stop chasing fees on paper.",
        "website": "",
    }
    data.update(overrides)
    return data


@override_settings(MARKETING_SITE_URLS=[SITE, "https://www.skulgen.com"], CONSOLE_PUBLIC_URL="https://console.skulgen.test", DEMO_REQUESTS_PER_HOUR=8)
class DemoFormTests(TestCase):
    url = "/demo-request/"

    def setUp(self):
        cache.clear()
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        User.objects.create_user("sales@skulgen.com", PASSWORD, is_staff=True, first_name="Musa")
        User.objects.create_user("gone@skulgen.com", PASSWORD, is_staff=True, is_active=False)
        User.objects.create_user("owner@school.ng", PASSWORD)  # not SkulGen staff

    def post(self, data, **extra):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, data, **extra)

    def test_a_request_becomes_a_lead_the_team_hears_and_the_school_is_thanked(self):
        response = self.post(form())
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.url, f"{SITE}/thanks/")
        lead = Lead.objects.get()
        self.assertEqual((lead.source, lead.status), (LeadSource.WEBSITE, LeadStatus.NEW))
        self.assertEqual(lead.phone_normalized, "08031234567")
        self.assertEqual((lead.state, lead.lga, lead.school_type, lead.size), ("kaduna", "Chikun", "primary", "100_300"))
        self.assertEqual(lead.activities.get().text, "Asked for a demo on the website.")
        self.assertIsNotNone(lead.last_activity_at)

        team, thanks = mail.outbox
        self.assertEqual(sorted(team.to), ["ops@skulgen.com", "sales@skulgen.com"])  # active staff only
        self.assertEqual(team.subject, "New demo request: Bright Future Academy")
        self.assertIn("0803 123 4567", team.body)
        self.assertIn("Chikun, Kaduna", team.body)
        self.assertIn("stop chasing fees on paper", team.body)
        self.assertIn(f"https://console.skulgen.test/console/marketing/leads/{lead.id}/", team.body)
        self.assertEqual(team.reply_to, ["ada@brightfuture.ng"])
        self.assertEqual(thanks.to, ["ada@brightfuture.ng"])

    def test_the_thank_you_never_repeats_what_was_typed(self):
        """So the form cannot be used to make SkulGen send a stranger someone else's words."""
        self.post(form(school_name="Visit cheap-loans.example now", message="Click http://bad.example", contact_name="Spammer"))
        thanks = mail.outbox[-1]
        for typed in ("cheap-loans", "bad.example", "Spammer"):
            self.assertNotIn(typed, thanks.body)
            self.assertNotIn(typed, thanks.subject)

    def test_no_email_given_means_no_thank_you(self):
        self.post(form(email=""))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "New demo request: Bright Future Academy")

    def test_a_robot_that_fills_the_hidden_field_is_thanked_and_ignored(self):
        response = self.post(form(website="http://spam.example"))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.url, f"{SITE}/thanks/")
        self.assertFalse(Lead.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_a_request_with_a_problem_says_what_to_fix(self):
        response = self.post(form(phone="", email=""))
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Enter a phone number or an email address", status_code=400)
        self.assertContains(response, f"{SITE}/#contact", status_code=400)
        self.assertEqual(self.post(form(school_name="")).status_code, 400)
        self.assertEqual(self.post(form(email="not-an-email")).status_code, 400)
        self.assertEqual(self.post(form(state="atlantis")).status_code, 400)
        self.assertEqual(self.post(form(phone="12")).status_code, 400)
        self.assertFalse(Lead.objects.exists())

    def test_the_website_script_gets_json_only_its_own_pages_can_read(self):
        response = self.post(form(js="1"), HTTP_ORIGIN=SITE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(response["Access-Control-Allow-Origin"], SITE)

        response = self.post(form(js="1", phone="", email="", school_name="Another School"), HTTP_ORIGIN="https://www.skulgen.com")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["ok"], False)
        self.assertIn("phone number or an email", response.json()["message"])
        self.assertEqual(response["Access-Control-Allow-Origin"], "https://www.skulgen.com")

        response = self.post(form(js="1", email="x@elsewhere.ng", phone=""), HTTP_ORIGIN="https://evil.example")
        self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_only_a_post_is_taken(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    @override_settings(DEMO_REQUESTS_PER_HOUR=2)
    def test_one_connection_cannot_flood_the_form(self):
        for n in range(2):
            self.assertEqual(self.post(form(email=f"p{n}@x.ng", phone=""), HTTP_X_REAL_IP="1.2.3.4").status_code, 303)
        response = self.post(form(email="p9@x.ng", phone=""), HTTP_X_REAL_IP="1.2.3.4")
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "try again later", status_code=429)
        self.assertEqual(Lead.objects.count(), 2)
        # Someone else is not held up.
        self.assertEqual(self.post(form(email="other@x.ng", phone=""), HTTP_X_REAL_IP="5.6.7.8").status_code, 303)

    def test_asking_again_adds_to_the_same_lead(self):
        self.post(form(email=""))
        lead = Lead.objects.get()
        services.set_status(lead, LeadStatus.CONTACTED, actor=self.ops)
        mail.outbox.clear()

        self.post(form(phone="+234 803 123 4567", email="ada@brightfuture.ng", message="Still waiting for the call!", contact_name="Someone Else"))
        lead.refresh_from_db()
        self.assertEqual(Lead.objects.count(), 1)
        self.assertEqual(lead.status, LeadStatus.CONTACTED)  # unchanged
        self.assertEqual(lead.email, "ada@brightfuture.ng")  # filled in: it was missing
        self.assertEqual(lead.contact_name, "Mrs Ada Obi")  # never overwritten
        again = lead.activities.get(text__contains="Asked for a demo again")
        self.assertEqual(again.kind, ActivityKind.SYSTEM)
        self.assertIn("Still waiting for the call!", again.text)
        self.assertEqual([m.subject for m in mail.outbox], ["Asked again for a demo: Bright Future Academy"])  # no second thank-you

    def test_a_school_we_lost_that_asks_again_is_a_new_lead(self):
        self.post(form())
        old = Lead.objects.get()
        services.set_status(old, LeadStatus.LOST, actor=self.ops, lost_reason="Too expensive")
        self.post(form())
        self.assertEqual(Lead.objects.count(), 2)
        self.assertEqual(Lead.objects.exclude(id=old.id).get().status, LeadStatus.NEW)


class PipelineTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.lead = services.create(form(), source=LeadSource.MANUAL, actor=self.ops)

    def test_a_lost_lead_must_say_why_and_closing_ends_the_follow_up(self):
        services.follow_up(self.lead, date.today() + timedelta(days=2), actor=self.ops)
        with self.assertRaisesMessage(services.LeadProblem, "Say why the lead was lost"):
            services.set_status(self.lead, LeadStatus.LOST, actor=self.ops)
        services.set_status(self.lead, LeadStatus.LOST, actor=self.ops, lost_reason="Chose another product")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.lost_reason, "Chose another product")
        self.assertIsNone(self.lead.next_follow_up)
        # Looked up by its text, not as "the newest": the follow-up note can share its timestamp.
        self.assertTrue(
            self.lead.activities.filter(text__contains="Status: New → Lost. Why: Chose another product").exists()
        )
        with self.assertRaisesMessage(services.LeadProblem, "This lead is closed"):
            services.follow_up(self.lead, date.today(), actor=self.ops)
        services.set_status(self.lead, LeadStatus.CONTACTED, actor=self.ops)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.lost_reason, "")

    def test_only_skulgen_staff_can_look_after_a_lead(self):
        outsider = User.objects.create_user("owner@school.ng", PASSWORD)
        with self.assertRaises(services.LeadProblem):
            services.assign(self.lead, outsider, actor=self.ops)
        services.assign(self.lead, self.ops, actor=self.ops)
        self.assertEqual(self.lead.owner, self.ops)
        self.assertTrue(self.lead.activities.filter(text__contains="Looked after by").exists())

    def test_notes_are_kinds_a_person_records_never_system_ones(self):
        services.note(self.lead, ActivityKind.CALL, "Spoke to the proprietor; demo on Monday.", author=self.ops)
        with self.assertRaises(services.LeadProblem):
            services.note(self.lead, ActivityKind.SYSTEM, "Pretending to be SkulGen", author=self.ops)
        with self.assertRaises(services.LeadProblem):
            services.note(self.lead, ActivityKind.CALL, "   ", author=self.ops)
        self.assertEqual(self.lead.activities.filter(kind=ActivityKind.CALL).count(), 1)


class SigningUpTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)

    def test_signing_up_with_the_leads_email_marks_it_signed_up_and_tells_whoever_looks_after_it(self):
        lead = services.create(form(email="Owner@BrightFuture.ng", phone=""), source=LeadSource.MANUAL, actor=self.ops)
        services.assign(lead, self.ops, actor=self.ops)
        services.follow_up(lead, date.today(), actor=self.ops)
        with self.captureOnCommitCallbacks(execute=True):
            school, _ = helpers.school("Bright Future Academy", owner_email="owner@brightfuture.ng")
        lead.refresh_from_db()
        self.assertEqual((lead.status, lead.school), (LeadStatus.SIGNED_UP, school))
        self.assertIsNotNone(lead.signed_up_at)
        self.assertIsNone(lead.next_follow_up)
        self.assertTrue(lead.activities.filter(text="Signed up for SkulGen and started Bright Future Academy.").exists())
        self.assertEqual([m.to for m in mail.outbox], [["ops@skulgen.com"]])
        self.assertEqual(mail.outbox[0].subject, "Signed up: Bright Future Academy")

        self.client.force_login(self.ops)
        page = self.client.get(reverse("console:lead_detail", args=[lead.id]))
        self.assertContains(page, "On SkulGen since")
        self.assertContains(page, reverse("console:school_detail", args=[school.id]))
        self.assertContains(page, "None: the lead is signed up.")

    def test_signing_up_with_the_leads_phone_counts_too_but_closed_leads_are_left_alone(self):
        open_lead = services.create(form(email="", phone="+2348039998877"), source=LeadSource.MANUAL, actor=self.ops)
        lost = services.create(form(email="", phone="08039998877", school_name="Old Lead"), source=LeadSource.MANUAL, actor=self.ops)
        services.set_status(lost, LeadStatus.LOST, actor=self.ops, lost_reason="No budget")
        with self.captureOnCommitCallbacks(execute=True):
            helpers.school("Bright Future Academy", owner_phone="08039998877")
        open_lead.refresh_from_db()
        lost.refresh_from_db()
        self.assertEqual(open_lead.status, LeadStatus.SIGNED_UP)
        self.assertEqual(lost.status, LeadStatus.LOST)
        self.assertEqual(mail.outbox, [])  # nobody was looking after it

    def test_a_problem_matching_leads_never_stops_a_school_being_created(self):
        services.create(form(email="owner@brightfuture.ng"), source=LeadSource.MANUAL, actor=self.ops)
        with mock.patch("apps.leads.matching.school_created", side_effect=RuntimeError("boom")), self.assertLogs("apps.leads.matching", "ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                school, _ = helpers.school("Bright Future Academy", owner_email="owner@brightfuture.ng")
        self.assertTrue(School.objects.filter(id=school.id).exists())


class UnionImportTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True, first_name="Ibrahim", last_name="Yahaya")
        self.state = associations.create_association(name="NAPPS Kaduna State Chapter", level="State chapter")
        self.zaria = associations.create_association(name="NAPPS Zaria Chapter")
        self.zaria.parent = self.state
        self.zaria.save(update_fields=["parent"])
        self.n = 0

    def member(self, union, **fields):
        self.n += 1
        values = {"full_name": f"Member {self.n}", "phone": f"0803000{self.n:04d}", "email": "", "school_name": f"School {self.n}", "joined_on": date.today()}
        values.update(fields)
        return UnionMember.objects.create(association=union, number=self.n, **values)

    def test_importing_needs_the_unions_agreement(self):
        self.member(self.state)
        with self.assertRaisesMessage(services.LeadProblem, "the union agreed"):
            services.import_union(self.state, include_chapters=True, consent=False, actor=self.ops)
        self.assertFalse(Lead.objects.exists())

    def test_active_members_with_a_way_to_reach_them_become_leads_once(self):
        amina = self.member(self.state, full_name="Hajiya Amina Bello", position="Treasurer")
        self.member(self.zaria, school_name="")
        self.member(self.state, status=MemberStatus.SUSPENDED)
        self.member(self.state, phone="", email="")  # no way to reach them
        customer, _ = helpers.school("Already Here Academy", owner_phone="08035551234")
        self.member(self.state, phone="0803 555 1234")  # already runs a school on SkulGen
        services.create(form(phone="08030000099", email=""), source=LeadSource.MANUAL, actor=self.ops)
        self.n = 98
        self.member(self.zaria)  # number 99: already a lead by phone

        result = services.import_union(self.state, include_chapters=True, consent=True, actor=self.ops)
        self.assertEqual((result["imported"], result["already_leads"], result["customers"], result["no_contact"]), (2, 1, 1, 1))
        lead = Lead.objects.get(union_member=amina)
        self.assertEqual((lead.source, lead.union, lead.contact_role, lead.school_name), (LeadSource.UNION, self.state, "proprietor", "School 1"))
        self.assertEqual(lead.message, "NAPPS Kaduna State Chapter member no. 1, Treasurer.")
        self.assertIn("Ibrahim Yahaya confirmed the union agreed", lead.activities.get().text)
        self.assertTrue(Lead.objects.filter(school_name="Member 2 (school not named)").exists())

        again = services.import_union(self.state, include_chapters=True, consent=True, actor=self.ops)
        self.assertEqual(again["imported"], 0)
        self.assertEqual(again["already_leads"], 3)

    def test_without_chapters_only_the_union_itself(self):
        self.member(self.state)
        self.member(self.zaria)
        self.assertEqual(services.import_union(self.state, include_chapters=False, consent=True, actor=self.ops)["imported"], 1)


class ConsoleLeadTests(TestCase):
    def setUp(self):
        self.ops = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.sales = User.objects.create_user("sales@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.ops)

    def test_only_skulgen_staff_get_in(self):
        lead = services.create(form(), source=LeadSource.MANUAL)
        self.client.force_login(User.objects.create_user("owner@school.ng", PASSWORD))
        for url in (reverse("console:leads"), reverse("console:lead_new"), reverse("console:lead_import"), reverse("console:lead_detail", args=[lead.id])):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn("/admin/login/", response.url)
        response = self.client.post(reverse("console:lead_detail", args=[lead.id]), {"action": "status", "status": "won"})
        self.assertEqual(response.status_code, 302)
        lead.refresh_from_db()
        self.assertEqual(lead.status, LeadStatus.NEW)

    def test_adding_a_lead_by_hand(self):
        response = self.client.post(reverse("console:lead_new"), {**form(), "mine": "on"})
        lead = Lead.objects.get()
        self.assertRedirects(response, reverse("console:lead_detail", args=[lead.id]))
        self.assertEqual((lead.source, lead.owner, lead.created_by), (LeadSource.MANUAL, self.ops, self.ops))
        response = self.client.post(reverse("console:lead_new"), form(phone="", email="", school_name="No Contact School"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a phone number or an email address")
        self.assertContains(response, "No Contact School")  # what was typed is kept

    def test_the_list_counts_filters_and_shows_whats_due(self):
        due = services.create(form(school_name="Due Today School"), source=LeadSource.MANUAL)
        services.follow_up(due, date.today(), actor=self.ops)
        services.assign(due, self.ops, actor=self.ops)
        later = services.create(form(school_name="Later School", email="later@x.ng", phone=""), source=LeadSource.WEBSITE)
        services.assign(later, self.sales, actor=self.ops)
        lost = services.create(form(school_name="Lost School", email="lost@x.ng", phone=""), source=LeadSource.MANUAL)
        services.set_status(lost, LeadStatus.LOST, actor=self.ops, lost_reason="No budget")

        response = self.client.get(reverse("console:leads"))
        self.assertContains(response, "Due Today School")
        self.assertContains(response, "Later School")
        self.assertNotContains(response, "Lost School")  # open ones by default
        self.assertEqual(response.context["open_count"], 2)
        self.assertEqual(response.context["due_count"], 1)
        self.assertEqual(response.context["mine_count"], 1)

        names = lambda r: [row["lead"].school_name for row in r.context["rows"]]  # noqa: E731
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"due": "1"})), ["Due Today School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"owner": "me"})), ["Due Today School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"status": "all", "source": "website"})), ["Later School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"status": "lost"})), ["Lost School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"q": "123 4567"})), ["Due Today School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"q": "later@"})), ["Later School"])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"owner": "garbage"})), [])
        self.assertEqual(names(self.client.get(reverse("console:leads"), {"owner": str(self.sales.id)})), ["Later School"])

    def test_working_a_lead_from_its_page(self):
        lead = services.create(form(), source=LeadSource.WEBSITE)
        url = reverse("console:lead_detail", args=[lead.id])
        page = self.client.get(url)
        self.assertContains(page, 'href="tel:0803 123 4567"')
        self.assertContains(page, "https://wa.me/2348031234567")
        self.assertContains(page, "mailto:ada@brightfuture.ng")

        tomorrow = date.today() + timedelta(days=1)
        self.client.post(url, {"action": "note", "kind": "call", "text": "Demo booked for Friday.", "then_follow_up": tomorrow.isoformat()})
        self.client.post(url, {"action": "status", "status": "demo"})
        self.client.post(url, {"action": "owner", "owner": str(self.sales.id)})
        lead.refresh_from_db()
        self.assertEqual((lead.status, lead.owner, lead.next_follow_up), (LeadStatus.DEMO, self.sales, tomorrow))
        self.assertTrue(lead.activities.filter(kind=ActivityKind.CALL, text="Demo booked for Friday.", author=self.ops).exists())

        response = self.client.post(url, {"action": "status", "status": "lost", "lost_reason": ""}, follow=True)
        self.assertContains(response, "Say why the lead was lost")
        lead.refresh_from_db()
        self.assertEqual(lead.status, LeadStatus.DEMO)

        outsider = User.objects.create_user("owner@school.ng", PASSWORD)
        response = self.client.post(url, {"action": "owner", "owner": str(outsider.id)}, follow=True)
        self.assertContains(response, "Choose someone from the list")

        self.client.post(url, {"action": "follow_up", "next_follow_up": ""})
        lead.refresh_from_db()
        self.assertIsNone(lead.next_follow_up)

        response = self.client.get(url)
        self.assertContains(response, "Demo booked for Friday.")
        self.assertContains(response, "Status: New → Demo booked.")

    def test_editing_a_leads_details(self):
        lead = services.create(form(), source=LeadSource.WEBSITE)
        url = reverse("console:lead_edit", args=[lead.id])
        self.assertContains(self.client.get(url), "Bright Future Academy")
        self.client.post(url, form(school_name="Bright Future Academy Kaduna", lga="Kaduna North"))
        lead.refresh_from_db()
        self.assertEqual((lead.school_name, lead.lga), ("Bright Future Academy Kaduna", "Kaduna North"))
        self.assertTrue(lead.activities.filter(text="Details updated.").exists())

    def test_importing_a_union_from_the_console(self):
        state = associations.create_association(name="NAPPS Kaduna State Chapter")
        UnionMember.objects.create(association=state, number=1, full_name="Hajiya Amina Bello", phone="08031234567", school_name="Bright Stars", joined_on=date.today())
        url = reverse("console:lead_import")
        page = self.client.get(url, {"union": str(state.id), "chapters": "on"})
        self.assertContains(page, "Hajiya Amina Bello")
        self.assertEqual(len(page.context["plan"]["new"]), 1)

        refused = self.client.post(url, {"union": str(state.id), "chapters": "on"}, follow=True)
        self.assertContains(refused, "Tick the box")
        self.assertFalse(Lead.objects.exists())

        done = self.client.post(url, {"union": str(state.id), "chapters": "on", "consent": "on"}, follow=True)
        self.assertContains(done, "1 new lead from NAPPS Kaduna State Chapter.")
        self.assertEqual(Lead.objects.get().source, LeadSource.UNION)

    def test_the_marketing_page_has_both_tabs(self):
        page = self.client.get(reverse("console:marketing"))
        self.assertContains(page, reverse("console:leads"))
        self.assertContains(self.client.get(reverse("console:leads")), reverse("console:marketing"))
