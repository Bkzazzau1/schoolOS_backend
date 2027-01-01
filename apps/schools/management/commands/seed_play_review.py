"""Create (or repair) the school Google Play's reviewers sign in to.

    python manage.py seed_play_review

Play reviews the app on every update using sign-in details kept in the Play
Console, so those accounts must exist on the live server for good. This makes
one clearly named organization and school with a little invented data - no real
person's - and five logins: the owner, an administrator, a teacher, a parent
and a student. Everything inside the school goes through the same sync path the app
uses (apps.sync.services.apply_mutation), so the same rules apply and the app
sees the records exactly as it sees a real school's.

It is safe to run again: nothing is duplicated, and anything missing is put
back - including the owner account itself if a reviewer tested "Delete
account". Each run sets fresh passwords and prints them once; pass
--keep-passwords to leave the existing ones alone.
"""

import re
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.academics.models import ClassSubject
from apps.accounts.identity import normalize_parent_phone, normalize_student_admission
from apps.accounts.models import LoginIdentity, LoginIdentityKind
from apps.organizations.models import Organization, OrganizationMembership, OrganizationRole
from apps.billing.models import SchoolFreeStart
from apps.organizations.services import create_organization, provision_school
from apps.schools.models import Membership, Role, School
from apps.staff import registration as staff_registration
from apps.staff.proposals import service as staff_proposals
from apps.invitations.accept import provision_staff_login
from apps.invitations.models import StaffLink
from apps.lesson_attendance.services import (
    effective_teacher_for_occurrence,
    eligible_students_for_class_subject,
)
from apps.sync.models import SyncRecord
from apps.sync.services import ACCEPTED, apply_mutation
from apps.timetable.models import TimetableEntry

User = get_user_model()

ORGANIZATION_NAME = "Play Review Academy (Google Play review)"
SCHOOL_NAME = "Play Review Academy"
OWNER_EMAIL = "playreview@skulgen.com"
BACKUP_OWNER_EMAIL = "playreview-owner2@skulgen.com"
ADMIN_EMAIL = "playreview-admin@skulgen.com"
PARENT_PHONE = "08000000101"
TEACHER_EMAIL = "playreview-teacher@skulgen.com"
TEACHER_NAME = "Review Teacher"
TEACHER_PHONE = "08000000103"
TEACHER_NIN = "00000000103"
TEACHER_PROPOSAL = "PRA-PROPOSAL-TEACHER-1"
PARENT_NAME = "Grace Reviewer"
SECTION = "Primary"
CLASSES = ("Primary 1", "Primary 2", "Primary 3")
#: (first name, surname, gender, class, born) - invented, nobody real.
STUDENTS = (
    ("Ada", "Reviewer", "Female", "Primary 1", "2019-03-14"),
    ("Tobi", "Reviewer", "Male", "Primary 3", "2017-08-02"),
    ("Sample", "Pupil-One", "Male", "Primary 1", "2019-06-21"),
    ("Sample", "Pupil-Two", "Female", "Primary 2", "2018-01-09"),
    ("Sample", "Pupil-Three", "Male", "Primary 2", "2018-11-30"),
    ("Sample", "Pupil-Four", "Female", "Primary 3", "2017-04-17"),
)
#: (code, name, periods a week) - what Primary 1 takes, all taught by the review teacher.
SUBJECTS = (("ENG", "English Language", 5), ("MTH", "Mathematics", 5), ("BSC", "Basic Science", 3))
#: A small Secondary side, so the Principal - who leads Secondary only - has a class, a
#: teacher and pupils to look after. Invented, nobody real.
PRINCIPAL_EMAIL = "playreview-principal@skulgen.com"
PRINCIPAL_NAME = "Review Principal"
PRINCIPAL_PHONE = "08000000106"
PRINCIPAL_NIN = "00000000106"
PRINCIPAL_PROPOSAL = "PRA-PROPOSAL-PRINCIPAL-1"
SECONDARY = "Secondary"
SECONDARY_CLASS = "JSS 1"
SECONDARY_TEACHER = ("Sample Subject-Teacher", "playreview-teacher2@skulgen.com", "08000000105", "00000000105")
SECONDARY_TEACHER_PROPOSAL = "PRA-PROPOSAL-TEACHER-2"
SECONDARY_STUDENTS = (
    ("Sample", "Student-Five", "Female", SECONDARY_CLASS, "2014-02-11"),
    ("Sample", "Student-Six", "Male", SECONDARY_CLASS, "2014-09-25"),
    ("Sample", "Student-Seven", "Female", SECONDARY_CLASS, "2013-12-03"),
)
SECONDARY_SUBJECTS = (
    ("JS-ENG", "English Studies", 5), ("JS-MTH", "General Mathematics", 5),
    ("JS-BST", "Basic Science and Technology", 3),
)
#: The first two are the reviewer parent's own children; the rest have another guardian.
OTHER_GUARDIAN = ("Sample Guardian", "08000000102")


def _id(name: str) -> str:
    """The same id on every run and every server (academic records are keyed by UUID)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://skulgen.com/play-review/{name}"))


def _safe_id(raw: str) -> str:
    """The id the app itself gives a record named by free text (financeSyncSafeId)."""
    return re.sub(r"[^A-Za-z0-9._:-]", "-", raw)


def _password() -> str:
    return f"Review-{secrets.token_urlsafe(9)}"


class Command(BaseCommand):
    help = "Create or repair the Google Play review school and its sign-in accounts."

    # Everything that names this school and its people. Another seeded school (see
    # seed_test_school) changes these and nothing else, so the two never share a login,
    # a phone number or a record id.
    ORGANIZATION_NAME = ORGANIZATION_NAME
    SCHOOL_NAME = SCHOOL_NAME
    OWNER_EMAIL = OWNER_EMAIL
    BACKUP_OWNER_EMAIL = BACKUP_OWNER_EMAIL
    ADMIN_EMAIL = ADMIN_EMAIL
    PARENT_PHONE = PARENT_PHONE
    TEACHER_EMAIL = TEACHER_EMAIL
    TEACHER_NAME = TEACHER_NAME
    TEACHER_PHONE = TEACHER_PHONE
    TEACHER_NIN = TEACHER_NIN
    TEACHER_PROPOSAL = TEACHER_PROPOSAL
    PARENT_NAME = PARENT_NAME
    SECTION = SECTION
    CLASSES = CLASSES
    STUDENTS = STUDENTS
    SUBJECTS = SUBJECTS
    PRINCIPAL_EMAIL = PRINCIPAL_EMAIL
    PRINCIPAL_NAME = PRINCIPAL_NAME
    PRINCIPAL_PHONE = PRINCIPAL_PHONE
    PRINCIPAL_NIN = PRINCIPAL_NIN
    PRINCIPAL_PROPOSAL = PRINCIPAL_PROPOSAL
    SECONDARY = SECONDARY
    SECONDARY_CLASS = SECONDARY_CLASS
    SECONDARY_TEACHER = SECONDARY_TEACHER
    SECONDARY_TEACHER_PROPOSAL = SECONDARY_TEACHER_PROPOSAL
    SECONDARY_STUDENTS = SECONDARY_STUDENTS
    SECONDARY_SUBJECTS = SECONDARY_SUBJECTS
    OTHER_GUARDIAN = OTHER_GUARDIAN
    PREFIX = "PRA"
    ID_NAMESPACE = "https://skulgen.com/play-review/"
    LOCATION = "Lagos, Nigeria (review tenant, no real students)"
    FREE_START_NOTE = "Google Play review school: never locked."

    def _id(self, name: str) -> str:
        """The same id on every run and every server, distinct for each seeded school."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.ID_NAMESPACE}{name}"))

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep-passwords", action="store_true",
            help="Do not change the password of an account that already exists.",
        )

    def _user(self, email, first_name, last_name):
        user = User.objects.filter(email__iexact=email).first()
        created = user is None
        if created:
            user = User.objects.create_user(email, None, first_name=first_name, last_name=last_name)
        if user.email_verified_at is None or not user.is_active or user.must_change_password:
            user.email_verified_at = user.email_verified_at or timezone.now()
            user.is_active = True
            user.must_change_password = False
            user.save(update_fields=["email_verified_at", "is_active", "must_change_password"])
        return user, created

    def _owner_of(self, user, organization):
        OrganizationMembership.objects.update_or_create(
            user=user, organization=organization,
            defaults={"role": OrganizationRole.OWNER, "is_active": True},
        )

    def _member(self, user, school, role):
        membership, _ = Membership.objects.update_or_create(
            user=user, school=school, role=role, defaults={"is_active": True},
        )
        return membership

    def _push(self, user, membership, entity_type, entity_id, payload):
        """One record through the app's own sync path; a record already there is left alone."""
        school = membership.school
        if SyncRecord.objects.filter(
            school=school, entity_type=entity_type, entity_id=entity_id, deleted=False
        ).exists():
            return
        outcome = apply_mutation(user, {
            "id": self._id(f"mutation/{entity_type}/{entity_id}"),
            "tenantId": school.id,
            "membershipId": membership.id,
            "entityType": entity_type,
            "entityId": entity_id,
            "operation": "create",
            "payload": payload,
        })
        if outcome.disposition != ACCEPTED:
            raise CommandError(f"{entity_type} {entity_id} was {outcome.disposition}: {outcome.message}")

    def _teacher(self, owner, owner_membership, session_id, class_id):
        """A teacher made the way the app makes one - proposed, approved, given a login,
        registered - and put in charge of one class, so the workspace has something in it."""
        membership, created = self._staff(
            owner, owner_membership, proposal=self.TEACHER_PROPOSAL, name=self.TEACHER_NAME,
            title="Class Teacher", role="teacher", area=self.SECTION, email=self.TEACHER_EMAIL,
            phone=self.TEACHER_PHONE, nin=self.TEACHER_NIN, gross=150000,
        )
        self._class_teacher(owner, owner_membership, membership, "class-teacher-1", session_id, class_id)
        return membership.user, created

    def _staff(self, owner, owner_membership, *, proposal, name, title, role, area, email, phone, nin, gross):
        """One member of staff the way the app makes one: proposed, approved by the owner,
        given a login, and their own registration filled in."""
        school = owner_membership.school
        self._push(owner, owner_membership, "staff_proposal", proposal, {
            "name": name, "roleTitle": title, "systemRole": role,
            "workArea": area, "email": email, "phone": phone, "nin": nin,
            "gross": gross, "deductions": 0,
        })
        staff_id = staff_proposals.approve(owner_membership, proposal)["staffId"]
        link = StaffLink.objects.select_related("membership__user").filter(school=school, staff_id=staff_id).first()
        created = False
        if link is None:
            # Approval normally provisions the login itself; this covers a rerun after a
            # reviewer deleted the teacher account (the staff record stays, the login went).
            first_name, _, last_name = name.partition(" ")
            provision_staff_login(
                school, staff_id, email=email, phone=phone, role=role,
                first_name=first_name, last_name=last_name,
            )
            link = StaffLink.objects.select_related("membership__user").filter(school=school, staff_id=staff_id).first()
            created = True
        if link is None:
            raise CommandError(f"The login for {name} could not be provisioned; nothing was saved.")
        membership = link.membership

        if staff_registration.open_request(membership) is not None:
            staff_registration.submit(
                membership,
                personal={
                    "phone": phone, "nin": nin, "email": email,
                    "address": "1 Review Close, Lagos", "dateOfBirth": "1990-05-12", "gender": "Female",
                    "stateOfOrigin": "Lagos", "nextOfKinName": "Sample Next Of Kin",
                    "nextOfKinPhone": "08000000104",
                },
                payment={"bankName": "Sample Bank", "accountName": name, "accountNumber": "0000000000"},
            )
        return membership, created

    def _class_teacher(self, owner, owner_membership, membership, slug, session_id, class_id):
        """Puts a teacher in charge of a class, handing it over if the account was recreated."""
        school = owner_membership.school
        entity_id = self._id(slug)
        payload = {"id": entity_id, "classId": class_id, "sessionId": session_id,
                   "teacherId": str(membership.id), "handoverReason": ""}
        record = SyncRecord.objects.filter(
            school=school, entity_type="class_teacher_assignment", entity_id=entity_id, deleted=False
        ).first()
        if record is None:
            self._push(owner, owner_membership, "class_teacher_assignment", entity_id, payload)
        elif record.payload.get("teacherId") != str(membership.id):
            outcome = apply_mutation(owner, {
                "id": str(uuid.uuid4()), "tenantId": school.id, "membershipId": owner_membership.id,
                "entityType": "class_teacher_assignment", "entityId": entity_id, "operation": "update",
                "baseVersion": record.version,
                "payload": {**payload, "handoverReason": "The review teacher account was recreated."},
            })
            if outcome.disposition != ACCEPTED:
                raise CommandError(f"class teacher handover was {outcome.disposition}: {outcome.message}")

    def _teaching(self, admin, admin_membership, owner, owner_membership, teacher, session_id, class_id,
                  subjects=None, section=None, slug="class-1"):
        """The subjects Primary 1 takes, each taught by the review teacher, so the teacher's
        dashboard shows real classes and pupils instead of "no assignment yet"."""
        subjects = subjects or self.SUBJECTS
        section = section or self.SECTION
        school = owner_membership.school
        teacher_membership = Membership.objects.get(
            user=teacher, school=school, role=Role.TEACHER, is_active=True
        )
        for code, name, periods in subjects:
            subject_id = self._id(f"subject-{code}")
            self._push(admin, admin_membership, "academic_subject", subject_id, {
                "id": subject_id, "code": code, "name": name, "shortName": code,
                "section": section, "isActive": True,
            })
            class_subject_id = self._id(f"{slug}-subject-{code}")
            self._push(admin, admin_membership, "academic_class_subject", class_subject_id, {
                "id": class_subject_id, "sessionId": session_id, "classId": class_id,
                "subjectId": subject_id, "requirement": "compulsory",
                "periodsPerWeek": periods, "isActive": True,
            })
            # The server gives the class-subject its own id; assignments refer to that one.
            class_subject = ClassSubject.objects.get(
                session_id=session_id, academic_class_id=class_id, subject_id=subject_id
            )
            entity_id = self._id(f"teaching-{code}")
            payload = {"id": entity_id, "classSubjectId": str(class_subject.id),
                       "teacherId": str(teacher_membership.id), "periodsPerWeek": periods,
                       "handoverReason": ""}
            record = SyncRecord.objects.filter(
                school=school, entity_type="principal_teaching_assignment", entity_id=entity_id, deleted=False
            ).first()
            if record is None:
                self._push(owner, owner_membership, "principal_teaching_assignment", entity_id, payload)
            elif record.payload.get("teacherId") != str(teacher_membership.id):
                outcome = apply_mutation(owner, {
                    "id": str(uuid.uuid4()), "tenantId": school.id, "membershipId": owner_membership.id,
                    "entityType": "principal_teaching_assignment", "entityId": entity_id,
                    "operation": "update", "baseVersion": record.version,
                    "payload": {**payload, "handoverReason": "The review teacher account was recreated."},
                })
                if outcome.disposition != ACCEPTED:
                    raise CommandError(f"teaching handover was {outcome.disposition}: {outcome.message}")

    def _step(self, user, membership, entity_type, entity_id, payload):
        """One action on a record through the app's own sync path: a create the first
        time, an update against the current version after that."""
        school = membership.school
        record = SyncRecord.objects.filter(
            school=school, entity_type=entity_type, entity_id=entity_id, deleted=False
        ).first()
        mutation = {
            "id": str(uuid.uuid4()), "tenantId": school.id, "membershipId": membership.id,
            "entityType": entity_type, "entityId": entity_id,
            "operation": "create" if record is None else "update", "payload": payload,
        }
        if record is not None:
            mutation["baseVersion"] = record.version
        outcome = apply_mutation(user, mutation)
        if outcome.disposition != ACCEPTED:
            raise CommandError(
                f"{entity_type} {entity_id} ({payload.get('action', 'write')}) was "
                f"{outcome.disposition}: {outcome.message}"
            )

    def _state(self, school, entity_type, entity_id):
        record = SyncRecord.objects.filter(
            school=school, entity_type=entity_type, entity_id=entity_id, deleted=False
        ).first()
        return None if record is None else record.payload.get("state")

    def _classwork(self, admin, admin_membership, owner, owner_membership, teacher,
                   session_id, class_id, term_id, term_end):
        """Homework, a short CBT, a released test score and a community notice - each made
        the way the app makes it - so the Teacher, Student and Parent workspaces show real
        work instead of "nothing published yet"."""
        school = owner_membership.school
        teacher_membership = Membership.objects.get(
            user=teacher, school=school, role=Role.TEACHER, is_active=True
        )

        def class_subject(code):
            return str(ClassSubject.objects.get(
                session_id=session_id, academic_class_id=class_id, subject_id=self._id(f"subject-{code}")
            ).id)

        # Homework in English, due in a week (never past the end of the term).
        homework_id = self._id("homework-eng-1")
        if self._state(school, "academic_assignment", homework_id) in (None, "draft"):
            now = timezone.now()
            last_moment = timezone.make_aware(datetime.combine(term_end, time(15, 0)))
            due = min(now + timedelta(days=7), last_moment)
            if due > now + timedelta(hours=1):
                homework = {
                    "id": homework_id, "classSubjectId": class_subject("ENG"), "termId": term_id,
                    "topicId": "", "type": "homework", "title": "My family",
                    "instructions": "Write five sentences about the people in your family. "
                                    "Use a capital letter at the start of each sentence and a full stop at the end.",
                    "dueAt": due.isoformat(), "maximumScore": 10,
                }
                if self._state(school, "academic_assignment", homework_id) is None:
                    self._step(teacher, teacher_membership, "academic_assignment", homework_id,
                               {**homework, "action": "saveDraft"})
                self._step(teacher, teacher_membership, "academic_assignment", homework_id,
                           {**homework, "action": "publish"})

        # A five-question Mathematics CBT the Student can open and take.
        cbt_id = self._id("cbt-mth-1")
        if self._state(school, "academic_cbt_test", cbt_id) in (None, "draft"):
            cbt = {
                "id": cbt_id, "classSubjectId": class_subject("MTH"), "termId": term_id,
                "title": "Numbers to 20", "durationMinutes": 15,
                "instructions": "Choose the correct answer for each question.",
                "resultMode": "score_and_answers",
                "questions": [
                    {"prompt": "What is 7 + 5?", "options": ["10", "11", "12", "13"],
                     "correctIndex": 2, "explanation": "7 and 5 more make 12."},
                    {"prompt": "What is 15 - 6?", "options": ["7", "8", "9", "10"],
                     "correctIndex": 2, "explanation": "Take 6 away from 15 to leave 9."},
                    {"prompt": "Which number comes after 18?", "options": ["17", "19", "20", "16"],
                     "correctIndex": 1, "explanation": "19 comes straight after 18."},
                    {"prompt": "Which number is the biggest?", "options": ["12", "9", "17", "14"],
                     "correctIndex": 2, "explanation": "17 is bigger than 12, 9 and 14."},
                    {"prompt": "How many tens are in 20?", "options": ["1", "2", "10", "20"],
                     "correctIndex": 1, "explanation": "Two tens make 20."},
                ],
            }
            if self._state(school, "academic_cbt_test", cbt_id) is None:
                self._step(teacher, teacher_membership, "academic_cbt_test", cbt_id,
                           {**cbt, "action": "saveDraft"})
            self._step(teacher, teacher_membership, "academic_cbt_test", cbt_id,
                       {**cbt, "action": "publish"})

        # A Mathematics test taken all the way through: scored by the Teacher, then
        # locked and released by the Administrator, so results are there to read.
        test_id = self._id("assessment-mth-1")
        base = {
            "id": test_id, "classSubjectId": class_subject("MTH"), "termId": term_id,
            "type": "test", "title": "First Mathematics test", "maximumScore": 20, "weight": 10,
        }
        if self._state(school, "academic_assessment", test_id) is None:
            self._step(teacher, teacher_membership, "academic_assessment", test_id,
                       {**base, "action": "saveDraft"})
        if self._state(school, "academic_assessment", test_id) == "draft":
            self._step(teacher, teacher_membership, "academic_assessment", test_id,
                       {**base, "action": "publish"})
        if self._state(school, "academic_assessment", test_id) == "published":
            record = SyncRecord.objects.get(
                school=school, entity_type="academic_assessment", entity_id=test_id
            )
            marks = (17, 14, 18, 15, 16)
            entries = [
                {"studentId": entry["studentId"], "score": marks[index % len(marks)]}
                for index, entry in enumerate(record.payload.get("entries") or [])
            ]
            self._step(teacher, teacher_membership, "academic_assessment", test_id,
                       {"id": test_id, "action": "saveScores", "entries": entries})
            self._step(teacher, teacher_membership, "academic_assessment", test_id,
                       {"id": test_id, "action": "submit", "entries": []})
        if self._state(school, "academic_assessment", test_id) == "submitted":
            self._step(admin, admin_membership, "academic_assessment", test_id,
                       {"id": test_id, "action": "lock", "comment": ""})
        if self._state(school, "academic_assessment", test_id) == "locked":
            self._step(admin, admin_membership, "academic_assessment", test_id,
                       {"id": test_id, "action": "release", "comment": ""})

        notice_id = self._id("community-welcome")
        self._push(owner, owner_membership, "community_post", notice_id, {
            "id": notice_id, "title": "Welcome to the new term",
            "body": "Welcome back, everyone. Homework, tests and results for each class now "
                    "appear here in the app, so please check it every school day.",
            "audience": "wholeSchool", "visibility": "schoolOnly",
        })

    def _gate_attendance(self, admin, admin_membership, today):
        """Today's arrivals at the gate, recorded by the office the way the app records
        them, so the Parent's attendance screen has today's check-in to show. Run the
        command again on a later day to record that day too."""
        arrivals = (("07:38", "Checked in"), ("07:52", "Checked in"), ("08:14", "Late"))
        for number, (first, surname, _gender, class_name, _born) in enumerate(self.STUDENTS + self.SECONDARY_STUDENTS, start=1):
            time_of_day, status = arrivals[(number - 1) % len(arrivals)]
            entity_id = f"{self.PREFIX}-GATE-{today.isoformat()}-{number:03d}"
            self._push(admin, admin_membership, "administrator_attendance_event", entity_id, {
                "time": time_of_day, "student": f"{first} {surname}", "className": class_name,
                "device": "Main Gate", "method": "Manual check-in", "status": status,
                "parentState": "", "date": today.isoformat(),
                "note": "Recorded at the school office.", "entityKey": entity_id,
            })

    def _office(self, admin, admin_membership, session_id, class_id, term_id, label, today):
        """What the school office keeps - the week's lessons, an applicant, tracked
        documents, a notice and the homepage - each written the way the Administrator's
        own screens write it, so those screens open on real records, not blanks."""
        # Primary 1's week: every subject gets exactly its curriculum periods.
        slots = (("08:00", "08:40"), ("08:40", "09:20"), ("09:20", "10:00"))
        days = {"ENG": (1, 2, 3, 4, 5), "MTH": (1, 2, 3, 4, 5), "BSC": (1, 3, 5)}
        for period, (code, _name, _periods) in enumerate(self.SUBJECTS, start=1):
            class_subject = ClassSubject.objects.get(
                session_id=session_id, academic_class_id=class_id, subject_id=self._id(f"subject-{code}")
            )
            starts, ends = slots[period - 1]
            for day in days[code]:
                entry_id = self._id(f"timetable-{code}-{day}")
                self._push(admin, admin_membership, "academic_timetable_entry", entry_id, {
                    "id": entry_id, "termId": term_id, "classSubjectId": str(class_subject.id),
                    "dayOfWeek": day, "periodNumber": period, "startTime": starts,
                    "endTime": ends, "room": "Primary 1 classroom", "isActive": True,
                })

        submitted = f"{today.day} {today.strftime('%b')}"
        self._push(admin, admin_membership, "admission_applicant", f"{self.PREFIX}-ADM-1001", {
            "reference": f"{self.PREFIX}-ADM-1001", "name": "Sample Applicant", "section": self.SECTION,
            "className": self.CLASSES[0], "guardian": self.OTHER_GUARDIAN[0], "phone": self.OTHER_GUARDIAN[1],
            "stage": "documents", "submitted": submitted, "source": "School office",
            "birthCertificate": "received", "previousSchoolReport": "pending",
            "guardianId": "received", "documentRequestQueued": False, "closedReason": "",
        })

        received = f"{today.day} {today.strftime('%b')} {today.year}"
        stamp = datetime.combine(today, time(9, 0)).isoformat() + "Z"
        by = str(admin_membership.id)

        def history(*steps):
            return [{"at": stamp, "action": action, "by": by, "note": note} for action, note in steps]

        first, second = (f"{pupil[0]} {pupil[1]}" for pupil in self.STUDENTS[:2])
        documents = (
            (f"{self.PREFIX}-REC-001", "Birth certificate", first, "Student", "Verified", received, by,
             history(("Added", f"Expected from {first}"), ("Mark received", ""), ("Verify", ""))),
            (f"{self.PREFIX}-REC-002", "Previous school report", second, "Student", "Pending", received, "",
             history(("Added", f"Expected from {second}"), ("Mark received", ""))),
            (f"{self.PREFIX}-REC-003", "Staff qualification", "Review Teacher", "Staff", "Missing", "\u2014", "",
             history(("Added", "Expected from Review Teacher"))),
        )
        for record_id, document, owner, kind, status, when, verified_by, steps in documents:
            self._push(admin, admin_membership, "administrator_document_record", record_id, {
                "id": record_id, "document": document, "recordOwner": owner, "status": status,
                "received": when, "visibility": "Restricted", "kind": kind,
                "verifiedBy": verified_by, "history": steps,
            })

        self._push(admin, admin_membership, "administrator_notice", f"NOTICE-{self.PREFIX}-001", {
            "id": f"NOTICE-{self.PREFIX}-001", "title": "Please send in any outstanding documents",
            "audience": "Parents", "type": "Document request",
            "message": "Please send in any outstanding documents for your child to the "
                       "school office before the end of term.",
            "status": "Draft", "createdLabel": received,
        })

        self._push(admin, admin_membership, "public_website_settings", "homepage", {
            "heroHeadline": f"Welcome to {self.SCHOOL_NAME}",
            "heroSupportingText": "A caring primary school where every child is known, "
                                  "taught well and kept safe.",
            "admissionsOpen": True, "admissionSession": label,
        })

    def _owner_setup(self, owner, owner_membership, label, term_end):
        """What only the owner decides - the school's sections and what a term costs - and
        the payments the school has received so far, each written the way the Owner's own
        screens write it. Without them the Owner's overview has nothing but zeros to show."""
        self._push(owner, owner_membership, "campus", "main", {"id": "main", "name": "Main Campus"})
        for section_id, name, stage, title, classes in (
            ("nursery", "Nursery / Early Years", "Nursery", "Head of Nursery", 0),
            ("primary", "Primary School", "Primary", "Headmistress", len(self.CLASSES)),
            ("secondary", "Secondary School", "Secondary", "Principal", 0),
        ):
            self._push(owner, owner_membership, "academic_section", section_id, {
                "id": section_id, "name": name, "stage": stage, "campusId": "main",
                "leaderTitle": title, "leaderName": "", "classes": classes,
            })

        # The app names the current term this way (financeCurrentTerm).
        term = f"{label} \u00b7 Term 1"
        self._push(owner, owner_membership, "finance_fee_structure", _safe_id(f"{term}|{self.SECTION}"), {
            "term": term, "section": self.SECTION,
            "items": [{"name": "Tuition", "amount": 45000}, {"name": "Development levy", "amount": 5000}],
        })
        self._push(owner, owner_membership, "finance_term_due", _safe_id(term), {
            "term": term, "date": term_end.isoformat(),
        })
        receipts = (
            (1, 50000, "Bank transfer", f"{self.PREFIX}-TRF-0001"),
            (2, 20000, "Cash", ""),
            (3, 50000, "POS", f"{self.PREFIX}-POS-0001"),
        )
        for number, amount, method, reference in receipts:
            first, surname, _gender, class_name, _born = self.STUDENTS[number - 1]
            payment_id = f"PAY-{self.PREFIX}-{number:03d}"
            self._push(owner, owner_membership, "finance_payment", payment_id, {
                "id": payment_id, "studentId": f"{self.PREFIX}-STU-{number:03d}",
                "studentName": f"{first} {surname}", "className": class_name, "term": term,
                "amount": amount, "method": method, "reference": reference, "note": "",
            })

    def _scheme_of_work(self, admin, admin_membership, session_id, class_id, term_id):
        """The term's topics for each Primary 1 subject, entered by the office, so the
        teacher has a scheme to plan lessons from and report coverage against."""
        scheme = {
            "ENG": ("Letters and their sounds", "Naming words", "Simple sentences", "Reading short stories"),
            "MTH": ("Counting to 20", "Adding within 10", "Taking away within 10", "Shapes around us"),
            "BSC": ("Living and non-living things", "Parts of the body", "Keeping clean"),
        }
        for code, titles in scheme.items():
            class_subject = ClassSubject.objects.get(
                session_id=session_id, academic_class_id=class_id, subject_id=self._id(f"subject-{code}")
            )
            for sequence, title in enumerate(titles, start=1):
                topic_id = self._id(f"topic-{code}-{sequence}")
                self._push(admin, admin_membership, "academic_curriculum_topic", topic_id, {
                    "id": topic_id, "classSubjectId": str(class_subject.id), "termId": term_id,
                    "sequence": sequence, "title": title, "description": "",
                })

    def _teacher_file(self, owner, owner_membership, teacher, hired_on):
        """When the teacher was hired and on what terms. The school sets these, not the
        teacher, so the owner writes them onto the staff file like the owner's screen does."""
        school = owner_membership.school
        link = StaffLink.objects.get(school=school, membership__user=teacher)
        record = SyncRecord.objects.filter(
            school=school, entity_type="owner_staff_profile", entity_id=link.staff_id, deleted=False
        ).first()
        if record is None:
            return
        personal = dict(record.payload.get("personal") or {})
        if personal.get("employmentDate") and personal.get("employmentType"):
            return
        personal["employmentDate"] = personal.get("employmentDate") or hired_on.isoformat()
        personal["employmentType"] = personal.get("employmentType") or "Full-time"
        self._step(owner, owner_membership, "owner_staff_profile", link.staff_id,
                   {**record.payload, "personal": personal})

    def _lesson_registers(self, teacher, school, today):
        """The teacher's registers for lessons already taught, submitted the way the
        Attendance screen submits them, so pupils have a real attendance record. A lesson
        still to come is left open, and a register already there is never touched."""
        school_membership = Membership.objects.get(
            user=teacher, school=school, role=Role.TEACHER, is_active=True
        )
        now = timezone.localtime().strftime("%H:%M")
        entries = list(
            TimetableEntry.objects.filter(school=school, is_active=True)
            .select_related("term", "class_subject")
            .order_by("day_of_week", "period_number")
        )
        taught = 0
        for back in range(14, -1, -1):
            lesson_date = today - timedelta(days=back)
            for entry in entries:
                if entry.day_of_week != lesson_date.isoweekday():
                    continue
                if lesson_date < entry.term.starts_on or lesson_date > entry.term.ends_on:
                    continue
                if back == 0 and entry.ends_at.strftime("%H:%M") > now:
                    continue
                who, _override = effective_teacher_for_occurrence(entry, lesson_date)
                if who is None or who.id != school_membership.id:
                    continue
                roster = eligible_students_for_class_subject(entry.class_subject, on_date=lesson_date)
                if not roster:
                    continue
                marks = []
                for index, student in enumerate(roster):
                    # Mostly present: the second pupil misses one lesson in eight, the third
                    # is late for one in eight, so the figures read like an ordinary class.
                    status = "present"
                    if index == 1 and taught % 8 == 4:
                        status = "absent"
                    elif index == 2 and taught % 8 == 6:
                        status = "late"
                    marks.append({"studentId": student.student_code, "status": status, "note": ""})
                taught += 1
                register_id = f"attendance|{entry.external_id}|{lesson_date.isoformat()}"
                self._push(teacher, school_membership, "teacher_lesson_attendance_register", register_id, {
                    "id": register_id, "timetableEntryId": entry.external_id,
                    "lessonDate": lesson_date.isoformat(), "topicId": "",
                    "state": "submitted", "entries": marks,
                })

    def _secondary(self, admin, admin_membership, owner, owner_membership, session_id, class_id,
                   term_id, label, hired_on, today):
        """The Secondary side of the school: JSS 1 with its own subject teacher, subjects,
        week of lessons and scheme of work, and the Principal who leads it - each made the
        way the app makes it. A test is left waiting for the Principal's review, so the
        Principal's screens open on real work to do."""
        school = owner_membership.school
        name, email, phone, nin = self.SECONDARY_TEACHER
        teacher_membership, teacher_created = self._staff(
            owner, owner_membership, proposal=self.SECONDARY_TEACHER_PROPOSAL, name=name,
            title="Subject Teacher", role="teacher", area=self.SECONDARY, email=email,
            phone=phone, nin=nin, gross=160000,
        )
        teacher = teacher_membership.user
        if teacher_created:
            # Nobody signs in as this teacher; never leave the starter password in place.
            teacher.set_password(_password())
            if hasattr(teacher, "must_change_password"):
                teacher.must_change_password = False
            teacher.save()
        principal_membership, principal_created = self._staff(
            owner, owner_membership, proposal=self.PRINCIPAL_PROPOSAL, name=self.PRINCIPAL_NAME,
            title="Principal", role="principal", area=self.SECONDARY, email=self.PRINCIPAL_EMAIL,
            phone=self.PRINCIPAL_PHONE, nin=self.PRINCIPAL_NIN, gross=300000,
        )
        principal = principal_membership.user
        self._teacher_file(owner, owner_membership, teacher, hired_on)
        self._teacher_file(owner, owner_membership, principal, hired_on)

        self._teaching(admin, admin_membership, owner, owner_membership, teacher, session_id, class_id,
                       subjects=self.SECONDARY_SUBJECTS, section=self.SECONDARY, slug="class-jss1")
        self._class_teacher(owner, owner_membership, teacher_membership, "class-teacher-jss1", session_id, class_id)

        def class_subject(code):
            return ClassSubject.objects.get(
                session_id=session_id, academic_class_id=class_id, subject_id=self._id(f"subject-{code}")
            )

        slots = (("08:00", "08:40"), ("08:40", "09:20"), ("09:20", "10:00"))
        days = {"JS-ENG": (1, 2, 3, 4, 5), "JS-MTH": (1, 2, 3, 4, 5), "JS-BST": (1, 3, 5)}
        scheme = {
            "JS-ENG": ("Parts of speech", "Comprehension passages", "Letter writing", "Oral English: vowel sounds"),
            "JS-MTH": ("Whole numbers", "Fractions", "Basic algebra", "Plane shapes"),
            "JS-BST": ("Living and non-living things", "Matter and its states", "Energy around us"),
        }
        for period, (code, _name, _periods) in enumerate(self.SECONDARY_SUBJECTS, start=1):
            subject = class_subject(code)
            starts, ends = slots[period - 1]
            for day in days[code]:
                entry_id = self._id(f"timetable-{code}-{day}")
                self._push(admin, admin_membership, "academic_timetable_entry", entry_id, {
                    "id": entry_id, "termId": term_id, "classSubjectId": str(subject.id),
                    "dayOfWeek": day, "periodNumber": period, "startTime": starts,
                    "endTime": ends, "room": "JSS 1 classroom", "isActive": True,
                })
            for sequence, title in enumerate(scheme[code], start=1):
                topic_id = self._id(f"topic-{code}-{sequence}")
                self._push(admin, admin_membership, "academic_curriculum_topic", topic_id, {
                    "id": topic_id, "classSubjectId": str(subject.id), "termId": term_id,
                    "sequence": sequence, "title": title, "description": "",
                })

        # Tests scored and handed in by the teacher, waiting for the Principal's review.
        for slug, code, title, marks in (
            ("assessment-js-mth-1", "JS-MTH", "First General Mathematics test", (16, 9, 13)),
            ("assessment-js-eng-1", "JS-ENG", "First English Studies test", (15, 12, 17)),
        ):
            test_id = self._id(slug)
            base = {
                "id": test_id, "classSubjectId": str(class_subject(code).id), "termId": term_id,
                "type": "test", "title": title, "maximumScore": 20, "weight": 10,
            }
            if self._state(school, "academic_assessment", test_id) is None:
                self._step(teacher, teacher_membership, "academic_assessment", test_id, {**base, "action": "saveDraft"})
            if self._state(school, "academic_assessment", test_id) == "draft":
                self._step(teacher, teacher_membership, "academic_assessment", test_id, {**base, "action": "publish"})
            if self._state(school, "academic_assessment", test_id) == "published":
                record = SyncRecord.objects.get(school=school, entity_type="academic_assessment", entity_id=test_id)
                entries = [
                    {"studentId": entry["studentId"], "score": marks[index % len(marks)]}
                    for index, entry in enumerate(record.payload.get("entries") or [])
                ]
                self._step(teacher, teacher_membership, "academic_assessment", test_id,
                           {"id": test_id, "action": "saveScores", "entries": entries})
                self._step(teacher, teacher_membership, "academic_assessment", test_id,
                           {"id": test_id, "action": "submit", "entries": []})

        # One test taken all the way to release, so Results has real marks to show.
        released_id = self._id("assessment-js-bst-1")
        released_base = {
            "id": released_id, "classSubjectId": str(class_subject("JS-BST").id), "termId": term_id,
            "type": "test", "title": "First Basic Science and Technology test", "maximumScore": 20, "weight": 10,
        }
        if self._state(school, "academic_assessment", released_id) is None:
            self._step(teacher, teacher_membership, "academic_assessment", released_id,
                       {**released_base, "action": "saveDraft"})
        if self._state(school, "academic_assessment", released_id) == "draft":
            self._step(teacher, teacher_membership, "academic_assessment", released_id,
                       {**released_base, "action": "publish"})
        if self._state(school, "academic_assessment", released_id) == "published":
            record = SyncRecord.objects.get(school=school, entity_type="academic_assessment", entity_id=released_id)
            marks = (14, 11, 18)
            entries = [
                {"studentId": entry["studentId"], "score": marks[index % len(marks)]}
                for index, entry in enumerate(record.payload.get("entries") or [])
            ]
            self._step(teacher, teacher_membership, "academic_assessment", released_id,
                       {"id": released_id, "action": "saveScores", "entries": entries})
            self._step(teacher, teacher_membership, "academic_assessment", released_id,
                       {"id": released_id, "action": "submit", "entries": []})
        if self._state(school, "academic_assessment", released_id) == "submitted":
            self._step(admin, admin_membership, "academic_assessment", released_id,
                       {"id": released_id, "action": "lock", "comment": ""})
        if self._state(school, "academic_assessment", released_id) == "locked":
            self._step(admin, admin_membership, "academic_assessment", released_id,
                       {"id": released_id, "action": "release", "comment": ""})

        # The office compiles JSS 1's report cards from that released test and sends
        # them to the Principal, whose Results screen then has cards to review.
        batch_id = f"{class_id}:{term_id}"
        self._push(admin, admin_membership, "academic_report_card_batch", batch_id, {
            "id": batch_id, "action": "compile", "classId": class_id, "termId": term_id,
        })
        for card in SyncRecord.objects.filter(
            school=school, entity_type="academic_report_card", deleted=False, payload__state="draft"
        ):
            if card.payload.get("className") == self.SECONDARY_CLASS:
                self._step(admin, admin_membership, "academic_report_card", card.entity_id,
                           {"id": card.entity_id, "action": "submit"})

        # A trip being planned and the album its photos will go in.
        trip_id = self._id("excursion-museum")
        trip_title = "Visit to the National Museum"
        self._push(admin, admin_membership, "school_excursion", trip_id, {
            "id": trip_id, "title": trip_title, "audience": self.SECONDARY_CLASS,
            "date": (today + timedelta(days=14)).isoformat(), "destination": "National Museum, Lagos",
            "coordinator": name, "students": len(self.SECONDARY_STUDENTS),
            "consentReceived": len(self.SECONDARY_STUDENTS) - 1,
            "transport": "School bus, two supervising adults",
            "emergency": "Guardian phone numbers held by the coordinator",
            "status": "consentOpen", "note": "Packed lunch and school uniform.",
            "readinessReviewed": False, "termId": term_id, "termName": "Term 1",
            "sessionName": label, "classId": class_id, "className": self.SECONDARY_CLASS,
        })
        album_id = self._id("album-museum")
        self._push(admin, admin_membership, "gallery_media_album", album_id, {
            "id": album_id, "title": "National Museum visit", "album": "Excursions",
            "audience": self.SECONDARY_CLASS, "owner": name, "date": (today + timedelta(days=14)).isoformat(),
            "count": 0, "visibility": "internal", "consent": "Guardian consent collected with the trip form",
            "note": "Photos go here after the trip.", "termId": term_id, "termName": "Term 1",
            "sessionName": label, "classId": class_id, "className": self.SECONDARY_CLASS,
            "excursionId": trip_id, "excursionTitle": trip_title,
        })

        # What Secondary is charged this term, and who leads the section.
        term = f"{label} \u00b7 Term 1"
        self._push(owner, owner_membership, "finance_fee_structure", _safe_id(f"{term}|{self.SECONDARY}"), {
            "term": term, "section": self.SECONDARY,
            "items": [{"name": "Tuition", "amount": 70000}, {"name": "Development levy", "amount": 5000}],
        })
        section = SyncRecord.objects.filter(
            school=school, entity_type="academic_section", entity_id="secondary", deleted=False
        ).first()
        if section is not None and (
            section.payload.get("classes") != 1 or section.payload.get("leaderName") != self.PRINCIPAL_NAME
        ):
            self._step(owner, owner_membership, "academic_section", "secondary",
                       {**section.payload, "classes": 1, "leaderName": self.PRINCIPAL_NAME})
        return principal, principal_created

    def _new_password(self) -> str:
        return _password()

    def _more_logins(self, **context) -> list[tuple[str, str, str]]:
        """Further (who, login, password) rows another seeded school adds; none here."""
        return []

    def _set_password(self, user, created, keep):
        # An account still on its temporary first-login password always gets a real one.
        if keep and not created and user.has_usable_password() and not user.must_change_password:
            return "(unchanged)"
        password = self._new_password()
        user.set_password(password)
        user.must_change_password = False
        user.is_active = True
        user.save(update_fields=["password", "must_change_password", "is_active"])
        return password

    @transaction.atomic
    def handle(self, *args, keep_passwords=False, **options):
        owner, owner_created = self._user(self.OWNER_EMAIL, "Play", "Reviewer")
        backup, _ = self._user(self.BACKUP_OWNER_EMAIL, "SkulGen", "Review Keeper")
        admin, admin_created = self._user(self.ADMIN_EMAIL, "Review", "Administrator")
        if not backup.has_usable_password():
            # Never signed in to: it exists only so the organization always has a
            # second owner, which is what lets a reviewer delete the first.
            backup.set_unusable_password()
            backup.save(update_fields=["password"])

        organization = Organization.objects.filter(name=self.ORGANIZATION_NAME).first()
        if organization is None:
            organization, _ = create_organization(actor=owner, name=self.ORGANIZATION_NAME)
        if not organization.is_active:
            organization.is_active = True
            organization.save(update_fields=["is_active", "updated_at"])
        self._owner_of(owner, organization)
        self._owner_of(backup, organization)

        school = School.objects.filter(organization=organization, name=self.SCHOOL_NAME).first()
        if school is None:
            school, _ = provision_school(
                actor=owner, organization_id=organization.id, name=self.SCHOOL_NAME,
                school_type="primary",
                location=self.LOCATION,
            )
        if not school.is_active:
            school.is_active = True
            school.save(update_fields=["is_active"])
        # Google Play's reviewers must always see every feature: this school's free start never ends.
        SchoolFreeStart.objects.update_or_create(school=school, defaults={
            "ends_at": datetime(2099, 12, 31, tzinfo=dt_timezone.utc), "note": self.FREE_START_NOTE})
        owner_membership = self._member(owner, school, Role.PROPRIETOR)
        self._member(backup, school, Role.PROPRIETOR)
        admin_membership = self._member(admin, school, Role.ADMINISTRATOR)

        today = date.today()
        start_year = today.year if today.month >= 9 else today.year - 1
        session_start, session_end = date(start_year, 9, 1), date(start_year + 1, 8, 31)
        term_start = max(session_start, today - timedelta(days=45))
        term_end = min(session_end, today + timedelta(days=60))
        label = f"{start_year}/{start_year + 1}"
        session_id, term_id = self._id("session-1"), self._id("term-1")
        self._push(admin, admin_membership, "academic_session", session_id, {
            "id": session_id, "code": label, "name": f"{label} Session",
            "startsOn": session_start.isoformat(), "endsOn": session_end.isoformat(), "status": "active",
        })
        self._push(admin, admin_membership, "academic_term", term_id, {
            "id": term_id, "sessionId": session_id, "code": "T1", "name": "Current Term",
            "sequence": 1, "startsOn": term_start.isoformat(), "endsOn": term_end.isoformat(),
            "status": "active",
        })
        first_class_id = self._id("class-1")
        for order, name in enumerate(self.CLASSES, start=1):
            class_id = self._id(f"class-{order}")
            self._push(admin, admin_membership, "academic_class", class_id, {
                "id": class_id, "code": f"P{order}", "name": name, "section": self.SECTION,
                "levelOrder": order, "stream": "", "nextClassId": "", "isTerminal": False, "isActive": True,
            })

        secondary_class_id = self._id("class-jss1")
        self._push(admin, admin_membership, "academic_class", secondary_class_id, {
            "id": secondary_class_id, "code": "JSS1", "name": self.SECONDARY_CLASS, "section": self.SECONDARY,
            "levelOrder": 7, "stream": "", "nextClassId": "", "isTerminal": False, "isActive": True,
        })

        for number, (first, surname, gender, class_name, born) in enumerate(self.STUDENTS + self.SECONDARY_STUDENTS, start=1):
            own_child = number <= 2
            guardian, phone = (self.PARENT_NAME, self.PARENT_PHONE) if own_child else self.OTHER_GUARDIAN
            self._push(admin, admin_membership, "student_registration", f"{self.PREFIX}-REG-{number:03d}", {
                "registrationId": f"{self.PREFIX}-REG-{number:03d}",
                "firstName": first, "surname": surname, "otherName": "",
                "dateOfBirth": born, "gender": gender,
                "academicSection": self.SECONDARY if class_name == self.SECONDARY_CLASS else self.SECTION,
                "proposedClass": class_name,
                "previousSchool": "", "address": "1 Review Close, Lagos",
                "admissionNumber": f"{self.PREFIX}/{start_year}/{number:03d}",
                "studentId": f"{self.PREFIX}-STU-{number:03d}",
                "status": "Active",
                "primaryGuardian": guardian, "relationship": "Mother" if own_child else "Guardian",
                "guardianPhone": phone, "guardianEmail": "",
                "familyAccount": "", "siblingLink": "",
                "birthCertificateStatus": "", "previousSchoolRecordStatus": "",
                "guardianIdentificationStatus": "", "financeSetupStatus": "", "transportMealStatus": "",
                "sourceApplicantReference": "",
            })

        teacher, teacher_created = self._teacher(owner, owner_membership, session_id, first_class_id)
        self._teaching(admin, admin_membership, owner, owner_membership, teacher, session_id, first_class_id)
        self._scheme_of_work(admin, admin_membership, session_id, first_class_id, term_id)
        self._classwork(admin, admin_membership, owner, owner_membership, teacher,
                        session_id, first_class_id, term_id, term_end)
        self._gate_attendance(admin, admin_membership, today)
        self._office(admin, admin_membership, session_id, first_class_id, term_id, label, today)
        self._owner_setup(owner, owner_membership, label, term_end)
        self._teacher_file(owner, owner_membership, teacher, session_start)
        principal, principal_created = self._secondary(
            admin, admin_membership, owner, owner_membership, session_id, secondary_class_id,
            term_id, label, session_start, today,
        )
        self._lesson_registers(teacher, school, today)
        secondary_teacher = User.objects.get(email=self.SECONDARY_TEACHER[1])
        self._lesson_registers(secondary_teacher, school, today)

        parent_identity = LoginIdentity.objects.select_related("user").filter(
            kind=LoginIdentityKind.PARENT_PHONE, normalized_identifier=normalize_parent_phone(self.PARENT_PHONE),
        ).first()
        first_registration = SyncRecord.objects.get(
            school=school, entity_type="student_registration", entity_id=f"{self.PREFIX}-REG-001"
        ).payload
        student_login = first_registration.get("studentLoginId") or first_registration["admissionNumber"]
        student_identity = LoginIdentity.objects.select_related("user").filter(
            kind=LoginIdentityKind.STUDENT_ADMISSION,
            normalized_identifier=normalize_student_admission(student_login),
        ).first()
        if parent_identity is None or student_identity is None:
            raise CommandError("The parent or student login was not provisioned; nothing was saved.")

        rows = [
            ("School owner (full access)", self.OWNER_EMAIL, self._set_password(owner, owner_created, keep_passwords)),
            ("School administrator", self.ADMIN_EMAIL, self._set_password(admin, admin_created, keep_passwords)),
            ("Teacher (class teacher of Primary 1, teaches its subjects)", self.TEACHER_EMAIL,
             self._set_password(teacher, teacher_created, keep_passwords)),
            ("Principal (leads the Secondary section)", self.PRINCIPAL_EMAIL,
             self._set_password(principal, principal_created, keep_passwords)),
            ("Parent", self.PARENT_PHONE, self._set_password(parent_identity.user, False, keep_passwords)),
            ("Student", student_login, self._set_password(student_identity.user, False, keep_passwords)),
        ]
        rows += self._more_logins(
            school=school, owner=owner, owner_membership=owner_membership, admin=admin,
            admin_membership=admin_membership, start_year=start_year, keep_passwords=keep_passwords,
        )
        self.stdout.write(self.style.SUCCESS(f"{school.name} is ready (school id {school.id})."))
        for name, login, password in rows:
            self.stdout.write(f"{name}\n  login:    {login}\n  password: {password}")
