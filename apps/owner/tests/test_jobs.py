from apps.sync.models import SyncRecord

from .helpers import OwnerTestCase


def job(**extra):
    payload = {
        "name": "Mrs. Hauwa Sule", "email": "", "title": "Head of Primary",
        "recipientType": "registered", "registeredStaffId": "STAFF-021",
        "role": "sectionHead", "sectionId": "SEC-PRIMARY", "sectionName": "Primary School",
        "duties": ["academics.teaching", "administration.students"],
        "status": "pendingActivation",
    }
    payload.update(extra)
    return payload


class JobAssignmentTests(OwnerTestCase):
    entity_type = "owner_job_assignment"

    def test_the_owner_assigns_a_job_and_the_server_fills_in_the_rest(self):
        self.assertAccepted(self.push("J1", job(scope="school", assignedByMembershipId="someone-else")))
        stored = self.stored("J1").payload
        self.assertEqual(stored["scope"], "section")  # worked out, not taken from the app
        self.assertEqual(stored["assignedByMembershipId"], str(self.owner.id))
        self.assertEqual(stored["duties"], ["academics.teaching", "administration.students"])
        self.assertIsNone(stored["membershipId"])
        self.assertEqual(stored["status"], "pendingActivation")

    def test_nobody_but_the_owner_may_assign_jobs(self):
        for role, member in self.members.items():
            if role != "proprietor":
                self.assertRejected(self.push("J1", job(), who=member), "role")
        self.assertEqual(SyncRecord.objects.count(), 0)

    def test_a_whole_school_job_has_no_section(self):
        self.assertAccepted(self.push("J1", job(role="finance", sectionId="", sectionName="", duties=["finance.fees"])))
        stored = self.stored("J1").payload
        self.assertEqual((stored["scope"], stored["sectionId"], stored["sectionName"]), ("school", None, None))

    def test_a_head_of_section_needs_a_section(self):
        self.assertRejected(self.push("J1", job(sectionId="")), "sectionId")

    def test_registered_and_unregistered_people(self):
        # Registered: the staff record identifies them, an email is optional.
        self.assertAccepted(self.push("J1", job()))
        self.assertRejected(self.push("J2", job(registeredStaffId="")), "registeredStaffId")
        # Unregistered: an email is how they are reached, and they have no staff record.
        unregistered = job(recipientType="unregistered", registeredStaffId="", email="Bala@School.NG")
        self.assertAccepted(self.push("J3", unregistered))
        self.assertEqual(self.stored("J3").payload["email"], "bala@school.ng")
        self.assertRejected(self.push("J4", job(recipientType="unregistered", registeredStaffId="", email="")), "email")
        self.assertRejected(self.push("J5", job(recipientType="unregistered", email="bala@school.ng")), "staff record")
        self.assertRejected(self.push("J6", job(email="not-an-email")), "email")
        self.assertRejected(self.push("J7", job(recipientType="alien")), "recipientType")

    def test_unknown_roles_and_duties_are_refused(self):
        self.assertRejected(self.push("J1", job(role="emperor")), "role")
        self.assertRejected(self.push("J1", job(duties=["finance.fees", "root.everything"])), "root.everything")
        self.assertRejected(self.push("J1", job(duties=[])), "at least")
        self.assertRejected(self.push("J1", job(title=" ")), "title")
        self.assertRejected(self.push("J1", job(name="")), "name")

    def test_every_duty_and_role_the_app_offers_is_accepted(self):
        from apps.owner.jobs.constants import DUTIES, JOB_ROLES

        self.assertEqual(len(DUTIES), 35)
        every_duty = sorted(DUTIES)
        for i, role in enumerate(sorted(JOB_ROLES - {"sectionHead"})):
            self.assertAccepted(self.push(f"J{i}", job(role=role, sectionId="", duties=every_duty)))

    def test_the_app_cannot_activate_an_assignment_or_link_an_account(self):
        self.assertRejected(self.push("J1", job(status="active")), "activating")
        someone = str(self.members["teacher"].id)
        self.assertAccepted(self.push("J1", job(membershipId=someone)))
        self.assertIsNone(self.stored("J1").payload["membershipId"])

    def test_an_active_assignment_stays_linked_when_edited_or_revoked(self):
        teacher = self.members["teacher"]
        self.push("J1", job())
        record = self.stored("J1")
        record.payload = {**record.payload, "status": "active", "membershipId": str(teacher.id)}
        record.save()
        self.assertAccepted(self.push("J1", job(status="active", title="Head of Primary (acting)"), operation="update"))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("active", str(teacher.id)))
        self.assertAccepted(self.push("J1", job(status="revoked"), operation="update"))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("revoked", str(teacher.id)))
        self.assertEqual(stored["revokedByMembershipId"], str(self.owner.id))

    def test_a_job_cannot_be_deleted_only_revoked(self):
        self.push("J1", job())
        self.assertRejected(self.push("J1", operation="delete"), "deleted")

    def test_a_job_can_be_scoped_to_a_real_campus(self):
        self.assertAccepted(self.push("CAMPUS-1", {"id": "CAMPUS-1", "name": "Kaduna Campus"}, entity_type="campus"))
        self.assertAccepted(self.push("J1", job(role="administrator", sectionId="", duties=["administration.students"], campusId="CAMPUS-1")))
        stored = self.stored("J1").payload
        self.assertEqual((stored["campusId"], stored["scope"]), ("CAMPUS-1", "campus"))

    def test_a_job_cannot_be_scoped_to_a_campus_that_is_not_real(self):
        self.assertRejected(self.push("J1", job(role="administrator", sectionId="", duties=["administration.students"], campusId="ghost")), "real campus")

    def test_a_job_with_no_campus_or_section_is_whole_school(self):
        self.assertAccepted(self.push("J1", job(role="finance", sectionId="", sectionName="", duties=["finance.fees"])))
        self.assertEqual(self.stored("J1").payload["scope"], "school")


class JobForSomeoneAlreadySignedInTests(OwnerTestCase):
    """A job given to a staff member who already has a login takes effect at once (not when an invitation they
    accepted long ago is accepted again)."""

    entity_type = "owner_job_assignment"

    def setUp(self):
        super().setUp()
        from apps.invitations.models import StaffLink

        self.teacher = self.members["teacher"]
        StaffLink.objects.create(school=self.school, staff_id="STAFF-021", membership=self.teacher)
        SyncRecord.objects.create(school=self.school, entity_type="campus", entity_id="NORTH",
                                  payload={"id": "NORTH", "name": "North Campus"})

    def test_it_is_active_at_once_and_tied_to_their_login(self):
        self.assertAccepted(self.push("J1", job()))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("active", str(self.teacher.id)))

    def test_a_campus_job_limits_them_at_once(self):
        from apps.owner.jobs import campus
        from apps.schools.models import Membership

        self.assertAccepted(self.push("J1", job(role="custom", sectionId="", campusId="NORTH")))
        self.assertEqual(campus.scope(Membership.objects.get(id=self.teacher.id)), "NORTH")

    def test_moved_to_someone_without_a_login_it_waits_for_them(self):
        self.assertAccepted(self.push("J1", job()))
        first = self.stored("J1")
        self.assertAccepted(self.push("J1", {**first.payload, "registeredStaffId": "STAFF-099"}, operation="update",
                                      base_version=first.version))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("pendingActivation", None))

    def test_revoked_it_stays_revoked(self):
        self.assertAccepted(self.push("J1", job()))
        first = self.stored("J1")
        self.assertAccepted(self.push("J1", {**first.payload, "status": "revoked"}, operation="update",
                                      base_version=first.version))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("revoked", str(self.teacher.id)))

    def test_a_login_that_was_switched_off_does_not_activate_it(self):
        self.teacher.is_active = False
        self.teacher.save(update_fields=["is_active"])
        self.assertAccepted(self.push("J1", job()))
        stored = self.stored("J1").payload
        self.assertEqual((stored["status"], stored["membershipId"]), ("pendingActivation", None))
