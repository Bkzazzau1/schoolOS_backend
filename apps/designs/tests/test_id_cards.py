"""Student ID cards (print.md 5): the design (id_card_format.py), the cards drawn (id_card_html.py), each pupil's card
issued with its own QR code (id_cards.py), the endpoints in document_views.py and the check page (web.py).

These tests stand in for WeasyPrint: each PDF "drawn" has as many blank pages as the HTML has pages. test_id_cards_pdf
draws real PDFs where WeasyPrint runs.
"""

import io
import re
import shutil
import tempfile
import uuid
from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.exceptions import PermissionDenied

from apps.core.errors import Rejected
from apps.designs import format as design_format, id_card_format, id_card_html, id_cards
from apps.designs.look import Look
from apps.designs.models import IssuedDocument
from apps.media.constants import MediaType, Status, StorageProvider
from apps.media.models import MediaAsset
from apps.media.storage import get_storage
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment, StudentRegistration, StudentStatus
from apps.sync.models import SyncRecord

from .base import NORTH, PUBLISHED, SOUTH, DesignsTestCase
from .test_sheets import pages_pdf

LOOK = Look(
    school_name="BrightGate <Academy>", motto="Knowledge is light", address="4 Ahmadu Bello Way", contacts=("0803",),
    main="#2140AC", accent="#A8F0C8", logo=None, watermark_logo=None, signatures=(), fingerprint="f",
)
CARD = id_card_html.Card(name="Ƙasimu <b>Bello</b>", class_name="JSS 2 Gold", admission_number="SKG/1",
                         student_code="STU-1", valid_until="31 July 2027", qr="data:image/svg+xml;base64,AAAA")


def card_design(template="classic", **settings):
    return design_format.normalize({"format": 1, "product": "id_card", "template": template, "settings": settings})


def later(days=200) -> str:
    return (timezone.localdate() + timedelta(days=days)).isoformat()


def page_count(html_text: str) -> int:
    return len(re.findall(r'<div class="page[ "]', html_text))


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (480, 640), (200, 170, 150)).save(buffer, format="JPEG")
    return buffer.getvalue()


class IdCardFormatTests(SimpleTestCase):
    def test_a_card_starts_across_with_a_photo_a_back_and_no_expiry_date(self):
        settings = card_design()["settings"]
        self.assertEqual((settings["orientation"], settings["photo"], settings["photoPosition"]), ("landscape", True, "left"))
        self.assertEqual(settings["fields"], {"class": True, "admissionNumber": True, "studentCode": False})
        self.assertEqual(settings["back"], {"show": True, "address": True, "contacts": True})
        self.assertIsNone(settings["expiresOn"])
        self.assertEqual(card_design("clean", expiresOn="2027-07-31")["settings"]["expiresOn"], "2027-07-31")

    def test_nothing_about_a_pupils_health_family_fees_birthday_or_home_can_be_switched_on(self):
        for field in ("dateOfBirth", "address", "guardian", "bloodGroup", "fees"):
            with self.assertRaises(Rejected):
                card_design(fields={field: True})
        with self.assertRaises(Rejected):
            card_design(back={"homeAddress": True})

    def test_wrong_settings_are_refused(self):
        for settings in (
            {"orientation": "square"}, {"photoPosition": "top"}, {"watermark": "schoolName"}, {"photo": "yes"},
            {"expiresOn": "31/07/2027"}, {"expiresOn": "2027-13-01"}, {"expiresOn": 20270731}, {"title": ""},
            {"title": "x" * 31}, {"backText": "one\ntwo\nthree\nfour\nfive"}, {"qr": False},
            {"signatures": [{"markId": "principal", "caption": "Principal"}, {"markId": "stamp", "caption": "Stamp"}]},
        ):
            with self.assertRaises(Rejected, msg=settings):
                card_design(**settings)

    def test_an_expiry_date_must_be_chosen_still_to_come_and_within_ten_years(self):
        today = date(2027, 1, 1)
        self.assertIn("Choose the date", id_card_format.expiry_problem(None, today))
        self.assertIn("has passed", id_card_format.expiry_problem("2027-01-01", today))
        self.assertIn("at most 10 years", id_card_format.expiry_problem("2037-06-01", today))
        self.assertIsNone(id_card_format.expiry_problem("2027-07-31", today))


class IdCardHtmlTests(SimpleTestCase):
    def test_a_sheet_puts_ten_across_cards_on_a_page_and_their_backs_as_mirror_images(self):
        html = id_card_html.build(card_design(), LOOK, [CARD] * 11, layout="sheet")
        self.assertEqual(page_count(html), 4)  # fronts and backs of ten, then of one
        pages = html.split('<div class="page">')[1:]
        self.assertEqual(pages[0].count('class="slot"'), 10)
        self.assertIn('<div class="slot" style="left:16.40mm;top:7.55mm', pages[0])
        # The first card's back is in the other column, so printing both sides puts it behind its front.
        self.assertIn('<div class="slot" style="left:108.00mm;top:7.55mm', pages[3])
        self.assertIn("side back", pages[3])
        self.assertNotIn("<b>Bello", html)
        self.assertIn("Ƙasimu &lt;b&gt;Bello&lt;/b&gt;", html)
        self.assertIn("BrightGate &lt;Academy&gt;", html)

    def test_upright_cards_are_nine_a_page_and_a_card_without_a_back_has_its_qr_code_on_the_front(self):
        html = id_card_html.build(card_design(orientation="portrait", back={"show": False}), LOOK, [CARD] * 9,
                                  layout="sheet")
        self.assertEqual(page_count(html), 1)
        self.assertEqual(html.count('class="slot"'), 9)
        self.assertNotIn("side back", html)
        self.assertIn("qr-front", html)
        self.assertIn('<img class="qr"', html)

    def test_a_card_printer_gets_one_side_a_page_with_bleed(self):
        html = id_card_html.build(card_design(), LOOK, [CARD, CARD], layout="single")
        self.assertEqual(page_count(html), 4)
        self.assertIn("size: 91.60mm 59.98mm", html)
        self.assertIn('class="card" style="left:3.0mm;top:3.0mm;width:85.6mm;height:53.98mm"', html)

    def test_what_a_design_switches_off_is_not_on_the_card(self):
        html = id_card_html.build(card_design(photo=False, fields={"class": False, "admissionNumber": False}),
                                  LOOK, [CARD], layout="sheet")
        self.assertNotIn('class="photo"', html)
        self.assertNotIn("JSS 2 Gold", html)
        self.assertNotIn("SKG/1", html)
        self.assertIn("31 July 2027", html)  # the expiry date is always on it
        shown = id_card_html.build(card_design(fields={"studentCode": True}), LOOK, [CARD], layout="sheet")
        self.assertIn("STU-1", shown)
        self.assertIn("4 Ahmadu Bello Way", shown)
        hidden = id_card_html.build(card_design(back={"address": False, "contacts": False}), LOOK, [CARD], layout="sheet")
        self.assertNotIn("4 Ahmadu Bello Way", hidden)
        self.assertNotIn("0803", hidden)


@override_settings(MEDIA_STORAGE_BACKEND="local")
class IdCardEndpointTests(DesignsTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._root = tempfile.mkdtemp(prefix="skulgen_id_cards_")
        cls._root_override = override_settings(MEDIA_LOCAL_ROOT=cls._root)
        cls._root_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._root_override.disable()
        shutil.rmtree(cls._root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.save_kit()
        self.zainab = self.pupil("Zainab", "Umar", "JSS 1A", "Secondary")
        self.adamu = self.pupil("Adamu", "Bello", "JSS 1A", "Secondary")
        self.ada = self.pupil("Ada", "Obi", "Primary 5A", "Primary")
        self.drawn: list[str] = []
        for patch in (mock.patch("apps.designs.pdf.available", return_value=True),
                      mock.patch("apps.designs.pdf.html_to_pdf", side_effect=self.fake),
                      mock.patch("apps.designs.pdf.htmls_to_pdf", side_effect=self.fake_many)):
            patch.start()
            self.addCleanup(patch.stop)

    def pupil(self, first, surname, class_name, section, photo=True):
        number = Student.objects.filter(school=self.school).count() + 1
        student = Student.objects.create(
            school=self.school, student_code=f"STU-{number:04d}", admission_number=f"ADM-{number:04d}",
            first_name=first, surname=surname, date_of_birth=date(2014, 5, 6), address="12 Secret Close, Kaduna",
            medical_conditions="Asthma",
        )
        StudentEnrollment.objects.create(
            school=self.school, student=student, academic_section=section, class_name=class_name,
            status=EnrollmentStatus.ACTIVE, is_billable=True, started_at=timezone.now() - timedelta(days=10),
        )
        registration = f"REG-{number}"
        StudentRegistration.objects.create(
            school=self.school, registration_id=registration, student=student, first_name=first, surname=surname,
            gender="Female", academic_section=section, proposed_class=class_name, primary_guardian="Sani Bello",
            guardian_phone="08030000001", admission_number=student.admission_number, student_code=student.student_code,
            status="active",
        )
        if photo:
            data = jpeg()
            key = f"test/{uuid.uuid4()}.jpg"
            get_storage().write_bytes(key, data, mime_type="image/jpeg")
            MediaAsset.objects.create(
                school=self.school, owner_type="student_registration", owner_id=registration, category="profile_photo",
                stored_filename="p.jpg", mime_type="image/jpeg", media_type=MediaType.IMAGE, byte_size=len(data),
                checksum_sha256="0" * 64, storage_provider=StorageProvider.LOCAL, storage_key=key,
                status=Status.AVAILABLE,
            )
        student.registration_key = registration
        return student

    def fake(self, html_text):
        self.drawn.append(html_text)
        return pages_pdf(page_count(html_text))

    def fake_many(self, htmls):
        self.drawn.extend(htmls)
        return pages_pdf(sum(page_count(h) for h in htmls))

    def publish(self, section=None, **settings):
        design_id = f"id_card:{section}" if section else "id_card"
        document = {"format": 1, "product": "id_card", "template": "classic",
                    "settings": {"header": {"logo": False}, "expiresOn": later(), **settings}}
        self.ok(self.save_design(design_id, document))
        response = self.call("post", f"{design_id}/publish/")
        self.assertIn(response.status_code, (200, 201), response.content)

    def cards(self, *pupils, who=None, **body):
        body = {"registrationIds": [p.registration_key for p in pupils], **body}
        return self.call("post", "id-cards/pdf/", who=who, body=body)

    def check(self, *pupils, who=None):
        return self.call("post", "id-cards/check/", who=who,
                         body={"registrationIds": [p.registration_key for p in pupils]})

    def issued(self, pupil):
        return list(IssuedDocument.objects.filter(school=self.school, kind="id_card", subject_id=str(pupil.id))
                    .order_by("subject_version"))

    def scan(self, document):
        self.client.logout()
        return self.client.get(f"/verify/{document.token}/")

    # -- printing ------------------------------------------------------------------------------------------------

    def test_each_pupil_gets_a_card_with_its_own_check_code_and_nothing_private_on_it(self):
        self.publish()
        response = self.cards(self.adamu, self.zainab)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual((response["X-Cards"], response["X-Cards-Issued"], response["X-Cards-Replaced"]), ("2", "2", "0"))
        self.assertEqual(response["X-Cards-Without-Photo"], "0")
        html = self.drawn[-1]
        self.assertLess(html.index("Adamu Bello"), html.index("Zainab Umar"))
        self.assertEqual(html.count('<img class="qr"'), 2)
        self.assertEqual(html.count('class="photo"><img'), 2)
        for private in ("Secret Close", "Asthma", "2014", "Sani Bello", "08030000001"):
            self.assertNotIn(private, html)
        (card,) = self.issued(self.adamu)
        self.assertEqual((card.status, card.subject_version, card.initials), ("valid", 1, "A. B."))
        self.assertEqual(card.data["name"], "Adamu Bello")
        self.assertEqual(card.data["className"], "JSS 1A")
        self.assertIsNone(card.pdf)
        self.assertNotEqual(card.token, self.issued(self.zainab)[0].token)

    def test_printing_again_gives_the_same_cards(self):
        self.publish()
        self.cards(self.adamu, self.zainab)
        tokens = [d.token for d in IssuedDocument.objects.filter(kind="id_card")]
        self.assertEqual(self.check(self.adamu, self.zainab).json(), {
            "cards": 2, "same": 2, "changed": 0, "new": 0, "withoutPhoto": 0, "expiresOn": [later()],
        })
        response = self.cards(self.adamu, self.zainab)
        self.assertEqual((response["X-Cards-Issued"], response["X-Cards-Replaced"]), ("0", "0"))
        self.assertEqual(sorted(d.token for d in IssuedDocument.objects.filter(kind="id_card")), sorted(tokens))

    def test_a_pupil_whose_card_changed_gets_a_new_one_and_the_old_one_says_replaced(self):
        self.publish()
        self.cards(self.adamu)
        StudentEnrollment.objects.filter(student=self.adamu).update(class_name="JSS 2A")
        self.assertEqual(self.check(self.adamu).json()["changed"], 1)
        response = self.cards(self.adamu)
        self.assertEqual((response["X-Cards-Issued"], response["X-Cards-Replaced"]), ("1", "1"))
        old, new = self.issued(self.adamu)
        self.assertEqual((old.status, new.status, new.subject_version), ("replaced", "valid", 2))
        self.assertEqual(new.data["className"], "JSS 2A")
        page = self.scan(old).content.decode()
        self.assertIn("This ID card has been replaced", page)
        self.assertIn("Adamu Bello", page)

    def test_a_new_design_gives_new_cards(self):
        self.publish()
        self.cards(self.adamu)
        self.publish(title="Pupil Card")
        self.assertEqual(self.check(self.adamu).json()["changed"], 1)
        self.cards(self.adamu)
        self.assertEqual([d.status for d in self.issued(self.adamu)], ["replaced", "valid"])

    def test_a_lost_card_is_cancelled_when_it_is_replaced(self):
        self.publish()
        self.cards(self.adamu)
        response = self.cards(self.adamu, replace=True)
        self.assertEqual((response["X-Cards-Issued"], response["X-Cards-Replaced"]), ("1", "1"))
        lost, new = self.issued(self.adamu)
        self.assertEqual((lost.status, new.status), ("cancelled", "valid"))
        self.assertIn("This ID card was cancelled", self.scan(lost).content.decode())
        self.assertEqual(self.cards(self.adamu, replace="yes").status_code, 422)

    def test_the_check_page_shows_the_school_the_pupils_name_and_the_expiry_date_only(self):
        self.publish(fields={"studentCode": True})
        self.cards(self.adamu)
        (card,) = self.issued(self.adamu)
        response = self.scan(card)
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn("This is a genuine student ID card", page)
        self.assertIn("Adamu Bello", page)
        self.assertIn(self.school.name, page)
        self.assertIn(id_cards.long_date(later()), page)
        for hidden in ("JSS 1A", "ADM-", "STU-", "<img"):
            self.assertNotIn(hidden, page)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_an_expired_card_says_so(self):
        self.publish()
        self.cards(self.adamu)
        (card,) = self.issued(self.adamu)
        card.data = {**card.data, "expiresOn": (timezone.localdate() - timedelta(days=1)).isoformat()}
        card.save(update_fields=["data"])
        self.assertIn("This student ID card has expired", self.scan(card).content.decode())

    def test_each_section_prints_with_its_own_design(self):
        self.publish()
        self.publish(section="primary", orientation="portrait", title="Pupil Card")
        response = self.cards(self.adamu, self.ada, self.zainab)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(self.drawn), 2)
        secondary, primary = self.drawn
        self.assertIn("Adamu Bello", secondary)
        self.assertIn("Zainab Umar", secondary)
        self.assertIn("Ada Obi", primary)
        self.assertIn("Pupil Card", primary)
        self.assertIn("front portrait", primary)

    def test_a_pupil_without_a_photograph_gets_a_box_to_paste_one_in(self):
        self.publish()
        musa = self.pupil("Musa", "Garba", "JSS 1A", "Secondary", photo=False)
        response = self.cards(musa)
        self.assertEqual(response["X-Cards-Without-Photo"], "1")
        self.assertIn("<span>Photo</span>", self.drawn[-1])
        self.assertEqual(self.check(musa).json()["withoutPhoto"], 1)

    def test_the_cards_can_be_drawn_one_a_page_for_a_card_printer(self):
        self.publish()
        response = self.cards(self.adamu, layout="single")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("size: 91.60mm 59.98mm", self.drawn[-1])
        self.assertEqual(self.cards(self.adamu, layout="poster").status_code, 422)

    # -- what stops a card -------------------------------------------------------------------------------------

    def test_no_card_is_issued_without_an_expiry_date_still_to_come(self):
        response = self.cards(self.adamu)  # nothing published: the template as it comes has no date
        self.assertEqual(response.status_code, 422)
        self.assertIn("Choose the date these ID cards stop being valid", response.json()["message"])
        self.publish()
        # The date passes after the design was published.
        published = SyncRecord.objects.get(school=self.school, entity_type=PUBLISHED, entity_id="id_card")
        published.payload["design"]["settings"]["expiresOn"] = (timezone.localdate() - timedelta(days=3)).isoformat()
        published.save(update_fields=["payload"])
        response = self.cards(self.adamu)
        self.assertEqual(response.status_code, 422)
        self.assertIn("has passed", response.json()["message"])
        self.assertEqual(IssuedDocument.objects.count(), 0)

    def test_only_pupils_at_the_school_whom_this_person_may_see_get_cards(self):
        self.publish()
        Student.objects.filter(id=self.zainab.id).update(status=StudentStatus.WITHDRAWN)
        response = self.cards(self.adamu, self.zainab)
        self.assertEqual(response.status_code, 422)
        self.assertIn("1 of these 2 pupils", response.json()["message"])
        self.assertEqual(IssuedDocument.objects.count(), 0)
        unknown = self.call("post", "id-cards/pdf/", body={"registrationIds": ["REG-NOT-HERE"]})
        self.assertEqual(unknown.status_code, 422)
        by_id = self.call("post", "id-cards/pdf/", body={"studentIds": [str(self.adamu.id)]})
        self.assertEqual(by_id.status_code, 200, by_id.content)
        self.assertEqual(self.call("post", "id-cards/pdf/", body={}).status_code, 422)
        self.assertEqual(self.call("post", "id-cards/pdf/", body={"registrationIds": "REG-1"}).status_code, 422)
        twice = self.call("post", "id-cards/pdf/", body={"registrationIds": [self.adamu.registration_key] * 2})
        self.assertEqual(twice.status_code, 422)
        with mock.patch.object(id_cards, "MAX_CARDS", 1):
            self.assertEqual(self.cards(self.adamu, self.zainab).status_code, 422)

    def test_someone_limited_to_one_campus_prints_only_that_campuses_pupils(self):
        from apps.academics.models import AcademicClass, AcademicSession, AcademicTerm, EnrollmentAcademicContext

        self.publish()
        today = timezone.localdate()
        session = AcademicSession.objects.create(school=self.school, code="2026", name="2026/2027",
                                                 starts_on=today - timedelta(days=30), ends_on=today + timedelta(days=300))
        term = AcademicTerm.objects.create(session=session, code="t1", name="First Term", sequence=1,
                                           starts_on=today - timedelta(days=10), ends_on=today + timedelta(days=50))
        jss = AcademicClass.objects.create(school=self.school, code="JSS1A", name="JSS 1A", section="Secondary",
                                           level_order=7, campus_id=SOUTH)
        for enrollment in StudentEnrollment.objects.filter(student=self.adamu):
            EnrollmentAcademicContext.objects.create(enrollment=enrollment, session=session, academic_class=jss,
                                                     entry_term=term, source="test")
        administrator = self.members["administrator"]
        self.limit(administrator, NORTH)
        self.assertEqual(self.cards(self.adamu, who=administrator).status_code, 422)
        self.assertEqual(self.cards(self.adamu).status_code, 200)

    def test_only_the_owner_and_the_administrator_print_cards(self):
        self.publish()
        self.assertEqual(self.cards(self.adamu, who=self.members["administrator"]).status_code, 200)
        for role in ("principal", "teacher", "parent", "student"):
            self.assertEqual(self.cards(self.adamu, who=self.members[role]).status_code, 403, role)
            self.assertEqual(self.check(self.adamu, who=self.members[role]).status_code, 403, role)

    def test_printing_cards_needs_the_paid_plan_feature_once_locks_are_on(self):
        self.publish()
        with mock.patch("apps.billing.premium_access.enforce_premium",
                        side_effect=PermissionDenied("This needs a paid SkulGen plan")) as enforce:
            self.assertEqual(self.cards(self.adamu).status_code, 403)
        self.assertEqual(enforce.call_args.kwargs["code"], "student_id_cards")
        self.assertEqual(IssuedDocument.objects.count(), 0)

    def test_nothing_is_issued_when_the_pdf_cannot_be_made(self):
        self.publish()
        with mock.patch("apps.designs.pdf.available", return_value=False):
            self.assertEqual(self.cards(self.adamu).status_code, 503)
        with mock.patch("apps.designs.pdf.htmls_to_pdf", side_effect=RuntimeError("renderer crashed")):
            with self.assertRaises(RuntimeError):
                self.cards(self.adamu)
        self.assertEqual(IssuedDocument.objects.count(), 0)

    # -- plastic cards (SkulGen Print) ---------------------------------------------------------------------------

    def test_an_ordered_card_is_valid_only_once_it_is_delivered(self):
        self.publish()
        self.cards(self.adamu)
        pupils = id_cards.pupils_for(self.owner, student_ids=[str(self.adamu.id)])
        made = id_cards.make(self.owner, pupils, layout="single", pending=True)
        paper, plastic = self.issued(self.adamu)
        self.assertEqual((paper.status, plastic.status, made.issued, made.replaced), ("valid", "pending", 1, 0))
        self.assertIn("This ID card is not valid yet", self.scan(plastic).content.decode())
        self.assertEqual(id_cards.activate(self.school, [plastic.id]), 1)
        paper.refresh_from_db()
        plastic.refresh_from_db()
        self.assertEqual((paper.status, plastic.status), ("replaced", "valid"))
        self.assertEqual(id_cards.activate(self.school, [plastic.id]), 0)

    def test_an_ordered_card_that_is_never_delivered_is_cancelled(self):
        self.publish()
        pupils = id_cards.pupils_for(self.owner, student_ids=[str(self.zainab.id)])
        made = id_cards.make(self.owner, pupils, layout="single", pending=True)
        self.assertEqual(id_cards.cancel_pending(self.school, [d.id for d in made.documents]), 1)
        self.assertEqual([d.status for d in self.issued(self.zainab)], ["cancelled"])

    # -- the design -------------------------------------------------------------------------------------------

    def test_a_design_is_previewed_with_a_sample_pupil(self):
        response = self.call("post", "preview/", body={"design": {"format": 1, "product": "id_card", "template": "clean"}})
        self.assertEqual(response.status_code, 200, response.content)
        html = self.drawn[-1]
        self.assertIn("SAMPLE - not a real pupil", html)
        self.assertIn("the date you choose", html)
        self.assertIn("QR code", html)
        self.assertEqual(IssuedDocument.objects.count(), 0)

    def test_a_design_is_published_only_with_an_expiry_date_still_to_come(self):
        document = {"format": 1, "product": "id_card", "template": "classic", "settings": {"header": {"logo": False}}}
        self.ok(self.save_design("id_card", document))
        response = self.call("post", "id_card/publish/")
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn("expiry_missing", {p["code"] for p in response.json()["problems"]})
        document["settings"]["expiresOn"] = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.ok(self.save_design("id_card", document))
        self.assertIn("expiry_wrong", {p["code"] for p in self.call("post", "id_card/publish/").json()["problems"]})

    def test_the_back_needs_the_schools_address_and_contacts_in_the_brand_kit(self):
        self.save_kit(address="", phone="", email="", website="")
        document = {"format": 1, "product": "id_card", "template": "classic",
                    "settings": {"header": {"logo": False}, "expiresOn": later()}}
        self.ok(self.save_design("id_card", document))
        problems = {p["code"]: p["message"] for p in self.call("post", "id_card/publish/").json()["problems"]}
        self.assertIn("on the back", problems["address_missing"])
        self.assertIn("on the back", problems["contacts_missing"])
        document["settings"]["back"] = {"show": False}
        self.ok(self.save_design("id_card", document))
        self.assertEqual(self.call("post", "id_card/publish/").status_code, 201)

    def test_the_templates_list_the_id_card_and_its_limits(self):
        body = self.call("get", "templates/").json()
        self.assertIn("id_card", body["products"])
        self.assertEqual({t["key"] for t in body["templates"] if t["product"] == "id_card"}, {"classic", "clean"})
        self.assertEqual(body["limits"]["idCards"]["orientations"], ["landscape", "portrait"])
        self.assertEqual(body["limits"]["idCards"]["maxCards"], id_cards.MAX_CARDS)
