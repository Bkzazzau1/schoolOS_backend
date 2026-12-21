from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.schools.models import School

User = get_user_model()


class ReferrerPolicyTests(TestCase):
    """A page that tells browsers "no-referrer" makes them send "Origin: null" with
    that page's own forms, and Django's CSRF check then refuses every one of them
    (this broke every button on the live console until 2026-12-21)."""

    def test_no_template_tells_browsers_no_referrer(self):
        offenders = [
            str(path.relative_to(settings.BASE_DIR))
            for path in Path(settings.BASE_DIR, "apps").rglob("*.html")
            if 'content="no-referrer"' in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [])

    def test_a_console_form_passes_the_csrf_check_with_its_own_origin(self):
        operator = User.objects.create_user("ops@skulgen.com", "a-long-test-password-1", is_staff=True)
        client = Client(enforce_csrf_checks=True)
        client.force_login(operator)
        school = School.objects.create(name="Referrer School", slug="referrer-school")
        page = client.get(reverse("console:school_detail", args=[school.id]), secure=True)
        self.assertContains(page, '<meta name="referrer" content="same-origin">')
        token = client.cookies["csrftoken"].value
        url = reverse("console:organizations")
        same_site = client.post(url, {"csrfmiddlewaretoken": token}, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertNotEqual(same_site.status_code, 403)
        refused = client.post(url, {"csrfmiddlewaretoken": token}, secure=True, HTTP_ORIGIN="null")
        self.assertEqual(refused.status_code, 403, "what browsers sent while pages said no-referrer")
