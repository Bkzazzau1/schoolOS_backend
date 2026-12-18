import re
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from rest_framework.test import APITestCase

from apps.academics.models import AcademicClass
from apps.class_teachers.models import ClassTeacherAssignment
from apps.organizations.models import OrganizationMembership, OrganizationRole
from apps.schools.models import Membership, School
from apps.students.models import Student
from apps.sync.models import SyncRecord

User = get_user_model()
TOKEN_URL = "/api/v1/auth/token/"
ME_URL = "/api/v1/me/"
DELETE_URL = "/api/v1/auth/account/delete/"


def seed(*args):
    out = StringIO()
    call_command("seed_play_review", *args, stdout=out)
    text = out.getvalue()
    return dict(re.findall(r"login:\s+(\S+)\n\s+password:\s+(\S+)", text)), text


class SeedPlayReviewTests(APITestCase):
    def setUp(self):
        cache.clear()

    def sign_in(self, login, password):
        return self.client.post(TOKEN_URL, {"identifier": login, "password": password}, format="json")

    def test_every_printed_login_signs_in_and_lands_in_the_review_school_without_a_first_login_step(self):
        logins, _ = seed()
        self.assertEqual(len(logins), 6)
        for login, password in logins.items():
            response = self.sign_in(login, password)
            self.assertEqual(response.status_code, 200, login)
            self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
            me = self.client.get(ME_URL)
            self.assertEqual(me.status_code, 200, login)
            body = me.json()
            self.assertFalse(body.get("mustChangePassword"), login)
            self.assertEqual({m["schoolName"] for m in body["memberships"]}, {"Play Review Academy"}, login)
            self.client.credentials()

    def test_the_school_has_classes_and_students_and_the_parent_has_two_children(self):
        seed()
        school = School.objects.get(name="Play Review Academy")
        self.assertEqual(Student.objects.filter(school=school).count(), 9)
        self.assertEqual(AcademicClass.objects.filter(school=school, is_active=True).count(), 4)
        self.assertEqual(
            Student.objects.filter(school=school, guardians__phone="08000000101").distinct().count(), 2
        )

    def test_running_it_again_duplicates_nothing(self):
        seed()
        counts = (User.objects.count(), School.objects.count(), Student.objects.count(), Membership.objects.count())
        seed()
        self.assertEqual(
            counts,
            (User.objects.count(), School.objects.count(), Student.objects.count(), Membership.objects.count()),
        )

    def test_keep_passwords_leaves_existing_passwords_working(self):
        logins, _ = seed()
        seed("--keep-passwords")
        login, password = next(iter(logins.items()))
        self.assertEqual(self.sign_in(login, password).status_code, 200)

    def test_a_reviewer_can_delete_the_owner_account_and_a_rerun_puts_it_back(self):
        logins, _ = seed()
        owner_login = "playreview@skulgen.com"
        tokens = self.sign_in(owner_login, logins[owner_login]).json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        deleted = self.client.post(DELETE_URL, {"password": logins[owner_login]}, format="json")
        self.assertEqual(deleted.status_code, 200)
        self.client.credentials()
        self.assertTrue(School.objects.get(name="Play Review Academy").is_active)

        again, _ = seed()
        self.assertEqual(self.sign_in(owner_login, again[owner_login]).status_code, 200)
        owner = User.objects.get(email=owner_login)
        self.assertTrue(
            OrganizationMembership.objects.filter(user=owner, role=OrganizationRole.OWNER, is_active=True).exists()
        )

    def test_the_teacher_is_real_staff_and_the_class_teacher_of_primary_one(self):
        logins, _ = seed()
        teacher = User.objects.get(email="playreview-teacher@skulgen.com")
        membership = Membership.objects.get(user=teacher, role="teacher", is_active=True)
        self.assertTrue(hasattr(membership, "staff_link"))
        assignment = ClassTeacherAssignment.objects.get(teacher_membership=membership, ended_at__isnull=True)
        self.assertEqual(assignment.academic_class.name, "Primary 1")

    def test_the_teacher_teaches_primary_one_subjects_and_receives_them(self):
        from apps.academics.models import TeachingAssignment

        call_command("seed_play_review", stdout=StringIO())
        call_command("seed_play_review", "--keep-passwords", stdout=StringIO())  # safe to run twice
        membership = Membership.objects.get(
            user__email="playreview-teacher@skulgen.com", role="teacher", is_active=True
        )
        active = TeachingAssignment.objects.filter(teacher_membership=membership, ended_at__isnull=True)
        self.assertEqual(active.count(), 3)
        self.assertEqual({a.class_subject.academic_class.name for a in active}, {"Primary 1"})
        # What the teacher's own device is sent: one private record listing the classes they teach.
        link = SyncRecord.objects.get(
            school=membership.school, entity_type="teacher_class_assignment", entity_id=str(membership.id)
        )
        self.assertIn("Mathematics", str(link.payload))

    def test_a_deleted_teacher_account_is_put_back_with_its_class(self):
        logins, _ = seed()
        login = "playreview-teacher@skulgen.com"
        tokens = self.sign_in(login, logins[login]).json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        self.assertEqual(self.client.post(DELETE_URL, {"password": logins[login]}, format="json").status_code, 200)
        self.client.credentials()

        again, _ = seed()
        self.assertEqual(self.sign_in(login, again[login]).status_code, 200)
        membership = Membership.objects.get(user__email=login, role="teacher", is_active=True)
        assignment = ClassTeacherAssignment.objects.get(academic_class__name="Primary 1", ended_at__isnull=True)
        self.assertEqual(assignment.teacher_membership_id, membership.id)

    def test_keep_passwords_still_gives_a_new_account_a_working_password(self):
        logins, _ = seed("--keep-passwords")
        self.assertNotIn("(unchanged)", logins.values())
        for login, password in logins.items():
            self.assertEqual(self.sign_in(login, password).status_code, 200, login)

    def _pulled(self, login, password):
        """What this login's own device is sent by the real pull endpoint."""
        tokens = self.sign_in(login, password).json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        membership = self.client.get(ME_URL).json()["memberships"][0]
        response = self.client.get(
            "/api/v1/sync/pull/",
            {"school": membership["schoolId"], "membership": membership["id"], "since": 0, "limit": 500},
        )
        self.client.credentials()
        self.assertEqual(response.status_code, 200)
        records = {}
        for record in response.json()["records"]:
            records.setdefault(record["entityType"], []).append(record["payload"])
        return records

    def test_the_student_receives_homework_a_cbt_a_released_score_and_the_notice(self):
        logins, _ = seed()
        seed("--keep-passwords")  # safe to run twice
        student_login = next(login for login in logins if login.startswith("PRA/"))
        records = self._pulled(student_login, logins[student_login])

        homework = records["academic_assignment"]
        self.assertEqual([(item["title"], item["state"]) for item in homework], [("My family", "published")])
        self.assertEqual(homework[0]["className"], "Primary 1")

        self.assertEqual([item["title"] for item in records["academic_cbt_test"]], ["Numbers to 20"])
        attempts = records["academic_cbt_attempt"]
        self.assertEqual([item["studentId"] for item in attempts], ["PRA-STU-001"])

        results = records["academic_assessment"]
        self.assertEqual([item["state"] for item in results], ["released"])
        mine = [entry for entry in results[0]["entries"] if entry["studentId"] == "PRA-STU-001"]
        self.assertEqual(len(mine), 1)
        self.assertIsNotNone(mine[0]["score"])
        # Never a classmate's score.
        self.assertEqual({entry["studentId"] for entry in results[0]["entries"]}, {"PRA-STU-001"})

        self.assertEqual([item["title"] for item in records["community_post"]], ["Welcome to the new term"])

    def test_the_teacher_receives_the_work_they_set(self):
        logins, _ = seed()
        teacher = "playreview-teacher@skulgen.com"
        records = self._pulled(teacher, logins[teacher])
        self.assertEqual(len(records["academic_assignment"]), 1)
        self.assertEqual(len(records["academic_cbt_test"]), 1)
        self.assertEqual(len(records["academic_assessment"]), 1)

    def test_the_parent_receives_only_their_own_childrens_gate_attendance(self):
        logins, _ = seed()
        seed("--keep-passwords")  # safe to run twice
        events = self._pulled("08000000101", logins["08000000101"])["administrator_attendance_event"]
        children = {
            (student.full_name, student.enrollments.get().class_name)
            for student in Student.objects.filter(guardians__phone="08000000101")
        }
        self.assertEqual(len(children), 2)
        self.assertEqual({(event["student"], event["className"]) for event in events}, children)
        # The office's own note stays with the office.
        self.assertTrue(all("note" not in event for event in events))

        admin = "playreview-admin@skulgen.com"
        office = self._pulled(admin, logins[admin])["administrator_attendance_event"]
        self.assertEqual(len(office), Student.objects.count())
        self.assertTrue(all(event["note"] for event in office))

        teacher = "playreview-teacher@skulgen.com"
        self.assertNotIn("administrator_attendance_event", self._pulled(teacher, logins[teacher]))
        student_login = next(login for login in logins if login.startswith("PRA/"))
        self.assertNotIn(
            "administrator_attendance_event", self._pulled(student_login, logins[student_login])
        )

    def test_the_administrator_receives_real_office_records_for_every_office_screen(self):
        logins, _ = seed()
        seed("--keep-passwords")  # safe to run twice
        admin = "playreview-admin@skulgen.com"
        records = self._pulled(admin, logins[admin])

        lessons = records["academic_timetable_entry"]
        self.assertEqual(len(lessons), 26)  # 5 + 5 + 3 for Primary 1, and the same for JSS 1
        self.assertEqual({lesson["className"] for lesson in lessons}, {"Primary 1", "JSS 1"})
        self.assertTrue(all(lesson["teacherId"] for lesson in lessons))

        self.assertEqual(
            [(item["reference"], item["stage"]) for item in records["admission_applicant"]],
            [("PRA-ADM-1001", "documents")],
        )
        self.assertEqual(
            sorted(item["status"] for item in records["administrator_document_record"]),
            ["Missing", "Pending", "Verified"],
        )
        self.assertEqual([item["status"] for item in records["administrator_notice"]], ["Draft"])
        homepage = records["public_website_settings"]
        self.assertEqual(len(homepage), 1)
        self.assertTrue(homepage[0]["admissionsOpen"])
        self.assertTrue(homepage[0]["admissionSession"])

    def test_the_teacher_receives_the_weeks_lessons(self):
        logins, _ = seed()
        teacher = "playreview-teacher@skulgen.com"
        schedule = self._pulled(teacher, logins[teacher])["teacher_timetable_schedule"]
        self.assertEqual(len(schedule), 1)

    def test_the_owner_receives_the_structure_the_fees_and_the_payments(self):
        logins, _ = seed()
        seed("--keep-passwords")  # safe to run twice
        owner = "playreview@skulgen.com"
        records = self._pulled(owner, logins[owner])

        self.assertEqual([item["name"] for item in records["campus"]], ["Main Campus"])
        sections = {item["stage"]: item for item in records["academic_section"]}
        self.assertEqual(set(sections), {"Nursery", "Primary", "Secondary"})
        self.assertEqual(sections["Primary"]["classes"], 3)

        fees = records["finance_fee_structure"]
        self.assertEqual(sorted((item["section"], sum(charge["amount"] for charge in item["items"])) for item in fees),
                         [("Primary", 50000), ("Secondary", 75000)])
        self.assertEqual(len(records["finance_term_due"]), 1)
        payments = records["finance_payment"]
        self.assertEqual(sorted(item["amount"] for item in payments), [20000, 50000, 50000])
        self.assertEqual({item["term"] for item in payments}, {fees[0]["term"]})
        self.assertEqual({item["studentId"] for item in payments}, {"PRA-STU-001", "PRA-STU-002", "PRA-STU-003"})

    def test_the_teacher_receives_their_name_and_the_terms_topics(self):
        logins, _ = seed()
        seed("--keep-passwords")  # safe to run twice
        teacher = "playreview-teacher@skulgen.com"
        link = self._pulled(teacher, logins[teacher])["teacher_class_assignment"][0]
        self.assertEqual(link["teacherName"], "Review Teacher")
        topics = {item["subject"]: [topic["title"] for topic in item["topics"]] for item in link["classes"]}
        self.assertEqual(len(topics["English Language"]), 4)
        self.assertEqual(len(topics["Mathematics"]), 4)
        self.assertEqual(len(topics["Basic Science"]), 3)
        self.assertTrue(all(item["sessionName"] for item in link["classes"]))

    def test_topics_added_after_the_timetable_reach_the_teachers_schedule(self):
        from apps.academics.models import ClassSubject, CurriculumTopic

        logins, _ = seed()
        teacher = "playreview-teacher@skulgen.com"
        schedule = self._pulled(teacher, logins[teacher])["teacher_timetable_schedule"][0]
        self.assertTrue(schedule["entries"])
        self.assertTrue(all(entry["topics"] for entry in schedule["entries"]))

        science = ClassSubject.objects.get(subject__code="BSC")
        CurriculumTopic.objects.create(
            class_subject=science, term=science.session.terms.get(), sequence=9, title="Weather",
        )
        schedule = self._pulled(teacher, logins[teacher])["teacher_timetable_schedule"][0]
        titles = {
            topic["title"] for entry in schedule["entries"]
            if entry["subject"] == "Basic Science" for topic in entry["topics"]
        }
        self.assertIn("Weather", titles)

    def test_the_teacher_sees_their_own_job_title_and_salary_and_nobody_elses(self):
        logins, _ = seed()
        school = School.objects.get(name="Play Review Academy")
        owner = Membership.objects.get(school=school, role="proprietor", user__email="playreview@skulgen.com")
        staff_id = next(
            record.entity_id
            for record in SyncRecord.objects.filter(school=school, entity_type="administrator_staff_directory")
            if record.payload["name"] == "Review Teacher"
        )
        # A colleague on the same staff list, with a salary of their own.
        for entity_type, entity_id, payload in (
            ("administrator_staff_directory", "STAFF-OTHER",
             {"id": "STAFF-OTHER", "name": "Other Person", "role": "Bursar", "section": "Primary",
              "fileStatus": "Complete"}),
            ("owner_payroll_profile", "STAFF-OTHER",
             {"staffId": "STAFF-OTHER", "name": "Other Person", "gross": 900000, "deductions": 0,
              "onPayroll": True, "history": []}),
            ("owner_payroll_profile", staff_id,
             {"staffId": staff_id, "name": "Review Teacher", "gross": 150000, "deductions": 10000,
              "onPayroll": True, "history": [{"by": "someone"}]}),
        ):
            SyncRecord.objects.update_or_create(
                school=school, entity_type=entity_type, entity_id=entity_id,
                defaults={"payload": payload, "version": 5, "deleted": False, "updated_by": owner},
            )

        teacher = "playreview-teacher@skulgen.com"
        records = self._pulled(teacher, logins[teacher])
        self.assertEqual(
            records["administrator_staff_directory"],
            [{"id": staff_id, "name": "Review Teacher", "role": "Class Teacher", "section": "Primary"}],
        )
        salary = records["owner_payroll_profile"]
        self.assertEqual([(item["staffId"], item["gross"], item["deductions"]) for item in salary],
                         [(staff_id, 150000, 10000)])
        self.assertNotIn("history", salary[0])

        student = next(login for login in logins if login.startswith("PRA/"))
        pulled = self._pulled(student, logins[student])
        self.assertNotIn("administrator_staff_directory", pulled)
        self.assertNotIn("owner_payroll_profile", pulled)

    def test_the_teacher_sees_when_they_were_hired_and_on_what_terms(self):
        logins, _ = seed()
        seed("--keep-passwords")
        school = School.objects.get(name="Play Review Academy")
        pulled = self._pulled("playreview-teacher@skulgen.com", logins["playreview-teacher@skulgen.com"])
        files = pulled["owner_staff_profile"]
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0]["personal"]["employmentDate"], r"^\d{4}-09-01$")
        self.assertEqual(files[0]["personal"]["employmentType"], "Full-time")
        self.assertEqual(files[0]["payment"]["bankName"], "Sample Bank")

    def test_lessons_already_taught_have_submitted_registers_for_every_pupil(self):
        from datetime import timedelta
        from apps.academics.models import TeachingAssignment
        from apps.students.models import StudentEnrollment
        from django.utils import timezone

        logins, _ = seed()
        school = School.objects.get(name="Play Review Academy")
        # The pupils and the teacher were already in place ten days ago.
        earlier = timezone.now() - timedelta(days=10)
        StudentEnrollment.objects.filter(student__school=school).update(started_at=earlier)
        TeachingAssignment.objects.filter(class_subject__session__school=school).update(started_at=earlier)
        seed("--keep-passwords")
        seed("--keep-passwords")

        pulled = self._pulled("playreview-teacher@skulgen.com", logins["playreview-teacher@skulgen.com"])
        registers = pulled["teacher_lesson_attendance_register"]
        self.assertGreaterEqual(len(registers), 5)
        statuses = set()
        for register in registers:
            self.assertEqual(register["state"], "submitted")
            self.assertEqual(len(register["entries"]), 2)
            statuses.update(entry["status"] for entry in register["entries"])
        self.assertNotIn("unmarked", statuses)
        self.assertIn("present", statuses)
        self.assertIn("absent", statuses)

    def test_the_parent_receives_their_own_childrens_fees_and_nobody_elses(self):
        logins, _ = seed()
        pulled = self._pulled("08000000101", logins["08000000101"])
        self.assertEqual(len(pulled["finance_fee_structure"]), 2)
        self.assertEqual(len(pulled["finance_term_due"]), 1)
        payments = pulled["finance_payment"]
        self.assertEqual({p["studentId"] for p in payments}, {"PRA-STU-001", "PRA-STU-002"})
        self.assertEqual(sorted(p["amount"] for p in payments), [20000, 50000])
        self.assertEqual({p["recordedBy"] for p in payments}, {""})
        # A teacher, who has no business with fees, still receives none of it.
        teacher = self._pulled("playreview-teacher@skulgen.com", logins["playreview-teacher@skulgen.com"])
        self.assertNotIn("finance_payment", teacher)
        self.assertNotIn("finance_fee_structure", teacher)

    def test_the_parent_is_told_their_own_name_and_each_childs_class_teacher(self):
        logins, _ = seed()
        family = self._pulled("08000000101", logins["08000000101"])["parent_family_link"][0]
        self.assertEqual(family["guardianName"], "Grace Reviewer")
        by_name = {child["name"]: child["classTeacher"] for child in family["children"]}
        self.assertEqual(by_name, {"Ada Reviewer": "Review Teacher", "Tobi Reviewer": ""})

    def test_the_principal_has_results_a_trip_and_an_album_to_look_at(self):
        logins, _ = seed()
        seed("--keep-passwords")
        login = "playreview-principal@skulgen.com"
        records = self._pulled(login, logins[login])

        released = [item for item in records["academic_assessment"] if item["state"] == "released"]
        self.assertIn("First Basic Science and Technology test", [item["title"] for item in released])
        cards = [card for card in records["academic_report_card"] if card["className"] == "JSS 1"]
        self.assertEqual(len(cards), 3)
        self.assertEqual({card["state"] for card in cards}, {"submitted"})
        self.assertTrue(all(card["overallAverage"] is not None for card in cards))
        self.assertEqual(sorted(card["classPosition"] for card in cards), [1, 2, 3])

        trips = records["school_excursion"]
        self.assertEqual([trip["title"] for trip in trips], ["Visit to the National Museum"])
        self.assertEqual(trips[0]["className"], "JSS 1")
        albums = records["gallery_media_album"]
        self.assertEqual([album["title"] for album in albums], ["National Museum visit"])
        self.assertEqual(albums[0]["count"], 0)  # no photo is claimed that was never uploaded

    def test_the_principal_signs_in_to_a_secondary_section_with_work_waiting(self):
        logins, _ = seed()
        seed("--keep-passwords")
        login = "playreview-principal@skulgen.com"
        self.assertEqual(self.sign_in(login, logins[login]).status_code, 200)
        records = self._pulled(login, logins[login])
        self.assertEqual({item["name"] for item in records["academic_class"] if item["section"] == "Secondary"}, {"JSS 1"})
        waiting = [item for item in records["academic_assessment"] if item["state"] == "submitted"]
        self.assertEqual(sorted(item["title"] for item in waiting), ["First English Studies test", "First General Mathematics test"])
        self.assertEqual(len(waiting[0]["entries"]), 3)
        self.assertEqual(len([item for item in records["academic_timetable_entry"] if item["className"] == "JSS 1"]), 13)
        # The spare subject teacher exists as staff but nobody is handed their password.
        self.assertNotIn("playreview-teacher2@skulgen.com", logins)

    def test_the_principals_review_of_a_handed_in_test_is_kept_on_the_record(self):
        from apps.sync.services import ACCEPTED, apply_mutation

        logins, _ = seed()
        login = "playreview-principal@skulgen.com"
        school = School.objects.get(name="Play Review Academy")
        principal = Membership.objects.get(school=school, role="principal")
        waiting = next(
            item for item in self._pulled(login, logins[login])["academic_assessment"]
            if item["state"] == "submitted" and item["subject"] == "General Mathematics"
        )
        self.assertIsNone(waiting["principalReview"])
        record = SyncRecord.objects.get(school=school, entity_type="academic_assessment", entity_id=waiting["id"])
        outcome = apply_mutation(principal.user, {
            "id": "00000000-0000-4000-8000-00000000abcd", "tenantId": school.id, "membershipId": principal.id,
            "entityType": "academic_assessment", "entityId": waiting["id"], "operation": "update",
            "baseVersion": record.version,
            "payload": {"id": waiting["id"], "action": "principalReview", "comment": "Scores look right."},
        })
        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        reviewed = next(
            item for item in self._pulled(login, logins[login])["academic_assessment"] if item["id"] == waiting["id"]
        )
        self.assertEqual(reviewed["principalReview"]["decision"], "reviewed")
        self.assertEqual(reviewed["principalReview"]["comment"], "Scores look right.")
        self.assertEqual(reviewed["principalReview"]["reviewedBy"], "Review Principal")
        self.assertEqual(reviewed["state"], "submitted")
        # The Principal's own contact card is accepted and kept.
        saved = apply_mutation(principal.user, {
            "id": "00000000-0000-4000-8000-00000000abce", "tenantId": school.id, "membershipId": principal.id,
            "entityType": "principal_account_profile", "entityId": "current", "operation": "create",
            "payload": {"fullName": "Review Principal", "displayName": "Review Principal",
                        "email": "playreview-principal@skulgen.com", "phone": "08000000106",
                        "role": "Principal", "academicSection": "Secondary School"},
        })
        self.assertEqual(saved.disposition, ACCEPTED, saved.message)
        # A pupil's family never receives the staff-only review.
        self.assertNotIn("principalReview", str(self._pulled("08000000101", logins["08000000101"]).get("academic_assessment")))
