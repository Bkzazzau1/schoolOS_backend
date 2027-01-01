"""SkulGen Print packages in the console (print.md 6, step 11): only SkulGen staff give a school a package, for one of
the school's own terms, and see what its orders used."""

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.academics.models import AcademicSession, AcademicTerm
from apps.printing.models import PrintOrder, PrintSchoolPackage
from apps.printing.tests.base import PrintTestCase


class ConsolePackageTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.staff_user = get_user_model().objects.create_user("ops@skulgen.com", "x-unused-x", is_staff=True)
        self.web = Client()
        self.web.force_login(self.staff_user)
        self.page = reverse("console:print_school_packages", args=[self.school.id])
        self.amina = self.pupil(self.primary, "Amina", "Bello")
        self.musa = self.pupil(self.primary, "Musa", "Danjuma")

    def give(self, **over):
        body = {"action": "assign", "term_id": str(self.term.id), "package": "standard", "pupils": "2",
                "note": "Paid by transfer on 2 Jan", **over}
        return self.web.post(self.page, body, follow=True)

    def test_only_skulgen_staff_reach_the_package_pages(self):
        for user in (self.owner.user, self.admin.user):
            outsider = Client()
            outsider.force_login(user)
            for url in (reverse("console:print_packages"), self.page):
                response = outsider.get(url)
                self.assertEqual(response.status_code, 302, url)
                self.assertIn("/admin/login/", response.url)
            outsider.post(self.page, {"action": "assign", "term_id": str(self.term.id), "package": "standard",
                                      "pupils": "2"})
        self.assertFalse(PrintSchoolPackage.objects.exists())

    def test_the_catalogue_and_a_school_picker(self):
        response = self.web.get(reverse("console:print_packages"))
        self.assertContains(response, "Standard")
        self.assertContains(response, "10 answer booklets")
        self.assertContains(response, "Placeholder quantities")
        picked = self.web.get(reverse("console:print_packages"), {"school": str(self.school.id)})
        self.assertRedirects(picked, self.page, fetch_redirect_response=False)

    def test_giving_a_package_for_a_term_then_seeing_what_is_used(self):
        page = self.web.get(self.page)
        self.assertContains(page, "First Term")
        self.assertContains(page, "No package for this term")
        response = self.give()
        self.assertContains(response, "has the Standard package for First Term 2026/2027, for 2 pupils")
        given = PrintSchoolPackage.objects.get()
        self.assertEqual((given.term_id, given.term_name, given.session_name, given.pupils, given.assigned_by),
                         (str(self.term.id), "First Term", "2026/2027", 2, self.staff_user))
        self.assertEqual((given.starts_on, given.ends_on), (self.term.starts_on, self.term.ends_on))
        self.approved(self.order())
        page = self.web.get(self.page)
        self.assertContains(page, "<td>Printed report cards</td><td>1</td><td>2</td><td>2</td><td>0</td>", html=False)
        # The order's page says how many the package covered.
        order = PrintOrder.objects.get()
        self.assertContains(self.web.get(reverse("console:print_order", args=[order.id])), "2 of 2 free: Standard")
        # Changed, not given twice; and it cannot be taken away once an order used it.
        self.give(pupils="5")
        self.assertEqual(PrintSchoolPackage.objects.get().pupils, 5)
        refused = self.web.post(self.page, {"action": "remove", "package_id": str(given.id)}, follow=True)
        self.assertContains(refused, "An order has used this package")
        self.assertTrue(PrintSchoolPackage.objects.exists())

    def test_a_package_no_order_used_can_be_taken_away(self):
        self.give()
        given = PrintSchoolPackage.objects.get()
        response = self.web.post(self.page, {"action": "remove", "package_id": str(given.id)}, follow=True)
        self.assertContains(response, "was taken away")
        self.assertFalse(PrintSchoolPackage.objects.exists())

    def test_only_the_schools_own_terms_and_real_packages(self):
        other_session = AcademicSession.objects.create(school=self.other_school, code="2026", name="2026/2027",
                                                       starts_on=self.session.starts_on, ends_on=self.session.ends_on)
        other_term = AcademicTerm.objects.create(session=other_session, code="t1", name="First Term", sequence=1,
                                                 starts_on=self.term.starts_on, ends_on=self.term.ends_on)
        self.assertContains(self.give(term_id=str(other_term.id)), "Choose one of the school&#x27;s terms.")
        self.assertContains(self.give(term_id="not-a-term"), "Choose one of the school&#x27;s terms.")
        self.assertContains(self.give(package="gold"), "Choose a package.")
        self.assertContains(self.give(pupils="0"), "Say how many pupils")
        self.assertFalse(PrintSchoolPackage.objects.exists())
