"""Fingerprint readers on a phone or tablet: SkulGen activating them, the school
registering fingerprints with consent, the gate recording arrivals and departures that
reach the parents, and parents and staff removing their own fingerprints."""

import base64
import datetime
import uuid
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import AcademicClass, AcademicSession, EnrollmentAcademicContext
from apps.class_register.models import StudentDay
from apps.class_register.services import DAY_ENTITY
from apps.fingerprints import services
from apps.fingerprints.models import FingerprintPerson, FingerprintTemplate
from apps.notifications.models import Notification
from apps.schools.models import Membership, Role, School
from apps.students.models import GuardianLink, Student, StudentEnrollment
from apps.sync import records
from apps.sync.access_tiers import bypasses_subscription_gate
from apps.sync.pull import pull
from apps.sync.services import ACCEPTED, CONFLICT, REJECTED, apply_mutation
from apps.terminals import activation, store

User = get_user_model()
PASSWORD = "a-long-test-password-1"
KEY = Fernet.generate_key().decode()
LAGOS = ZoneInfo("Africa/Lagos")
TEMPLATE = base64.b64encode(bytes(range(1, 256)) + bytes(range(1, 256)) + b"\x07\x09").decode()
OTHER_TEMPLATE = base64.b64encode(bytes([9] * 512)).decode()


@override_settings(BANKCONNECT_SECRET_KEYS=[KEY], EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class FingerprintTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Reader School", slug="reader-school")
        self.other_school = School.objects.create(name="Other School", slug="other-school")
        session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027",
            starts_on=datetime.date(2026, 9, 1), ends_on=datetime.date(2027, 7, 31),
        )
        self.jss1 = AcademicClass.objects.create(school=self.school, code="J1", name="JSS 1", section="Secondary", level_order=1)
        self.owner = self._member(Role.PROPRIETOR, "owner@reader.test", "Olu", "Owner")
        self.admin = self._member(Role.ADMINISTRATOR, "admin@reader.test", "Ada", "Admin")
        self.gateman = self._member(Role.STAFF, "gate@reader.test", "Garba", "Gate")
        self.teacher = self._member(Role.TEACHER, "teacher@reader.test", "Tola", "Teacher")
        self.other_owner = self._member(Role.PROPRIETOR, "owner@other.test", "Other", "Owner", school=self.other_school)
        self.amina = self._pupil("STU-1", "Amina", session)
        self.bala = self._pupil("STU-2", "Bala", session)
        self.mum = self._parent_of(self.amina, "mum@reader.test")
        self.bala_dad = self._parent_of(self.bala, "dad@reader.test")
        self.yesterday = timezone.localdate() - datetime.timedelta(days=1)

    # -- helpers -------------------------------------------------------------------------

    def _member(self, role, email, first="", last="", school=None):
        user = User.objects.create_user(email, PASSWORD, first_name=first, last_name=last)
        return Membership.objects.create(user=user, school=school or self.school, role=role)

    def _pupil(self, code, first_name, session):
        student = Student.objects.create(
            school=self.school, admission_number=f"ADM-{code}", student_code=code, first_name=first_name, surname="Bello",
        )
        enrollment = StudentEnrollment.objects.create(
            school=self.school, student=student, academic_section="Secondary", class_name="JSS 1", started_at=timezone.now(),
        )
        EnrollmentAcademicContext.objects.update_or_create(
            enrollment=enrollment, defaults={"session": session, "academic_class": self.jss1},
        )
        return student

    def _parent_of(self, student, login_email):
        parent = self._member(Role.PARENT, login_email)
        GuardianLink.objects.create(student=student, account_user=parent.user, name="Parent", phone="08000000001", is_primary=True)
        return parent

    def _sync(self, who, entity_type, entity_id, payload, operation="create", base=None):
        return apply_mutation(
            who.user,
            {
                "id": str(uuid.uuid4()),
                "tenantId": str(who.school_id),
                "membershipId": str(who.id),
                "entityType": entity_type,
                "entityId": entity_id,
                "operation": operation,
                "baseVersion": base,
                "payload": payload,
            },
        )

    def _connect(self, who=None, reader_id="RDR0001", kind="usb", label="Main gate"):
        return self._sync(who or self.admin, services.READER, reader_id, {"id": reader_id, "kind": kind, "label": label})

    def _ready(self, readers=1):
        services.set_readers_allowed(self.school, readers)
        self.assertEqual(self._connect().disposition, ACCEPTED)

    def _api(self, who, method, path, data=None):
        client = APIClient()
        client.force_authenticate(who.user)
        url = f"/api/v1/schools/{who.school_id}/fingerprints/{path}"
        return client.get(url) if method == "get" else client.post(url, data or {}, format="json")

    def _enrol(self, who=None, *, kind="student", person="STU-1", finger=1, template=TEMPLATE, consent="Mrs Bello (mother)"):
        return self._api(
            who or self.admin, "post", "enrol/",
            {"reader": "RDR0001", "kind": kind, "personId": person, "finger": finger, "template": template, "consentFrom": consent},
        )

    def _scan(self, who=None, *, person="STU-1", kind="student", direction="in", at=None, reader="RDR0001"):
        at = at or timezone.now()
        scan_id = f"SCAN-{uuid.uuid4().hex}"
        return self._sync(
            who or self.gateman, services.SCAN, scan_id,
            {"id": scan_id, "readerId": reader, "kind": kind, "personId": person, "direction": direction,
             "at": at.astimezone(datetime.timezone.utc).isoformat()},
        )

    def _seen(self, membership, entity_type):
        return [
            r["payload"] for r in pull(membership, 0, 500).records if r["entityType"] == entity_type and not r["deleted"]
        ]

    def _inbox(self, who):
        return list(Notification.objects.filter(recipient=who).order_by("created_at").values_list("title", flat=True))

    def _local(self, day, hour, minute=0):
        return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=LAGOS)

    # -- readers -------------------------------------------------------------------------

    def test_a_reader_cannot_be_connected_until_skulgen_activates_readers_for_the_school(self):
        outcome = self._connect()
        self.assertEqual(outcome.disposition, REJECTED)
        self.assertIn("add-on", outcome.message)

    def test_connecting_a_reader_takes_one_of_the_places_skulgen_activated(self):
        services.set_readers_allowed(self.school, 1)
        self.assertEqual(self._connect().disposition, ACCEPTED)
        reader = self._seen(self.gateman, services.READER)[0]
        self.assertEqual((reader["kind"], reader["label"], reader["registeredByName"]), ("usb", "Main gate", "Ada Admin"))
        self.assertEqual(self._seen(self.admin, services.SETUP)[0], {"id": "school", "readersAllowed": 1, "readersInUse": 1})
        second = self._connect(reader_id="RDR0002")
        self.assertEqual(second.disposition, REJECTED)
        self.assertIn("all are in use", second.message)
        # Families and teachers never see the school's readers.
        self.assertEqual(self._seen(self.mum, services.READER), [])
        self.assertEqual(self._seen(self.teacher, services.SETUP), [])

    def test_a_reader_on_a_windows_computer_is_a_computer_reader_and_other_kinds_are_refused(self):
        services.set_readers_allowed(self.school, 2)
        self.assertEqual(self._connect(reader_id="PC0123456789AB", kind="pc", label="").disposition, ACCEPTED)
        reader = self._seen(self.gateman, services.READER)[0]
        self.assertEqual((reader["kind"], reader["label"]), ("pc", "Computer reader"))
        refused = self._connect(reader_id="RDR0002", kind="serial")
        self.assertEqual(refused.disposition, REJECTED)
        self.assertIn("computer", refused.message)

    def test_the_same_reader_cannot_be_used_by_two_schools(self):
        self._ready()
        services.set_readers_allowed(self.other_school, 1)
        outcome = self._connect(self.other_owner)
        self.assertEqual(outcome.disposition, REJECTED)
        self.assertIn("another school", outcome.message)

    def test_skulgen_removing_a_reader_frees_its_place_and_it_can_be_connected_again(self):
        self._ready()
        services.remove_reader(self.school, "RDR0001")
        self.assertEqual(self._seen(self.admin, services.SETUP)[0]["readersInUse"], 0)
        self.assertEqual(self._connect(reader_id="RDR0002").disposition, ACCEPTED)
        services.remove_reader(self.school, "RDR0002")
        self.assertEqual(self._connect().disposition, ACCEPTED)

    def test_the_allowance_cannot_go_below_the_readers_in_use(self):
        self._ready()
        with self.assertRaises(services.SetupProblem):
            services.set_readers_allowed(self.school, 0)

    def test_a_reader_order_is_activated_as_places_and_not_as_a_terminal_serial(self):
        order_id = "ORDER-1234567"
        outcome = self._sync(
            self.owner, store.ORDER, order_id,
            {"id": order_id, "kind": "reader", "quantity": 2, "contactPhone": "08012345678", "note": ""},
        )
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        with self.assertRaises(activation.ActivationProblem):
            activation.activate_terminal(school=self.school, serial="ABC12345", order_id=order_id)
        self.assertEqual(activation.activate_readers(school=self.school, order_id=order_id), 2)
        order = store.read(self.school.id, store.ORDER, order_id)
        self.assertEqual((order["status"], order["activatedReaders"]), ("activated", 2))
        self.assertEqual(services.readers_allowed(self.school.id), 2)

    def test_reader_and_scan_records_are_never_held_back_by_the_schools_plan(self):
        self.assertTrue(bypasses_subscription_gate(services.READER))
        self.assertTrue(bypasses_subscription_gate(services.SCAN))

    # -- registering fingerprints --------------------------------------------------------

    def test_the_administrator_registers_a_pupils_finger_with_the_parents_agreement(self):
        self._ready()
        response = self._enrol()
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual((body["id"], body["name"], body["detail"]), ("student:STU-1", "Amina Bello", "JSS 1"))
        self.assertEqual(body["fingers"][0]["label"], "right index finger")
        self.assertEqual((body["consentFrom"], body["consentRecordedByName"]), ("Mrs Bello (mother)", "Ada Admin"))
        # Kept sealed: the template's bytes are nowhere in the database row.
        sealed = bytes(FingerprintTemplate.objects.get().sealed)
        self.assertNotIn(base64.b64decode(TEMPLATE), sealed)
        # The parents see it (never the template) and are told, with who agreed.
        seen = self._seen(self.mum, services.PERSON)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("template", str(seen))
        self.assertEqual(self._seen(self.bala_dad, services.PERSON), [])
        self.assertEqual(self._inbox(self.mum), ["Amina's fingerprint was registered at school"])
        self.assertIn("Mrs Bello (mother)", Notification.objects.get(recipient=self.mum).message)

    def test_registering_needs_an_activated_reader_and_the_agreement(self):
        self.assertIn("Connect one", self._enrol().json()["message"])
        self._ready()
        self.assertIn("agreed", self._enrol(consent="").json()["message"])
        self.assertFalse(FingerprintPerson.objects.exists())

    def test_only_the_owner_or_the_administrator_registers_fingerprints(self):
        self._ready()
        self.assertEqual(self._enrol(self.gateman).status_code, 403)
        self.assertEqual(self._enrol(self.teacher).status_code, 403)
        self.assertEqual(self._enrol(self.owner).status_code, 200)

    def test_two_fingers_each_and_a_finger_can_be_registered_again(self):
        self._ready()
        self._enrol(finger=1)
        self._enrol(finger=6, consent="")  # the agreement is already recorded
        self.assertIn("already has 2", self._enrol(finger=2).json()["message"])
        self.assertEqual(self._enrol(finger=1, template=OTHER_TEMPLATE).status_code, 200)
        self.assertEqual(FingerprintTemplate.objects.count(), 2)

    def test_a_bad_template_or_a_pupil_from_elsewhere_is_refused(self):
        self._ready()
        self.assertEqual(self._enrol(template="not base64!").status_code, 400)
        self.assertEqual(self._enrol(template=base64.b64encode(b"\x00" * 512).decode()).status_code, 400)
        self.assertIn("not on this school's roll", self._enrol(person="NOBODY").json()["message"])

    def test_a_member_of_staff_can_be_registered(self):
        self._ready()
        response = self._enrol(kind="staff", person=str(self.gateman.id), consent="Garba Gate")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["detail"], "Staff")
        self.assertEqual(len(self._seen(self.gateman, services.PERSON)), 1)

    def test_the_office_sees_who_can_be_registered(self):
        body = self._api(self.admin, "get", "people/").json()
        self.assertEqual(
            body["students"],
            [{"id": "STU-1", "name": "Amina Bello", "detail": "JSS 1"}, {"id": "STU-2", "name": "Bala Bello", "detail": "JSS 1"}],
        )
        self.assertEqual(
            {(item["name"], item["detail"]) for item in body["staff"]},
            {("Ada Admin", "Administrator"), ("Garba Gate", "Staff"), ("Tola Teacher", "Teacher")},
        )
        self.assertEqual(self._api(self.gateman, "get", "people/").status_code, 403)
        self.assertEqual(self._api(self.mum, "get", "people/").status_code, 403)

    def test_support_staff_see_pupils_photographs_only_where_a_reader_is_in_use(self):
        from apps.students import passport

        self.assertFalse(passport.may_see(self.gateman, self.amina))
        self._ready()
        self.assertTrue(passport.may_see(self.gateman, self.amina))
        self.assertFalse(passport.may_see(self.teacher, self.amina))

    # -- downloading templates to a reader ------------------------------------------------

    def test_a_reader_downloads_every_registered_fingerprint(self):
        self._ready()
        self._enrol()
        self._enrol(kind="staff", person=str(self.gateman.id), consent="Garba Gate", template=OTHER_TEMPLATE)
        response = self._api(self.gateman, "get", "templates/?reader=RDR0001")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        people = {item["id"]: item for item in response.json()["people"]}
        self.assertEqual(people["student:STU-1"]["fingers"][0]["template"], TEMPLATE)
        self.assertEqual(people[f"staff:{self.gateman.id}"]["fingers"][0]["template"], OTHER_TEMPLATE)

    def test_templates_need_an_activated_reader_and_are_never_for_families_or_teachers(self):
        self._ready()
        self._enrol()
        self.assertEqual(self._api(self.gateman, "get", "templates/?reader=RDR9999").status_code, 403)
        self.assertEqual(self._api(self.mum, "get", "templates/?reader=RDR0001").status_code, 403)
        self.assertEqual(self._api(self.teacher, "get", "templates/?reader=RDR0001").status_code, 403)

    # -- removing --------------------------------------------------------------------------

    def test_a_parent_removes_their_own_childs_fingerprints_and_the_school_is_told(self):
        self._ready()
        self._enrol()
        self.assertEqual(self._api(self.bala_dad, "post", "remove/", {"kind": "student", "personId": "STU-1"}).status_code, 400)
        response = self._api(self.mum, "post", "remove/", {"kind": "student", "personId": "STU-1"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"person": None})
        self.assertFalse(FingerprintTemplate.objects.exists())
        self.assertEqual(self._seen(self.admin, services.PERSON), [])
        self.assertIn("Fingerprints removed: Amina Bello", self._inbox(self.admin))
        self.assertEqual(self._api(self.gateman, "get", "templates/?reader=RDR0001").json()["people"], [])

    def test_the_administrator_removes_one_finger_and_then_the_last_one(self):
        self._ready()
        self._enrol(finger=1)
        self._enrol(finger=6)
        left = self._api(self.admin, "post", "remove/", {"kind": "student", "personId": "STU-1", "finger": 1}).json()["person"]
        self.assertEqual([item["finger"] for item in left["fingers"]], [6])
        self._api(self.admin, "post", "remove/", {"kind": "student", "personId": "STU-1", "finger": 6})
        self.assertFalse(FingerprintPerson.objects.exists())
        self.assertIn("Amina's fingerprints were removed", self._inbox(self.mum))

    def test_a_member_of_staff_removes_their_own(self):
        self._ready()
        self._enrol(kind="staff", person=str(self.teacher.id), consent="Tola Teacher")
        self.assertEqual(self._api(self.gateman, "post", "remove/", {"kind": "staff", "personId": str(self.teacher.id)}).status_code, 400)
        self.assertEqual(self._api(self.teacher, "post", "remove/", {"kind": "staff", "personId": str(self.teacher.id)}).status_code, 200)
        self.assertFalse(FingerprintPerson.objects.exists())

    # -- the gate ----------------------------------------------------------------------------

    def test_a_pupil_recognised_arriving_is_present_and_the_parents_are_told_once(self):
        self._ready()
        morning = self._local(self.yesterday, 7, 20)
        self.assertEqual(self._scan(at=morning).disposition, ACCEPTED)
        self.assertEqual(self._scan(at=morning + datetime.timedelta(minutes=1)).disposition, ACCEPTED)
        day = StudentDay.objects.get()
        self.assertEqual((day.status, day.source, day.class_name, day.arrived_at), ("present", "gate", "JSS 1", morning))
        published = self._seen(self.mum, DAY_ENTITY)[0]
        self.assertEqual(published["arrivedAt"], day.arrived_at.isoformat())
        self.assertIsNone(published["leftAt"])
        self.assertEqual(self._inbox(self.mum), ["Amina arrived at school"])
        self.assertIn("7:20 am", Notification.objects.get(recipient=self.mum).message)
        self.assertEqual(self._inbox(self.bala_dad), [])

    def test_leaving_is_recorded_and_told_once(self):
        self._ready()
        self._scan(at=self._local(self.yesterday, 7, 20))
        self._scan(direction="out", at=self._local(self.yesterday, 14, 5))
        self._scan(direction="out", at=self._local(self.yesterday, 14, 9))
        day = StudentDay.objects.get()
        self.assertEqual(day.left_at, self._local(self.yesterday, 14, 9))
        self.assertEqual(self._inbox(self.mum), ["Amina arrived at school", "Amina left school"])

    def test_arriving_after_school_starts_is_late(self):
        self._ready()
        records.write(self.school, "staff_clock_place", "school", {"id": "school", "lat": 9.0, "lng": 7.0, "radiusM": 200, "resumesAt": "07:30", "wifi": []})
        self._scan(at=self._local(self.yesterday, 7, 45))
        self.assertEqual(StudentDay.objects.get().status, "late")
        self.assertEqual(self._inbox(self.mum), ["Amina arrived late at school"])

    def test_a_pupil_the_register_marked_absent_who_then_arrives_is_late(self):
        self._ready()
        StudentDay.objects.create(
            school=self.school, student=self.amina, date=self.yesterday, status="absent", source="register",
            class_name="JSS 1", marked_by_name="Tola Teacher", marked_at=timezone.now(), told_status="absent",
        )
        self._scan(at=self._local(self.yesterday, 9, 40))
        day = StudentDay.objects.get()
        self.assertEqual((day.status, day.told_status), ("late", "late"))
        self.assertEqual(self._inbox(self.mum), ["Amina arrived late at school"])
        self.assertIn("9:40 am yesterday, and is marked late.", Notification.objects.get(recipient=self.mum).message)

    def test_only_the_schools_reader_operators_send_scans_for_a_reader_in_use(self):
        self._ready()
        self.assertEqual(self._scan(self.teacher).disposition, REJECTED)
        self.assertEqual(self._scan(self.mum).disposition, REJECTED)
        self.assertIn("activated readers", self._scan(reader="RDR9999").message)
        self.assertIn("ahead", self._scan(at=timezone.now() + datetime.timedelta(hours=1)).message)
        self.assertIn("14 days", self._scan(at=timezone.now() - datetime.timedelta(days=20)).message)
        self.assertFalse(StudentDay.objects.exists())

    def test_nobody_downloads_the_scans_themselves(self):
        self._ready()
        self._scan()
        for who in (self.owner, self.admin, self.gateman, self.mum):
            self.assertEqual(self._seen(who, services.SCAN), [])

    def test_a_scan_sent_twice_is_one_scan(self):
        self._ready()
        scan_id = "SCAN-repeat-0001"
        payload = {"id": scan_id, "readerId": "RDR0001", "kind": "student", "personId": "STU-1", "direction": "in",
                   "at": timezone.now().isoformat()}
        self.assertEqual(self._sync(self.gateman, services.SCAN, scan_id, payload).disposition, ACCEPTED)
        self.assertEqual(self._sync(self.gateman, services.SCAN, scan_id, payload).disposition, CONFLICT)
        self.assertEqual(len(self._inbox(self.mum)), 1)

    def test_a_member_of_staff_recognised_at_the_reader_joins_the_gate_record(self):
        self._ready()
        self._scan(kind="staff", person=str(self.teacher.id), at=self._local(self.yesterday, 7, 5))
        self._scan(kind="staff", person=str(self.teacher.id), direction="out", at=self._local(self.yesterday, 15, 30))
        day = store.read(self.school.id, store.DAY, f"{self.teacher.id}_{self.yesterday.isoformat()}")
        self.assertEqual((day["inBy"], day["inTerminal"], day["punches"]), ("fingerprint", "Main gate", 2))
        self.assertIsNotNone(day["outAt"])
        # The reader's anchor row is not a wall terminal the console lists.
        self.assertEqual(activation.terminals_in_use(), [])

    def test_a_register_saved_after_the_gate_keeps_the_arrival_time(self):
        from apps.class_register.services import REGISTER_ENTITY, register_id
        from apps.class_teachers.models import ClassTeacherAssignment

        self._ready()
        ClassTeacherAssignment.objects.create(
            school=self.school, external_id="CT-1", academic_class=self.jss1, session=self.jss1_session(),
            teacher_membership=self.teacher, started_at=timezone.now(),
        )
        self._scan(at=self._local(self.yesterday, 7, 10))
        entity_id = register_id(self.jss1.id, self.yesterday)
        outcome = self._sync(
            self.teacher, REGISTER_ENTITY, entity_id,
            {"id": entity_id, "entries": [{"studentId": "STU-1", "status": "present"}, {"studentId": "STU-2", "status": "absent"}]},
        )
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        day = StudentDay.objects.get(student=self.amina)
        self.assertEqual((day.status, day.source, day.arrived_at), ("present", "register", self._local(self.yesterday, 7, 10)))
        self.assertIsNotNone(self._seen(self.mum, DAY_ENTITY)[0]["arrivedAt"])
        # The gate already told Amina's parents she is in school; the register does not say it again.
        self.assertEqual(self._inbox(self.mum), ["Amina arrived at school"])
        self.assertEqual(self._inbox(self.bala_dad), ["Bala was absent yesterday"])

    def jss1_session(self):
        return AcademicSession.objects.get(school=self.school)


class ConsolePageTests(TestCase):
    def test_the_console_page_shows_reader_places(self):
        school = School.objects.create(name="Console School", slug="console-school")
        services.set_readers_allowed(school, 3)
        staff = User.objects.create_user("ops@skulgen.test", PASSWORD, is_staff=True)
        self.client.force_login(staff)
        page = self.client.get("/console/terminals/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Fingerprint readers")
        self.assertContains(page, "Console School")
        response = self.client.post("/console/terminals/", {"action": "set_readers", "school_id": str(school.id), "count": "5"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(services.readers_allowed(school.id), 5)
