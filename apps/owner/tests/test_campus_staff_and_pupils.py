"""Campus isolation for staff records and the other pupil screens (apps/owner/jobs/campus.py): someone the owner
limited to one campus sees and changes that campus's staff, registers, report cards, marks, parent messages and
fingerprints only. The owner, and anyone without such a limit, keep the whole school."""

import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.utils import timezone

from apps.academics.models import AcademicClass, AcademicSession, AcademicTerm
from apps.administration.staff_clock import DAY as CLOCK_DAY
from apps.assessments import visibility as assessment_visibility
from apps.assessments.services import ASSESSMENT_ENTITY
from apps.class_register.services import DAY_ENTITY, REGISTER_ENTITY
from apps.core.errors import Rejected
from apps.fingerprints import services as fingerprints
from apps.fingerprints.models import PersonKind
from apps.owner.jobs import campus
from apps.report_cards.models import ReportCard
from apps.report_cards.services import REPORT_CARD_ENTITY
from apps.report_cards.visibility import report_card_visible_payload
from apps.schoollife.messaging.parent_messages import PARENT_MESSAGE, PARENT_MESSAGE_RECEIPT
from apps.staff.constants import DIRECTORY, PROFILE, PROPOSAL
from apps.sync import registry
from apps.sync.models import SyncRecord
from apps.sync.registry import MutationContext

from .campus_fixtures import C_N, C_S, C_X, NORTH, NORTH_CLASS, SOUTH, SOUTH_CLASS, UNPLACED_CLASS, CampusTestCase


def _staff(staff_id, campus_id=None, **changes):
    payload = {"id": staff_id, "name": f"Teacher {staff_id}", "role": "Teacher", "section": "Secondary",
               "fileStatus": "Complete", **changes}
    if campus_id is not None:
        payload["campusId"] = campus_id
    return payload


def _proposal(n, **changes):
    return {
        "name": f"New Person {n}", "roleTitle": "Mathematics Teacher", "systemRole": "teacher", "workArea": "Secondary",
        "email": f"new{n}@school.ng", "phone": f"0803555{n:04d}", "nin": f"{n:011d}", **changes,
    }


class CampusStaffTests(CampusTestCase):
    def setUp(self):
        super().setUp()
        for staff_id, campus_id in (("STAFF-N", NORTH), ("STAFF-S", SOUTH), ("STAFF-X", None)):
            self.assertAccepted(self.push(staff_id, _staff(staff_id, campus_id), entity_type=DIRECTORY))

    def test_the_pull_says_which_campus_so_the_device_can_start_afresh(self):
        def campus_of(member):
            self.client.force_authenticate(member.user)
            response = self.client.get(
                "/api/v1/sync/pull/", {"school": str(self.school.id), "membership": str(member.id), "since": 0}
            )
            self.assertEqual(response.status_code, 200, response.json())
            return response.json()["campus"]

        self.assertEqual(campus_of(self.admin), NORTH)
        self.assertIsNone(campus_of(self.office))
        self.assertIsNone(campus_of(self.owner))

    def test_a_campus_administrator_is_sent_only_their_campus_staff(self):
        self.assertEqual(self.pulled(self.admin, DIRECTORY), {"STAFF-N"})
        self.assertEqual(self.pulled(self.office, DIRECTORY), {"STAFF-N", "STAFF-S", "STAFF-X"})
        self.assertEqual(self.pulled(self.owner, DIRECTORY), {"STAFF-N", "STAFF-S", "STAFF-X"})

    def test_only_the_owner_moves_staff_and_only_to_a_real_campus(self):
        north = self.stored("STAFF-N", DIRECTORY)
        self.assertRejected(
            self.push("STAFF-N", _staff("STAFF-N", SOUTH), operation="update", who=self.office,
                      base_version=north.version, entity_type=DIRECTORY),
            "not change who they are",
        )
        south = self.stored("STAFF-S", DIRECTORY)
        self.assertRejected(
            self.push("STAFF-S", _staff("STAFF-S", SOUTH, fileStatus="Missing document"), operation="update",
                      who=self.admin, base_version=south.version, entity_type=DIRECTORY),
            "one campus",
        )
        unplaced = self.stored("STAFF-X", DIRECTORY)
        self.assertRejected(
            self.push("STAFF-X", _staff("STAFF-X", "CAMPUS-NOWHERE"), operation="update",
                      base_version=unplaced.version, entity_type=DIRECTORY),
            "real campus",
        )
        self.assertAccepted(
            self.push("STAFF-X", _staff("STAFF-X", NORTH), operation="update",
                      base_version=unplaced.version, entity_type=DIRECTORY)
        )
        self.assertEqual(self.pulled(self.admin, DIRECTORY), {"STAFF-N", "STAFF-X"})

    def test_an_app_from_before_campuses_keeps_the_campus_a_record_has(self):
        north = self.stored("STAFF-N", DIRECTORY)
        self.assertAccepted(
            self.push("STAFF-N", _staff("STAFF-N", fileStatus="Missing document"), operation="update",
                      who=self.admin, base_version=north.version, entity_type=DIRECTORY)
        )
        self.assertEqual(self.stored("STAFF-N", DIRECTORY).payload["campusId"], NORTH)

    def test_a_campus_proposer_proposes_for_their_campus_and_approvers_see_their_campus_only(self):
        self.assertAccepted(self.push("PROP-1", _proposal(1), who=self.admin, entity_type=PROPOSAL))
        self.assertEqual(self.stored("PROP-1", PROPOSAL).payload["campusId"], NORTH)
        self.assertRejected(
            self.push("PROP-2", _proposal(2, campusId=SOUTH), who=self.admin, entity_type=PROPOSAL), "one campus"
        )
        self.assertAccepted(self.push("PROP-3", _proposal(3, campusId=SOUTH), who=self.office, entity_type=PROPOSAL))

        principal = self.members["principal"]
        self.limit(principal, SOUTH, entity_id="JOB-P")
        self.assertEqual(self.pulled(principal, PROPOSAL), {"PROP-3"})
        self.assertEqual(self.pulled(self.owner, PROPOSAL), {"PROP-1", "PROP-3"})

        self.client.force_authenticate(principal.user)
        refused = self.client.post(f"/api/v1/staff/schools/{self.school.id}/proposals/PROP-1/approve/", {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.json())
        self.assertIn("one campus", refused.json()["message"])
        self.assertEqual(self.stored("PROP-1", PROPOSAL).payload["status"], "pending")

        self.client.force_authenticate(self.owner.user)
        approved = self.client.post(f"/api/v1/staff/schools/{self.school.id}/proposals/PROP-1/approve/", {}, format="json")
        self.assertEqual(approved.status_code, 200, approved.json())
        staff_id = self.stored("PROP-1", PROPOSAL).payload["createdStaffId"]
        self.assertEqual(self.stored(staff_id, DIRECTORY).payload["campusId"], NORTH)

    def test_staff_files_and_clock_days_follow_the_staff_members_campus(self):
        teacher = self.members["teacher"]
        for staff_id, member in (("STAFF-S", teacher), ("STAFF-N", self.members["staff"])):
            SyncRecord.objects.create(
                school=self.school, entity_type=PROFILE, entity_id=staff_id,
                payload={"staffId": staff_id, "linkedMembershipId": str(member.id)},
            )
        profiles = registry.get(PROFILE)
        admin = self.fresh(self.admin)
        self.assertIsNone(profiles.visible(admin, {"staffId": "STAFF-S"}))
        self.assertIsNotNone(profiles.visible(admin, {"staffId": "STAFF-N", "payment": {}}))
        self.assertIsNotNone(profiles.visible(self.fresh(self.office), {"staffId": "STAFF-S", "payment": {}}))
        self.assertIsNotNone(profiles.visible(admin, {"staffId": "STAFF-S", "linkedMembershipId": str(self.admin.id)}))

        clock = registry.get(CLOCK_DAY)
        self.assertIsNone(clock.visible(admin, {"membershipId": str(teacher.id)}))
        self.assertIsNotNone(clock.visible(admin, {"membershipId": str(self.members["staff"].id)}))
        self.assertIsNotNone(clock.visible(admin, {"membershipId": str(self.admin.id)}))
        self.assertIsNotNone(clock.visible(self.fresh(self.office), {"membershipId": str(teacher.id)}))


class CampusFromSectionsTests(CampusTestCase):
    """The owner places sections on campuses; a class or staff member with no campus of its own follows them."""

    def section(self, section_id, name, stage, campus_id):
        SyncRecord.objects.update_or_create(
            school=self.school, entity_type="academic_section", entity_id=section_id,
            defaults={"payload": {"id": section_id, "name": name, "stage": stage, "campusId": campus_id}},
        )

    def layout_of(self, member):
        self.client.force_authenticate(member.user)
        response = self.client.get("/api/v1/sync/pull/", {"school": str(self.school.id), "membership": str(member.id), "since": 0})
        self.assertEqual(response.status_code, 200, response.json())
        return response.json()["campusLayout"]

    def test_a_class_with_no_campus_follows_its_stages_section(self):
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N})
        self.section("SEC-1", "Secondary School", "Secondary", NORTH)
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N, C_X})
        self.assertEqual(campus.class_campus(self.fresh(self.office), UNPLACED_CLASS), NORTH)
        # A class's own campus still wins.
        self.assertEqual(campus.class_campus(self.fresh(self.office), SOUTH_CLASS), SOUTH)

        # Secondary split between two campuses: a class with no campus of its own is on neither.
        self.section("SEC-2", "Secondary Annex", "Secondary", SOUTH)
        self.assertEqual(self.pulled(self.admin, "academic_class"), {C_N})

    def test_a_campus_administrator_may_change_a_class_on_their_campus_through_its_section(self):
        self.section("SEC-1", "Secondary School", "Secondary", NORTH)
        unplaced = self.stored(C_X, "academic_class")
        payload = {**unplaced.payload, "stream": "Gold"}
        self.assertAccepted(self.push(C_X, payload, operation="update", who=self.admin,
                                      base_version=unplaced.version, entity_type="academic_class"))
        self.assertEqual(self.stored(C_X, "academic_class").payload["campusId"], NORTH)

    def test_a_staff_member_with_no_campus_follows_the_section_they_work_in(self):
        self.assertAccepted(self.push("STAFF-1", _staff("STAFF-1", section="Primary School"), entity_type=DIRECTORY))
        self.assertEqual(self.pulled(self.admin, DIRECTORY), set())
        self.section("SEC-P", "Primary School", "Primary", NORTH)
        self.assertEqual(self.pulled(self.admin, DIRECTORY), {"STAFF-1"})
        self.assertTrue(campus.sees_staff(self.fresh(self.admin), "STAFF-1"))

    def test_a_staff_member_may_name_their_section_by_its_stage(self):
        # The staff form's "Section or work area" is typed freely: "Primary" means the Primary School section.
        self.assertAccepted(self.push("STAFF-1", _staff("STAFF-1", section="primary"), entity_type=DIRECTORY))
        self.section("SEC-P", "Primary School", "Primary", NORTH)
        self.assertEqual(self.pulled(self.admin, DIRECTORY), {"STAFF-1"})
        # Primary split between two campuses: "Primary" could mean either, so it is on neither.
        self.section("SEC-P2", "Primary Annex", "Primary", SOUTH)
        self.assertEqual(self.pulled(self.admin, DIRECTORY), set())
        # Naming the section itself still places them.
        self.assertAccepted(self.push("STAFF-2", _staff("STAFF-2", section="Primary School"), entity_type=DIRECTORY))
        self.assertEqual(self.pulled(self.admin, DIRECTORY), {"STAFF-2"})

    def test_the_pull_layout_changes_when_the_owner_moves_a_section_and_is_none_for_the_whole_school(self):
        self.assertIsNone(self.layout_of(self.office))
        before = self.layout_of(self.admin)
        self.assertEqual(before, self.layout_of(self.admin))
        self.section("SEC-1", "Secondary School", "Secondary", NORTH)
        after = self.layout_of(self.admin)
        self.assertNotEqual(before, after)
        self.assertAccepted(self.push("STAFF-2", _staff("STAFF-2", SOUTH), entity_type=DIRECTORY))
        self.assertNotEqual(after, self.layout_of(self.admin))


class CampusPupilScreenTests(CampusTestCase):
    def setUp(self):
        super().setUp()
        self.assertAccepted(self.register("REG-N-1", NORTH_CLASS))
        self.assertAccepted(self.register("REG-S-2", SOUTH_CLASS))
        self.north, self.south = self.student("REG-N-1"), self.student("REG-S-2")
        self.principal = self.members["principal"]
        self.limit(self.principal, NORTH, entity_id="JOB-P")

    def test_class_registers_and_pupil_days_follow_the_class(self):
        for entity_type in (REGISTER_ENTITY, DAY_ENTITY):
            handler = registry.get(entity_type)
            principal = self.fresh(self.principal)
            self.assertIsNotNone(handler.visible(principal, {"className": NORTH_CLASS, "studentId": self.north.student_code}))
            self.assertIsNone(handler.visible(principal, {"className": SOUTH_CLASS, "studentId": self.south.student_code}))
            self.assertIsNotNone(handler.visible(self.fresh(self.office), {"className": SOUTH_CLASS}))

    def test_report_cards_follow_the_class(self):
        today = timezone.localdate()
        session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027", starts_on=today - timedelta(days=30), ends_on=today + timedelta(days=300),
        )
        term = AcademicTerm.objects.create(
            session=session, code="t1", name="Term 1", sequence=1, starts_on=today - timedelta(days=10), ends_on=today + timedelta(days=50),
        )
        card = ReportCard.objects.create(
            school=self.school, external_id="RC-S", student=self.south, term=term, academic_class=AcademicClass.objects.get(id=C_S),
        )
        self.assertIsNone(report_card_visible_payload(self.fresh(self.admin), {"id": card.external_id}))
        self.assertIsNotNone(report_card_visible_payload(self.fresh(self.office), {"id": card.external_id}))
        self.assertIsNotNone(report_card_visible_payload(self.fresh(self.owner), {"id": card.external_id}))

        handler = registry.get(REPORT_CARD_ENTITY)
        context = MutationContext(
            membership=self.fresh(self.admin), operation="update", entity_type=REPORT_CARD_ENTITY, entity_id="RC-S",
            payload={"id": "RC-S"}, existing={"id": "RC-S"}, now=timezone.now().isoformat(),
        )
        with self.assertRaisesMessage(Rejected, "one campus"):
            handler.clean(context)

    def test_marks_follow_the_class(self):
        south_class = AcademicClass.objects.get(id=C_S)
        item = SimpleNamespace(class_subject=SimpleNamespace(academic_class=south_class))
        with mock.patch.object(assessment_visibility, "_assessment_from_payload", return_value=item):
            self.assertIsNone(assessment_visibility.assessment_visible_payload(self.fresh(self.admin), {"id": "A-1"}))
            self.assertIsNotNone(assessment_visibility.assessment_visible_payload(self.fresh(self.office), {"id": "A-1"}))

        handler = registry.get(ASSESSMENT_ENTITY)
        context = MutationContext(
            membership=self.fresh(self.admin), operation="create", entity_type=ASSESSMENT_ENTITY, entity_id="A-1",
            payload={"classSubjectId": str(uuid.uuid4())}, existing=None, now=timezone.now().isoformat(),
        )
        handler._require_campus(context, "A-1", context.payload)  # no such class subject: the usual checks decide
        with mock.patch("apps.academics.models.ClassSubject.objects") as subjects:
            subjects.select_related.return_value.filter.return_value.first.return_value = item.class_subject
            with self.assertRaisesMessage(Rejected, "one campus"):
                handler._require_campus(context, "A-1", context.payload)

    def test_parent_messages_reach_only_the_campus_families(self):
        north_thread, south_thread = f"channel-{self.north.student_code}", f"channel-{self.south.student_code}"
        messages = registry.get(PARENT_MESSAGE)
        principal = self.fresh(self.principal)
        self.assertIsNotNone(messages.visible(principal, {"threadId": north_thread}))
        self.assertIsNone(messages.visible(principal, {"threadId": south_thread}))
        self.assertIsNotNone(messages.visible(self.fresh(self.office), {"threadId": south_thread}))
        refused = self.push("MSG-1", {"id": "MSG-1", "threadId": south_thread, "body": "Hello"}, who=self.principal,
                            entity_type=PARENT_MESSAGE)
        self.assertRejected(refused, "not a conversation you are part of")
        self.assertAccepted(self.push("MSG-2", {"id": "MSG-2", "threadId": north_thread, "body": "Hello"},
                                      who=self.principal, entity_type=PARENT_MESSAGE))

        receipts = registry.get(PARENT_MESSAGE_RECEIPT)
        self.assertIsNone(receipts.visible(principal, {"membershipId": str(self.office.id), "threadId": south_thread}))
        self.assertIsNotNone(receipts.visible(principal, {"membershipId": str(self.office.id), "threadId": north_thread}))
        self.assertIsNotNone(receipts.visible(principal, {"membershipId": str(self.principal.id), "threadId": south_thread}))

    def test_fingerprints_follow_the_pupils_and_staff_campus(self):
        teacher, worker = self.members["teacher"], self.members["staff"]
        for staff_id, campus_id, member in (("STAFF-S", SOUTH, teacher), ("STAFF-N", NORTH, worker)):
            SyncRecord.objects.create(school=self.school, entity_type=DIRECTORY, entity_id=staff_id,
                                      payload=_staff(staff_id, campus_id))
            SyncRecord.objects.create(school=self.school, entity_type=PROFILE, entity_id=staff_id,
                                      payload={"staffId": staff_id, "linkedMembershipId": str(member.id)})
        admin = self.fresh(self.admin)
        self.assertTrue(fingerprints.on_campus(admin, PersonKind.STUDENT, self.north.student_code))
        self.assertFalse(fingerprints.on_campus(admin, PersonKind.STUDENT, self.south.student_code))
        self.assertTrue(fingerprints.on_campus(admin, PersonKind.STAFF, str(worker.id)))
        self.assertFalse(fingerprints.on_campus(admin, PersonKind.STAFF, str(teacher.id)))
        with self.assertRaisesMessage(Rejected, "one campus"):
            fingerprints.require_on_campus(admin, PersonKind.STUDENT, self.south.student_code)

        self.assertFalse(fingerprints.may_see_person(admin, {"kind": PersonKind.STUDENT, "personId": self.south.student_code}))
        self.assertTrue(fingerprints.may_see_person(admin, {"kind": PersonKind.STUDENT, "personId": self.north.student_code}))
        self.assertTrue(fingerprints.may_see_person(admin, {"kind": PersonKind.STAFF, "personId": str(self.admin.id)}))

        listed = fingerprints.candidates(self.school.id, admin)
        self.assertEqual({p["id"] for p in listed["students"]}, {self.north.student_code})
        self.assertIn(str(worker.id), {p["id"] for p in listed["staff"]})
        self.assertNotIn(str(teacher.id), {p["id"] for p in listed["staff"]})
        everyone = fingerprints.candidates(self.school.id, self.fresh(self.office))
        self.assertEqual({p["id"] for p in everyone["students"]}, {self.north.student_code, self.south.student_code})
