"""Campus isolation (apps/owner/jobs/campus.py): someone the owner limits to one campus, through a job
assignment, is sent only that campus's classes and the pupils, applications and attendance that name
them, and cannot change another campus's. Everyone else - the owner, and anyone without such an
assignment - keeps the whole school, exactly as before."""

from apps.owner.jobs import campus
from apps.students import passport
from apps.students.handlers import ADMISSION_ENTITY, LIFECYCLE_ENTITY
from apps.sync import registry
from apps.sync.models import SyncRecord

from .campus_fixtures import (
    C_N, C_N2, C_S, C_S2, C_X, NORTH, NORTH_CLASS, SOUTH, SOUTH_CLASS, UNPLACED_CLASS,
    CampusTestCase, _arrival, _class, _registration,
)


class CampusIsolationTests(CampusTestCase):
    # Classes

    def test_a_campus_administrator_is_sent_only_their_campus_classes(self):
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N})
        self.assertEqual(self.pulled(self.office, "academic_class"), {C_N, C_S, C_X})
        self.assertEqual(self.pulled(self.owner, "academic_class"), {C_N, C_S, C_X})

    def test_a_class_a_campus_administrator_creates_goes_on_their_campus(self):
        self.assertAccepted(self.push(C_N2, _class(C_N2, "JSS 2A"), who=self.admin, entity_type="academic_class"))
        self.assertEqual(self.stored(C_N2, "academic_class").payload["campusId"], NORTH)
        self.assertEqual(campus.class_campus(self.fresh(self.office), "jss 2a"), NORTH)

    def test_a_campus_administrator_cannot_touch_another_campus_class_or_move_one_away(self):
        south = self.stored(C_S, "academic_class")
        self.assertRejected(
            self.push(C_S, _class(C_S, SOUTH_CLASS, SOUTH, stream="Gold"), operation="update",
                      who=self.admin, base_version=south.version, entity_type="academic_class"),
            "one campus",
        )
        unplaced = self.stored(C_X, "academic_class")
        self.assertRejected(
            self.push(C_X, _class(C_X, UNPLACED_CLASS, NORTH), operation="update",
                      who=self.admin, base_version=unplaced.version, entity_type="academic_class"),
            "one campus",
        )
        self.assertRejected(
            self.push(C_S2, _class(C_S2, "JSS 2B", SOUTH), who=self.admin, entity_type="academic_class"),
            "one campus",
        )
        north = self.stored(C_N, "academic_class")
        self.assertRejected(
            self.push(C_N, _class(C_N, NORTH_CLASS, SOUTH), operation="update",
                      who=self.admin, base_version=north.version, entity_type="academic_class"),
            "one campus",
        )
        self.assertAccepted(
            self.push(C_N, _class(C_N, NORTH_CLASS, NORTH, stream="Gold"), operation="update",
                      who=self.admin, base_version=north.version, entity_type="academic_class")
        )

    def test_the_whole_school_office_places_any_class_on_any_campus(self):
        unplaced = self.stored(C_X, "academic_class")
        self.assertAccepted(
            self.push(C_X, _class(C_X, UNPLACED_CLASS, SOUTH), operation="update",
                      who=self.office, base_version=unplaced.version, entity_type="academic_class")
        )
        self.assertEqual(campus.class_campus(self.fresh(self.office), UNPLACED_CLASS), SOUTH)

    # Pupils

    def test_a_campus_administrator_is_sent_and_changes_only_their_campus_pupils(self):
        self.assertAccepted(self.register("REG-N-1", NORTH_CLASS))
        self.assertAccepted(self.register("REG-S-2", SOUTH_CLASS))
        self.assertAccepted(self.register("REG-X-3", UNPLACED_CLASS))

        self.assertEqual(self.pulled(self.admin, "student_registration"), {"REG-N-1"})
        self.assertEqual(self.pulled(self.office, "student_registration"), {"REG-N-1", "REG-S-2", "REG-X-3"})
        self.assertEqual(self.pulled(self.owner, "student_registration"), {"REG-N-1", "REG-S-2", "REG-X-3"})

        self.assertRejected(self.register("REG-S-4", SOUTH_CLASS, who=self.admin), "one campus")
        south = self.stored("REG-S-2", "student_registration")
        self.assertRejected(
            self.push("REG-S-2", _registration("REG-S-2", NORTH_CLASS), operation="update", who=self.admin,
                      base_version=south.version, entity_type="student_registration"),
            "one campus",
        )
        north = self.stored("REG-N-1", "student_registration")
        self.assertRejected(
            self.push("REG-N-1", _registration("REG-N-1", SOUTH_CLASS), operation="update", who=self.admin,
                      base_version=north.version, entity_type="student_registration"),
            "one campus",
        )
        self.assertAccepted(self.register("REG-N-5", NORTH_CLASS, who=self.admin))

    def test_the_pupil_screens_and_passport_photograph_follow_the_campus(self):
        self.assertAccepted(self.register("REG-N-1", NORTH_CLASS))
        self.assertAccepted(self.register("REG-S-2", SOUTH_CLASS))
        north, south = self.student("REG-N-1"), self.student("REG-S-2")
        base = f"/api/v1/schools/{self.school.id}/students/"

        self.client.force_authenticate(self.admin.user)
        listed = self.client.get(f"{base}?membership={self.admin.id}")
        self.assertEqual(listed.status_code, 200, listed.json())
        self.assertEqual({s["id"] for s in listed.json()["students"]}, {str(north.id)})
        self.assertEqual(self.client.get(f"{base}{north.id}/?membership={self.admin.id}").status_code, 200)
        self.assertEqual(self.client.get(f"{base}{south.id}/?membership={self.admin.id}").status_code, 403)

        self.client.force_authenticate(self.office.user)
        listed = self.client.get(f"{base}?membership={self.office.id}")
        self.assertEqual({s["id"] for s in listed.json()["students"]}, {str(north.id), str(south.id)})
        self.assertEqual(self.client.get(f"{base}{south.id}/?membership={self.office.id}").status_code, 200)

        self.assertTrue(passport.may_see(self.fresh(self.admin), north))
        self.assertFalse(passport.may_see(self.fresh(self.admin), south))
        self.assertTrue(passport.may_see(self.fresh(self.office), south))
        self.assertTrue(passport.may_see(self.fresh(self.owner), south))

    def test_admissions_and_moves_follow_the_campus(self):
        applicant = registry.get(ADMISSION_ENTITY)
        admin = self.fresh(self.admin)
        self.assertIsNotNone(applicant.visible(admin, {"reference": "A1", "className": NORTH_CLASS}))
        self.assertIsNone(applicant.visible(admin, {"reference": "A2", "className": SOUTH_CLASS}))
        self.assertIsNotNone(applicant.visible(self.fresh(self.office), {"reference": "A2", "className": SOUTH_CLASS}))

        moves = registry.get(LIFECYCLE_ENTITY)
        # A move between campuses is seen from both ends; one wholly on another campus is not.
        self.assertIsNotNone(moves.visible(admin, {"id": "M1", "fromClass": SOUTH_CLASS, "toClass": NORTH_CLASS}))
        self.assertIsNotNone(moves.visible(admin, {"id": "M2", "fromClass": NORTH_CLASS, "toClass": SOUTH_CLASS}))
        self.assertIsNone(moves.visible(admin, {"id": "M3", "fromClass": SOUTH_CLASS, "toClass": SOUTH_CLASS}))

    # Attendance

    def test_a_campus_administrator_is_sent_and_records_only_their_campus_attendance(self):
        self.assertAccepted(self.push("E-N", _arrival("Amina Bello", NORTH_CLASS), who=self.office,
                                      entity_type="administrator_attendance_event"))
        self.assertAccepted(self.push("E-S", _arrival("Musa Sani", SOUTH_CLASS), who=self.office,
                                      entity_type="administrator_attendance_event"))

        self.assertEqual(self.pulled(self.admin, "administrator_attendance_event"), {"E-N"})
        self.assertEqual(self.pulled(self.office, "administrator_attendance_event"), {"E-N", "E-S"})
        self.assertEqual(self.pulled(self.owner, "administrator_attendance_event"), {"E-N", "E-S"})

        self.assertRejected(
            self.push("E-S2", _arrival("Musa Sani", SOUTH_CLASS), who=self.admin,
                      entity_type="administrator_attendance_event"),
            "one campus",
        )
        self.assertAccepted(self.push("E-N2", _arrival("Amina Bello", NORTH_CLASS), who=self.admin,
                                      entity_type="administrator_attendance_event"))

    # Nobody else changes

    def test_an_assignment_not_yet_active_or_for_the_whole_school_limits_nobody(self):
        self.limit(self.admin, NORTH, status="pendingActivation")
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N, C_S, C_X})
        self.limit(self.admin, None)
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N, C_S, C_X})

    def test_a_section_head_of_a_campus_section_is_limited_to_that_campus(self):
        SyncRecord.objects.create(
            school=self.school, entity_type="academic_section", entity_id="SEC-S",
            payload={"id": "SEC-S", "campusId": SOUTH, "stage": "Secondary"},
        )
        principal = self.members["principal"]
        SyncRecord.objects.create(
            school=self.school, entity_type="owner_job_assignment", entity_id="JOB-2",
            payload={"status": "active", "membershipId": str(principal.id), "role": "sectionHead",
                     "sectionId": "SEC-S", "duties": []},
        )
        # JSS 1C has no campus of its own; Secondary's only section is on South, so it is South's too.
        self.assertEqual(self.pulled(principal, "academic_class"), {C_S, C_X})
