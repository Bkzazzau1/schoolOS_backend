"""What the campus isolation tests share: a school with a North and a South campus, a class on each and one on
neither, the whole-school office, and the administrator the owner limited to the North campus."""

from django.contrib.auth import get_user_model

from apps.schools.models import Membership, Role
from apps.students.models import StudentRegistration
from apps.sync.models import SyncRecord
from apps.sync.pull import pull

from .helpers import PASSWORD, OwnerTestCase

User = get_user_model()

NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"
NORTH_CLASS, SOUTH_CLASS, UNPLACED_CLASS = "JSS 1A", "JSS 1B", "JSS 1C"
# Class ids are UUIDs.
C_N, C_S, C_X = "0e5b1c2a-0000-4000-8000-00000000000a", "0e5b1c2a-0000-4000-8000-00000000000b", "0e5b1c2a-0000-4000-8000-00000000000c"
C_N2, C_S2 = "0e5b1c2a-0000-4000-8000-00000000002a", "0e5b1c2a-0000-4000-8000-00000000002b"


def _class(entity_id, name, campus_id=None, **changes):
    payload = {
        "id": entity_id, "code": name.replace(" ", ""), "name": name, "section": "Secondary",
        "levelOrder": 7, "isTerminal": False, "isActive": True, **changes,
    }
    if campus_id is not None:
        payload["campusId"] = campus_id
    return payload


def _registration(registration_id, proposed_class, status="Active", **changes):
    number = registration_id.rsplit("-", 1)[-1]
    return {
        "registrationId": registration_id,
        "firstName": "Amina", "surname": f"Bello{number}", "otherName": "",
        "dateOfBirth": "2013-05-04", "gender": "Female",
        "academicSection": "Secondary", "proposedClass": proposed_class,
        "previousSchool": "", "address": "4 Ahmadu Bello Way",
        "admissionNumber": f"BG/2026/{number}", "studentId": f"BG-STU-{number}",
        "status": status,
        "primaryGuardian": "Sani Bello", "relationship": "Father",
        "guardianPhone": "08039998877", "guardianEmail": "",
        "familyAccount": "", "siblingLink": "",
        "birthCertificateStatus": "", "previousSchoolRecordStatus": "",
        "guardianIdentificationStatus": "", "financeSetupStatus": "", "transportMealStatus": "",
        "sourceApplicantReference": "",
        **changes,
    }


def _arrival(student, class_name):
    return {
        "time": "07:41", "student": student, "date": "2026-12-23", "className": class_name,
        "method": "Register", "status": "Present",
    }


class CampusTestCase(OwnerTestCase):
    def setUp(self):
        super().setUp()
        for campus_id, name in ((NORTH, "North"), (SOUTH, "South")):
            SyncRecord.objects.create(
                school=self.school, entity_type="campus", entity_id=campus_id,
                payload={"id": campus_id, "name": name},
            )
        # The school office, who looks after every campus.
        self.office = Membership.objects.create(
            user=User.objects.create_user("office@school.ng", PASSWORD), school=self.school, role=Role.ADMINISTRATOR
        )
        for payload in (
            _class(C_N, NORTH_CLASS, NORTH),
            _class(C_S, SOUTH_CLASS, SOUTH),
            _class(C_X, UNPLACED_CLASS),
        ):
            self.assertAccepted(self.push(payload["id"], payload, who=self.office, entity_type="academic_class"))
        # The administrator the owner limited to the North campus.
        self.admin = self.members["administrator"]
        self.limit(self.admin, NORTH)

    def limit(self, membership, campus_id, *, entity_id="JOB-1", status="active"):
        SyncRecord.objects.update_or_create(
            school=self.school, entity_type="owner_job_assignment", entity_id=entity_id,
            defaults={"payload": {
                "status": status, "membershipId": str(membership.id), "duties": ["administration.students"],
                "campusId": campus_id, "scope": "campus",
            }},
        )

    def fresh(self, membership):
        """The membership as a new request sees it (the campus is remembered for one request only)."""
        return Membership.objects.select_related("school", "user").get(id=membership.id)

    def pulled(self, membership, entity_type):
        records = pull(self.fresh(membership), 0, 500).records
        return {r["entityId"] for r in records if r["entityType"] == entity_type and r.get("payload") is not None}

    def register(self, registration_id, class_name, who=None, status="Active"):
        return self.push(
            registration_id, _registration(registration_id, class_name, status=status),
            who=who or self.office, entity_type="student_registration",
        )

    def student(self, registration_id):
        return StudentRegistration.objects.select_related("student").get(
            school=self.school, registration_id=registration_id
        ).student
