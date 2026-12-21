from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import OrganizationSubscription, Plan, SubscriptionStatus
from apps.console import school_profile
from apps.media.models import MediaAsset
from apps.organizations.models import Organization, OrganizationAuditEvent, OrganizationMembership, OrganizationRole
from apps.schools.models import Membership, Role, School
from apps.students.models import GuardianLink, Student, StudentEnrollment
from apps.sync.models import MutationLog, SyncRecord

User = get_user_model()
PASSWORD = "a-long-test-password-1"


class SchoolPagesTestCase(TestCase):
    def setUp(self):
        self.operator = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.operator)
        plan = Plan.objects.create(code="standard-school-pages", name="Standard")
        self.organization = Organization.objects.create(name="BrightGate Group", slug="brightgate-pages")
        self.subscription = OrganizationSubscription.objects.create(
            organization=self.organization, plan=plan, status=SubscriptionStatus.ACTIVE
        )
        self.school = School.objects.create(
            name="BrightGate Academy", slug="bga-pages", organization=self.organization,
            school_type="secondary", state="kaduna", lga="Zaria", location="12 Gate Road",
        )
        self.owner = User.objects.create_user("owner@brightgate.ng", PASSWORD, first_name="Amina", last_name="Bello")
        self.owner.phone = "08031234567"
        self.owner.save(update_fields=["phone"])
        OrganizationMembership.objects.create(user=self.owner, organization=self.organization, role=OrganizationRole.OWNER)
        self.proprietor = Membership.objects.create(user=self.owner, school=self.school, role=Role.PROPRIETOR)
        teacher = User.objects.create_user("teacher@brightgate.ng", PASSWORD, first_name="Musa", last_name="Ali")
        Membership.objects.create(user=teacher, school=self.school, role=Role.TEACHER, last_seen_at=timezone.now())
        for number, (first, gender) in enumerate((("Ada", "Female"), ("Tunde", "male"), ("Zara", "F")), start=1):
            student = Student.objects.create(
                school=self.school, admission_number=f"A{number}", student_code=f"S{number}",
                first_name=first, surname="Okafor", gender=gender,
            )
            StudentEnrollment.objects.create(
                school=self.school, student=student, academic_section="Junior Secondary",
                class_name="JSS 1", status="active", started_at=timezone.now(),
            )
            GuardianLink.objects.create(student=student, name="Mrs Okafor", phone="08030000000")
        SyncRecord.objects.create(
            school=self.school, entity_type="administrator_staff_directory", entity_id="STAFF-1",
            payload={"name": "Musa Ali", "fileStatus": "Missing document"},
        )
        MutationLog.objects.create(
            school=self.school, mutation_id="m-1", membership=self.proprietor, entity_type="x",
            entity_id="1", operation="upsert", disposition="applied",
        )
        MediaAsset.objects.create(
            school=self.school, owner_type="gallery", owner_id="g1", category="gallery_photo",
            stored_filename="a.jpg", mime_type="image/jpeg", media_type="image", byte_size=2048,
            checksum_sha256="0" * 64, storage_provider="local", storage_key="pages/a.jpg", status="available",
        )

    def school_url(self, school=None):
        return reverse("console:school_detail", args=[(school or self.school).id])


class SchoolDetailTests(SchoolPagesTestCase):
    def test_shows_every_part_of_the_school(self):
        response = self.client.get(self.school_url())
        self.assertEqual(response.status_code, 200)
        profile = response.context["profile"]
        broken = [name for name, part in profile.items() if isinstance(part, dict) and part.get("unavailable")]
        self.assertEqual(broken, [], "every section loads")
        self.assertEqual(profile["students"]["active"], 3)
        self.assertEqual(profile["students"]["billable"], 3)
        self.assertEqual(dict(profile["students"]["genders"]), {"Female": 2, "Male": 1})
        self.assertEqual(profile["students"]["classes"][0]["count"], 3)
        self.assertEqual(profile["staff"]["on_file"], 1)
        self.assertEqual(profile["staff"]["files_missing_documents"], 1)
        self.assertEqual(profile["people"]["guardians"], 3)
        self.assertEqual(profile["people"]["guardian_phones"], 1)
        self.assertEqual(profile["activity"]["changes_total"], 1)
        self.assertEqual(profile["people"]["owners"][0]["phone"], "08031234567")
        self.assertIn("Musa Ali (Teacher)", profile["people"]["last_active_by"])
        for text in ("Amina Bello", "08031234567", "JSS 1", "Close this school", "Kaduna, Zaria"):
            self.assertContains(response, text)

    def test_a_broken_section_does_not_take_the_page_down(self):
        def broken(school):
            raise RuntimeError("boom")

        sections = tuple((name, broken if name == "storage" else gather) for name, gather in school_profile._SECTIONS)
        with mock.patch.object(school_profile, "_SECTIONS", sections), \
                self.assertLogs("apps.console.school_profile", "ERROR"):
            response = self.client.get(self.school_url())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["profile"]["storage"]["unavailable"])
        self.assertEqual(response.context["profile"]["students"]["active"], 3, "the other sections still load")
        self.assertContains(response, "This part could not be loaded.")

    def test_only_skulgen_staff_can_open_it(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.school_url())
        self.assertEqual(response.status_code, 302)

    def test_closing_needs_the_exact_name_then_closes_school_and_account(self):
        url = self.school_url()
        self.client.post(url, {"action": "close", "reason": "Fake", "confirm_name": "BrightGate", "close_account": "on"})
        self.school.refresh_from_db()
        self.assertTrue(self.school.is_active, "a wrong name closes nothing")

        response = self.client.post(
            url, {"action": "close", "reason": "Owner asked", "confirm_name": "  brightgate   academy ", "close_account": "on"},
            follow=True,
        )
        self.school.refresh_from_db()
        self.organization.refresh_from_db()
        self.assertFalse(self.school.is_active)
        self.assertFalse(self.organization.is_active)
        self.assertContains(response, "This school is closed.")
        self.assertContains(response, "Owner asked")

        response = self.client.post(url, {"action": "reopen"}, follow=True)
        self.school.refresh_from_db()
        self.organization.refresh_from_db()
        self.assertTrue(self.school.is_active)
        self.assertTrue(self.organization.is_active)
        self.assertContains(response, "open again")

    def test_closing_without_the_account_box_leaves_the_account_open(self):
        self.client.post(self.school_url(), {"action": "close", "reason": "Duplicate", "confirm_name": "BrightGate Academy"})
        self.school.refresh_from_db()
        self.organization.refresh_from_db()
        self.assertFalse(self.school.is_active)
        self.assertTrue(self.organization.is_active)


class SchoolListTests(SchoolPagesTestCase):
    def test_lists_open_schools_and_finds_closed_ones_on_request(self):
        closed = School.objects.create(name="Shut School", slug="shut-pages", organization=self.organization, is_active=False)
        url = reverse("console:schools")
        response = self.client.get(url)
        self.assertContains(response, self.school_url())
        self.assertNotContains(response, "Shut School")
        self.assertEqual(response.context["schools"][0].active_students, 3)

        response = self.client.get(url, {"account": "closed"})
        self.assertContains(response, self.school_url(closed))
        self.assertNotContains(response, "BrightGate Academy")

        response = self.client.get(url, {"q": "bright", "state": "kaduna"})
        self.assertEqual([s.name for s in response.context["schools"]], ["BrightGate Academy"])


class OrganizationPageTests(SchoolPagesTestCase):
    def org_url(self):
        return reverse("console:organization_detail", args=[self.organization.id])

    def test_the_list_and_page_open_each_school(self):
        listing = self.client.get(reverse("console:organizations"))
        self.assertContains(listing, self.org_url())
        self.assertContains(listing, "owner@brightgate.ng")
        page = self.client.get(self.org_url())
        self.assertContains(page, self.school_url())
        self.assertEqual(page.context["figures"]["active_students"], 3)
        self.assertContains(page, "Amina Bello")

    def test_closing_the_account_closes_its_schools_and_reopening_brings_them_back(self):
        self.client.post(self.org_url(), {"action": "close", "reason": "Unpaid", "confirm_name": "wrong"})
        self.organization.refresh_from_db()
        self.assertTrue(self.organization.is_active)

        self.client.post(self.org_url(), {"action": "close", "reason": "Unpaid", "confirm_name": "BrightGate Group"})
        self.organization.refresh_from_db()
        self.school.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertFalse(self.organization.is_active)
        self.assertFalse(self.school.is_active)
        self.assertEqual(self.subscription.status, SubscriptionStatus.CANCELLED)
        open_list = self.client.get(reverse("console:organizations"))
        self.assertNotIn(self.organization, list(open_list.context["organizations"]))
        closed_list = self.client.get(reverse("console:organizations"), {"account": "closed"})
        self.assertEqual(list(closed_list.context["organizations"]), [self.organization])
        page = self.client.get(self.org_url())
        self.assertContains(page, "This account is closed.")
        self.assertContains(page, "Organization closed")

        self.client.post(self.org_url(), {"action": "reopen"})
        self.organization.refresh_from_db()
        self.school.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertTrue(self.organization.is_active)
        self.assertTrue(self.school.is_active)
        self.assertEqual(self.subscription.status, SubscriptionStatus.ACTIVE)
        self.assertEqual(OrganizationAuditEvent.objects.filter(organization=self.organization).count(), 2)
