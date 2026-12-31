"""A report card as SkulGen Print reads it (print_source.py): exactly what the card holds, only for whoever may see
the card, with the pupil's passport photograph when the reader may see that too."""

import shutil
import tempfile
import uuid

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from apps.assessments.models import AssessmentType
from apps.designs import sources
from apps.media.constants import MediaType, Status, StorageProvider
from apps.media.models import MediaAsset
from apps.media.storage import get_storage
from apps.report_cards.models import ReportCard, ReportCardState
from apps.schools.models import Membership, Role
from apps.students.models import GuardianLink, StudentRegistration

from .test_ca_exam_breakdown import CompiledCardFixture

PHOTO = b"\xff\xd8\xff\xe0 a passport photograph"


@override_settings(MEDIA_STORAGE_BACKEND="local")
class PrintSourceTests(CompiledCardFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._root = tempfile.mkdtemp(prefix="skulgen_print_source_")
        cls._root_override = override_settings(MEDIA_LOCAL_ROOT=cls._root)
        cls._root_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._root_override.disable()
        shutil.rmtree(cls._root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        users = get_user_model().objects
        self.parent = Membership.objects.create(
            user=users.create_user("parent@brightgate.ng", "a-long-test-password-1"), school=self.school, role=Role.PARENT,
        )
        GuardianLink.objects.create(student=self.student, account_user=self.parent.user, name="Sani Bello", phone="08030000001")
        self.other_parent = Membership.objects.create(
            user=users.create_user("other@brightgate.ng", "a-long-test-password-1"), school=self.school, role=Role.PARENT,
        )
        self.score(AssessmentType.TEST, 32, 40, "40")
        self.score(AssessmentType.EXAM, 45, 60, "60")
        self.card_id = self.compile()["id"]

    def release(self):
        ReportCard.objects.filter(external_id=self.card_id).update(
            state=ReportCardState.RELEASED, released_at=timezone.now(),
        )

    def add_passport(self):
        StudentRegistration.objects.create(
            school=self.school, registration_id="REG-1", student=self.student, first_name="Amina", surname="Bello",
            gender="Female", academic_section="Primary", proposed_class="Primary 5A", primary_guardian="Sani Bello",
            guardian_phone="08030000001", admission_number="ADM-0001", student_code="STU-0001", status="active",
        )
        key = f"test/{uuid.uuid4()}.jpg"
        get_storage().write_bytes(key, PHOTO, mime_type="image/jpeg")
        MediaAsset.objects.create(
            school=self.school, owner_type="student_registration", owner_id="REG-1", category="profile_photo",
            stored_filename="p.jpg", mime_type="image/jpeg", media_type=MediaType.IMAGE, byte_size=len(PHOTO),
            checksum_sha256="0" * 64, storage_provider=StorageProvider.LOCAL, storage_key=key, status=Status.AVAILABLE,
        )

    def test_the_card_is_read_exactly_as_it_was_compiled(self):
        card = sources.report_card(self.administrator, self.card_id)
        self.assertEqual((card.id, card.state, card.released), (self.card_id, ReportCardState.DRAFT, False))
        self.assertEqual((card.student_name, card.student_code, card.admission_number), ("Amina Bello", "STU-0001", "ADM-0001"))
        self.assertEqual((card.class_name, card.section, card.term, card.session), ("Primary 5A", "Primary", "Term 1", "2026/2027"))
        (line,) = card.subjects
        self.assertEqual((line.subject, line.percent, line.grade), ("Mathematics", 77.0, "A"))
        self.assertEqual((line.ca_score, line.ca_maximum, line.exam_score, line.exam_maximum), (32.0, 40.0, 45.0, 60.0))
        self.assertEqual((card.overall_average, card.overall_grade), (77.0, "A"))
        self.assertEqual(card.grading_key[0], ("A", 70.0))
        self.assertIsNone(card.passport)

    def test_a_parent_reads_only_their_own_childs_released_card(self):
        self.assertIsNone(sources.report_card(self.parent, self.card_id))
        self.release()
        card = sources.report_card(self.parent, self.card_id)
        self.assertTrue(card.released)
        self.assertIsNotNone(card.released_at)
        self.assertIsNone(sources.report_card(self.other_parent, self.card_id))

    def test_nobody_reads_a_card_that_is_not_here(self):
        self.assertIsNone(sources.report_card(self.administrator, "RC-NOT-HERE"))

    def test_the_passport_is_printed_for_whoever_may_see_it(self):
        self.add_passport()
        self.release()
        self.assertEqual(sources.report_card(self.administrator, self.card_id).passport, PHOTO)
        self.assertEqual(sources.report_card(self.parent, self.card_id).passport, PHOTO)

    def test_a_passport_missing_from_storage_never_stops_the_card(self):
        self.add_passport()
        MediaAsset.objects.filter(owner_id="REG-1").update(storage_key="test/gone.jpg")
        card = sources.report_card(self.administrator, self.card_id)
        self.assertIsNotNone(card)
        self.assertIsNone(card.passport)
