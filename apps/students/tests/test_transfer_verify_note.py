import uuid
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from apps.schools.models import Membership, School
from apps.students.handlers import StudentRegistrationHandler
from apps.sync.models import SyncRecord
from apps.sync.services import ACCEPTED, apply_mutation


def _registration(note=None, **changes):
    payload = {
        "registrationId": "REG-TV-1",
        "firstName": "Sample", "surname": "Newcomer", "otherName": "",
        "dateOfBirth": "2015-03-04", "gender": "Female",
        "academicSection": "Primary", "proposedClass": "Primary 1",
        "previousSchool": "Another School", "address": "",
        "admissionNumber": "PRA/2026/090", "studentId": "PRA-STU-090",
        "status": "Admission in progress",
        "primaryGuardian": "Sample Guardian", "relationship": "Father",
        "guardianPhone": "08031234567", "guardianEmail": "",
        "familyAccount": "", "siblingLink": "",
        "birthCertificateStatus": "", "previousSchoolRecordStatus": "",
        "guardianIdentificationStatus": "", "financeSetupStatus": "", "transportMealStatus": "",
        "sourceApplicantReference": "",
        **changes,
    }
    if note is not None:
        payload["transferVerifyOverride"] = note
    return payload


class TransferVerifyNoteTests(TestCase):
    """Registering a student after TransferVerify showed a possible match
    leaves a permanent, server-stamped note on that student's registration."""

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        call_command("seed_play_review", stdout=StringIO())
        cls.school = School.objects.get(name="Play Review Academy")
        cls.admin = Membership.objects.select_related("user").get(school=cls.school, role="administrator")
        cls.principal = Membership.objects.get(school=cls.school, role="principal")

    def _send(self, payload):
        record = SyncRecord.objects.filter(
            school=self.school, entity_type="student_registration", entity_id="REG-TV-1"
        ).first()
        mutation = {
            "id": str(uuid.uuid4()), "tenantId": self.school.id, "membershipId": self.admin.id,
            "entityType": "student_registration", "entityId": "REG-TV-1",
            "operation": "create" if record is None else "update", "payload": payload,
        }
        if record is not None:
            mutation["baseVersion"] = record.version
        return apply_mutation(self.admin.user, mutation)

    def _stored(self):
        return SyncRecord.objects.get(
            school=self.school, entity_type="student_registration", entity_id="REG-TV-1"
        ).payload

    def test_the_override_is_stamped_by_the_server_not_the_device(self):
        outcome = self._send(_registration({
            "kind": "match_overridden", "schools": ["Greenwood Academy"], "alertIds": ["alert-1"],
            "byName": "Somebody Else", "byMembershipId": "made-up", "at": "2001-01-01T00:00:00Z",
        }))
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        note = self._stored()["transferVerifyOverride"]
        self.assertEqual(note["kind"], "match_overridden")
        self.assertEqual(note["schools"], ["Greenwood Academy"])
        self.assertEqual(note["alertIds"], ["alert-1"])
        self.assertEqual(note["byMembershipId"], str(self.admin.id))
        self.assertNotEqual(note["byName"], "Somebody Else")
        self.assertFalse(note["at"].startswith("2001"))

    def test_a_later_edit_can_neither_change_nor_remove_it(self):
        self._send(_registration({"kind": "match_overridden", "schools": ["Greenwood Academy"]}))
        first = self._stored()["transferVerifyOverride"]

        self.assertEqual(self._send(_registration(address="2 New Road")).disposition, ACCEPTED)
        self.assertEqual(self._stored()["transferVerifyOverride"], first)

        rewritten = self._send(_registration({"kind": "check_unavailable"}, address="3 New Road"))
        self.assertEqual(rewritten.disposition, ACCEPTED)
        self.assertEqual(self._stored()["transferVerifyOverride"], first)

    def test_a_match_override_must_name_the_school_and_an_unknown_kind_is_refused(self):
        self.assertNotEqual(self._send(_registration({"kind": "match_overridden", "schools": []})).disposition, ACCEPTED)
        self.assertNotEqual(self._send(_registration({"kind": "all_clear"})).disposition, ACCEPTED)

    def test_a_check_that_could_not_run_is_recorded_too(self):
        self.assertEqual(self._send(_registration({"kind": "check_unavailable", "schools": ["x"]})).disposition, ACCEPTED)
        note = self._stored()["transferVerifyOverride"]
        self.assertEqual((note["kind"], note["schools"]), ("check_unavailable", []))

    def test_an_ordinary_registration_carries_no_note(self):
        self.assertEqual(self._send(_registration()).disposition, ACCEPTED)
        self.assertNotIn("transferVerifyOverride", self._stored())

    def test_the_office_and_owner_see_it_and_the_principal_does_not(self):
        self._send(_registration({"kind": "match_overridden", "schools": ["Greenwood Academy"]}))
        handler = StudentRegistrationHandler()
        stored = self._stored()
        self.assertIn("transferVerifyOverride", handler.visible(self.admin, stored))
        seen = handler.visible(self.principal, stored)
        self.assertNotIn("transferVerifyOverride", seen)
        self.assertEqual(seen["firstName"], "Sample")
