"""CA and exam on a report card: two parts of the total the card already showed, never a different total."""

import itertools
import random
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.academics.models import (
    AcademicClass,
    AcademicSession,
    AcademicTerm,
    ClassSubject,
    EnrollmentAcademicContext,
    Subject,
)
from apps.assessments.models import (
    AssessmentDefinition,
    AssessmentRecipient,
    AssessmentScore,
    AssessmentState,
    AssessmentType,
)
from apps.report_cards.breakdown import subject_result
from apps.report_cards.services import generate_report_card, serialize_report_card
from apps.schools.models import Membership, Role, School
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment


def mark(kind, score, maximum, weight="1"):
    assessment = SimpleNamespace(assessment_type=kind, maximum_score=maximum, weight=Decimal(weight))
    return SimpleNamespace(score=Decimal(str(score)), assessment=assessment)


class SubjectResultTests(SimpleTestCase):
    def test_the_usual_forty_sixty_split(self):
        result = subject_result([
            mark(AssessmentType.TEST, 16, 20, "20"),
            mark(AssessmentType.CA, 16, 20, "20"),
            mark(AssessmentType.EXAM, 45, 60, "60"),
        ])
        self.assertEqual((result.ca_score, result.ca_maximum), (Decimal("32"), Decimal("40")))
        self.assertEqual((result.exam_score, result.exam_maximum), (Decimal("45"), Decimal("60")))
        self.assertEqual((result.percent, result.included), (Decimal("77"), 3))

    def test_everything_but_an_exam_is_continuous_assessment(self):
        for kind in set(AssessmentType) - {AssessmentType.EXAM}:
            result = subject_result([mark(kind, 5, 10), mark(AssessmentType.EXAM, 10, 10)])
            self.assertEqual((result.ca_score, result.exam_score), (Decimal("25"), Decimal("50")), kind)

    def test_a_missing_part_is_blank_and_a_real_zero_is_zero(self):
        no_exam = subject_result([mark(AssessmentType.CA, 8, 10)])
        self.assertEqual((no_exam.ca_score, no_exam.ca_maximum), (Decimal("80"), Decimal("100")))
        self.assertIsNone(no_exam.exam_score)
        only_exam = subject_result([mark(AssessmentType.EXAM, 8, 10)])
        self.assertIsNone(only_exam.ca_score)
        zero = subject_result([mark(AssessmentType.CA, 8, 10), mark(AssessmentType.EXAM, 0, 10)])
        self.assertEqual((zero.exam_score, zero.exam_maximum), (Decimal("0"), Decimal("50")))

    def test_no_usable_score_gives_nothing(self):
        for scores in ([], [mark(AssessmentType.CA, 0, 0)], [mark(AssessmentType.CA, 5, 10, "0")]):
            result = subject_result(scores)
            self.assertIsNone(result.percent)
            self.assertIsNone(result.ca_score)

    def test_the_parts_always_add_up_and_never_pass_their_maximum(self):
        chance = random.Random(7)
        fixed = itertools.product((0, 1, 7, 20), (0, 13, 60), ("1", "33.33", "40"), ("1", "60", "66.67"))
        drawn = (
            (chance.randint(0, 2000) / 100, chance.randint(0, 6000) / 100, str(chance.randint(1, 9999) / 100),
             str(chance.randint(1, 9999) / 100))
            for _ in range(5000)
        )
        for ca, exam, ca_weight, exam_weight in itertools.chain(fixed, drawn):
            marks = [mark(AssessmentType.CA, ca, 20, ca_weight), mark(AssessmentType.EXAM, exam, 60, exam_weight)]
            result = subject_result(marks)
            case = (ca, exam, ca_weight, exam_weight)
            total = sum(m.score / m.assessment.maximum_score * 100 * m.assessment.weight for m in marks)
            expected = (total / sum(m.assessment.weight for m in marks)).quantize(Decimal("0.1"))
            self.assertEqual(result.percent, expected, case)
            self.assertEqual(result.ca_score + result.exam_score, result.percent, case)
            self.assertEqual(result.ca_maximum + result.exam_maximum, 100, case)
            self.assertTrue(0 <= result.ca_score <= result.ca_maximum, case)
            self.assertTrue(0 <= result.exam_score <= result.exam_maximum, case)


class CompiledCardFixture(TestCase):
    """One pupil in one class with one subject, ready for scores and a compiled card (test_print_source uses it too)."""

    def setUp(self):
        today = timezone.localdate()
        self.school = School.objects.create(name="BrightGate Academy", slug=f"bg-{uuid.uuid4().hex[:8]}")
        self.session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027",
            starts_on=today - timedelta(days=30), ends_on=today + timedelta(days=300),
        )
        self.term = AcademicTerm.objects.create(
            session=self.session, code="t1", name="Term 1", sequence=1,
            starts_on=today - timedelta(days=10), ends_on=today + timedelta(days=50),
        )
        self.academic_class = AcademicClass.objects.create(
            school=self.school, code="P5A", name="Primary 5A", section="Primary", level_order=1,
        )
        user = get_user_model().objects.create_user("admin@brightgate.ng", "a-long-test-password-1")
        self.administrator = Membership.objects.create(user=user, school=self.school, role=Role.ADMINISTRATOR)
        self.student = Student.objects.create(
            school=self.school, student_code="STU-0001", admission_number="ADM-0001", first_name="Amina", surname="Bello",
        )
        enrollment = StudentEnrollment.objects.create(
            school=self.school, student=self.student, academic_section="Primary", class_name="Primary 5A",
            status=EnrollmentStatus.ACTIVE, is_billable=True, started_at=timezone.now() - timedelta(days=10),
        )
        EnrollmentAcademicContext.objects.create(
            enrollment=enrollment, session=self.session, academic_class=self.academic_class,
            entry_term=self.term, source="test",
        )
        subject = Subject.objects.create(school=self.school, code="MTH", name="Mathematics")
        self.class_subject = ClassSubject.objects.create(
            session=self.session, academic_class=self.academic_class, subject=subject,
        )

    def score(self, kind, value, maximum, weight, state=AssessmentState.RELEASED):
        assessment = AssessmentDefinition.objects.create(
            school=self.school, external_id=f"a-{uuid.uuid4().hex}", class_subject=self.class_subject, term=self.term,
            author_membership=self.administrator, assessment_type=kind, state=state, maximum_score=maximum,
            weight=Decimal(weight),
        )
        recipient = AssessmentRecipient.objects.create(
            assessment=assessment, student=self.student, student_code="STU-0001", student_name="Amina Bello",
        )
        AssessmentScore.objects.create(
            assessment=assessment, recipient=recipient, student=self.student, score=Decimal(str(value)),
        )

    def compile(self):
        card = generate_report_card(
            school=self.school, student=self.student, term=self.term, actor=self.administrator
        )
        return serialize_report_card(card)


class CompiledCardTests(CompiledCardFixture):
    def test_the_app_receives_both_parts_and_the_same_total(self):
        self.score(AssessmentType.TEST, 32, 40, "40")
        self.score(AssessmentType.EXAM, 45, 60, "60")
        payload = self.compile()
        line = payload["subjects"][0]
        self.assertEqual((line["caScore"], line["caMaximum"]), (32.0, 40.0))
        self.assertEqual((line["examScore"], line["examMaximum"]), (45.0, 60.0))
        self.assertEqual((line["percent"], line["grade"], payload["overallAverage"]), (77.0, "A", 77.0))

    def test_an_exam_that_is_not_released_does_not_show(self):
        self.score(AssessmentType.TEST, 32, 40, "40")
        self.score(AssessmentType.EXAM, 45, 60, "60", state=AssessmentState.LOCKED)
        line = self.compile()["subjects"][0]
        self.assertIsNone(line["examScore"])
        self.assertEqual((line["caScore"], line["percent"]), (80.0, 80.0))

    def test_a_subject_without_scores_has_no_parts(self):
        line = self.compile()["subjects"][0]
        for key in ("caScore", "caMaximum", "examScore", "examMaximum", "percent"):
            self.assertIsNone(line[key], key)

    def test_the_app_receives_the_session_and_the_grading_key_a_printed_card_shows(self):
        card = self.compile()
        self.assertEqual(card["session"], "2026/2027")
        self.assertEqual(card["gradingKey"], [
            {"grade": "A", "from": 70}, {"grade": "B", "from": 60}, {"grade": "C", "from": 50},
            {"grade": "D", "from": 45}, {"grade": "E", "from": 40}, {"grade": "F", "from": 0},
        ])
