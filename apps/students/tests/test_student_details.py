"""A student's full details (apps/students/profile.py): kept on the
registration, copied onto the canonical Student when it is activated and on
every later edit, checked with words the office can act on, and shown by the
student detail API with the student's passport photograph."""

import uuid
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.media.constants import MediaType, Status, StorageProvider
from apps.media.models import MediaAsset
from apps.schools.models import Membership, School
from apps.students.models import GuardianLink, StudentRegistration
from apps.sync.models import SyncRecord
from apps.sync.services import ACCEPTED, REJECTED, apply_mutation

REG = "REG-DETAILS-1"

DETAILS = {
    "nationality": "Nigerian",
    "stateOfOrigin": "kaduna",
    "lgaOfOrigin": "  Zaria  ",
    "religion": "Islam",
    "nin": "123 4567 8901",
    "bloodGroup": "O+",
    "genotype": "AS",
    "allergies": "Groundnuts",
    "medicalConditions": "Asthma - keeps an inhaler in her bag.",
    "guardianOccupation": "Civil servant",
    "otherParentName": "Hauwa Bello",
    "otherParentRelationship": "Mother",
    "otherParentPhone": "+234 803 111 2222",
    "otherParentOccupation": "Nurse",
    "emergencyName": "Musa Bello",
    "emergencyRelationship": "Uncle",
    "emergencyPhone": "0805 333 4444",
}


def _registration(status="Admission in progress", **changes):
    return {
        "registrationId": REG,
        "firstName": "Amina", "surname": "Bello", "otherName": "",
        "dateOfBirth": "2016-05-04", "gender": "Female",
        "academicSection": "Primary", "proposedClass": "Primary 1",
        "previousSchool": "", "address": "4 Ahmadu Bello Way",
        "admissionNumber": "PRA/2026/301", "studentId": "PRA-STU-301",
        "status": status,
        "primaryGuardian": "Sani Bello", "relationship": "Father",
        "guardianPhone": "08039998877", "guardianEmail": "",
        "familyAccount": "", "siblingLink": "",
        "birthCertificateStatus": "", "previousSchoolRecordStatus": "",
        "guardianIdentificationStatus": "", "financeSetupStatus": "", "transportMealStatus": "",
        "sourceApplicantReference": "",
        **changes,
    }


class StudentDetailsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cache.clear()
        call_command("seed_play_review", stdout=StringIO())
        cls.school = School.objects.get(name="Play Review Academy")
        cls.admin = Membership.objects.select_related("user").get(school=cls.school, role="administrator")
        cls.principal = Membership.objects.select_related("user").get(school=cls.school, role="principal")
        cls.teacher = Membership.objects.select_related("user").filter(school=cls.school, role="teacher").first()

    def _send(self, payload):
        record = SyncRecord.objects.filter(school=self.school, entity_type="student_registration", entity_id=REG).first()
        mutation = {
            "id": str(uuid.uuid4()), "tenantId": self.school.id, "membershipId": self.admin.id,
            "entityType": "student_registration", "entityId": REG,
            "operation": "create" if record is None else "update", "payload": payload,
        }
        if record is not None:
            mutation["baseVersion"] = record.version
        return apply_mutation(self.admin.user, mutation)

    def _registered(self):
        return StudentRegistration.objects.select_related("student").get(school=self.school, registration_id=REG)

    def _stored(self):
        return SyncRecord.objects.get(school=self.school, entity_type="student_registration", entity_id=REG).payload

    def test_every_detail_is_kept_on_the_registration_and_the_student(self):
        outcome = self._send(_registration(status="Active", **DETAILS))
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)

        stored = self._stored()
        self.assertEqual(stored["nin"], "12345678901")
        self.assertEqual(stored["lgaOfOrigin"], "Zaria")
        self.assertEqual(stored["otherParentPhone"], "08031112222")
        self.assertEqual(stored["emergencyPhone"], "08053334444")

        registration = self._registered()
        self.assertEqual(registration.genotype, "AS")
        self.assertEqual(registration.guardian_occupation, "Civil servant")
        student = registration.student
        self.assertEqual(student.state_of_origin, "kaduna")
        self.assertEqual(student.lga_of_origin, "Zaria")
        self.assertEqual(student.religion, "Islam")
        self.assertEqual(student.nin, "12345678901")
        self.assertEqual(student.blood_group, "O+")
        self.assertEqual(student.genotype, "AS")
        self.assertEqual(student.allergies, "Groundnuts")
        self.assertEqual(student.medical_conditions, "Asthma - keeps an inhaler in her bag.")
        self.assertEqual(student.other_parent_name, "Hauwa Bello")
        self.assertEqual(student.other_parent_phone, "08031112222")
        self.assertEqual(student.emergency_name, "Musa Bello")
        self.assertEqual(student.emergency_phone, "08053334444")
        guardian = GuardianLink.objects.get(student=student, is_primary=True)
        self.assertEqual(guardian.occupation, "Civil servant")

    def test_details_can_be_filled_in_after_the_student_is_active(self):
        self.assertEqual(self._send(_registration(status="Active")).disposition, ACCEPTED)
        self.assertEqual(self._registered().student.genotype, "")

        outcome = self._send(_registration(status="Active", **DETAILS))
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        student = self._registered().student
        self.assertEqual(student.genotype, "AS")
        self.assertEqual(student.emergency_name, "Musa Bello")
        self.assertEqual(GuardianLink.objects.get(student=student, is_primary=True).occupation, "Civil servant")

    def test_an_app_that_does_not_know_the_details_never_wipes_them(self):
        self._send(_registration(status="Active", **DETAILS))
        outcome = self._send(_registration(status="Active", address="9 New Road"))
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        self.assertEqual(self._stored()["genotype"], "AS")
        student = self._registered().student
        self.assertEqual(student.address, "9 New Road")
        self.assertEqual(student.genotype, "AS")
        self.assertEqual(student.nin, "12345678901")

    def test_a_detail_can_be_cleared_on_purpose(self):
        self._send(_registration(status="Active", **DETAILS))
        outcome = self._send(_registration(status="Active", **{**DETAILS, "allergies": "", "nin": ""}))
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        student = self._registered().student
        self.assertEqual(student.allergies, "")
        self.assertEqual(student.nin, "")

    def test_wrong_details_are_refused_in_plain_words(self):
        cases = {
            "stateOfOrigin": ("atlantis", "Choose the state of origin from the list."),
            "nin": ("1234", "The NIN must be exactly 11 digits."),
            "bloodGroup": ("C+", "bloodGroup must be one of"),
            "genotype": ("XY", "genotype must be one of"),
            "religion": ("Sun", "religion must be one of"),
            "otherParentPhone": ("12345", "Enter the other parent's phone as an 11-digit Nigerian number"),
            "emergencyPhone": ("080", "Enter the emergency phone as an 11-digit Nigerian number"),
            "lgaOfOrigin": ("x" * 101, "lgaOfOrigin is too long."),
            "allergies": ("x" * 501, "allergies is too long."),
        }
        for key, (value, words) in cases.items():
            with self.subTest(key=key):
                outcome = self._send(_registration(**{**DETAILS, key: value}))
                self.assertEqual(outcome.disposition, REJECTED)
                self.assertIn(words, outcome.message)

    def test_the_student_detail_api_shows_the_details_and_the_passport(self):
        self._send(_registration(status="Active", **DETAILS))
        student = self._registered().student
        client = APIClient()
        client.force_authenticate(self.admin.user)
        url = f"/api/v1/schools/{self.school.id}/students/{student.id}/?membership={self.admin.id}"

        shown = client.get(url).json()
        self.assertEqual(shown["registrationId"], REG)
        self.assertIsNone(shown["passportAssetId"])
        self.assertEqual(shown["details"]["genotype"], "AS")
        self.assertEqual(shown["details"]["stateOfOriginLabel"], "Kaduna")
        self.assertEqual(shown["details"]["guardianOccupation"], "Civil servant")
        self.assertEqual(shown["details"]["emergencyPhone"], "08053334444")

        photo = MediaAsset.objects.create(
            school=self.school, owner_type="student_registration", owner_id=REG, category="profile_photo",
            stored_filename="p.jpg", mime_type="image/jpeg", media_type=MediaType.IMAGE, byte_size=10,
            checksum_sha256="0" * 64, storage_provider=StorageProvider.LOCAL, storage_key=f"test/{uuid.uuid4()}.jpg",
            status=Status.AVAILABLE,
        )
        self.assertEqual(client.get(url).json()["passportAssetId"], str(photo.id))

    def test_a_teacher_cannot_read_a_students_details(self):
        self._send(_registration(status="Active", **DETAILS))
        student = self._registered().student
        client = APIClient()
        client.force_authenticate(self.teacher.user)
        url = f"/api/v1/schools/{self.school.id}/students/{student.id}/?membership={self.teacher.id}"
        self.assertEqual(client.get(url).status_code, 403)
