"""A student's passport photograph is an ordinary media file attached to the
student's registration (apps/students/passport.py). The office adds it; whoever
may see the registration may see it; nobody else can do either."""

from apps.media.constants import Status
from apps.students import passport
from apps.sync.models import SyncRecord

from .base import MediaTestCase, make_png


class StudentPassportTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.registration_id = "REG-PASSPORT-1"
        SyncRecord.objects.create(
            school=self.school, entity_type="student_registration", entity_id=self.registration_id,
            payload={"registrationId": self.registration_id, "firstName": "Amina", "surname": "Bello", "status": "Active"},
        )

    def upload_passport(self, who, owner_id=None):
        return self.upload_all(
            owner_type="student_registration", owner_id=owner_id or self.registration_id, category="profile_photo",
            data=make_png(30, 40), file_name="passport.jpg", who=who,
        )

    def listed(self, who):
        return self.get(f"assets/?ownerType=student_registration&ownerId={self.registration_id}", who=who)

    def test_the_office_adds_a_passport_and_it_becomes_the_students_photo(self):
        asset = self.upload_passport(self.administrator)
        self.assertEqual(asset["status"], Status.AVAILABLE)
        self.assertEqual(str(passport.current(self.school, self.registration_id).id), asset["id"])
        self.assertTrue(self.download_bytes(asset["id"], thumbnail=True, who=self.administrator))

    def test_the_newest_passport_is_the_current_one(self):
        self.upload_passport(self.administrator)
        newer = self.upload_passport(self.administrator)
        self.assertEqual(str(passport.current(self.school, self.registration_id).id), newer["id"])

    def test_the_owner_and_principal_can_see_it_but_not_add_one(self):
        self.upload_passport(self.administrator)
        for who in (self.owner, self.principal):
            seen = self.listed(who)
            self.assertEqual(seen.status_code, 200)
            self.assertEqual(len(seen.json()["assets"]), 1)
            refused = self.initiate(
                owner_type="student_registration", owner_id=self.registration_id, category="profile_photo",
                data=make_png(), who=who,
            )
            self.assertEqual(refused.status_code, 403)

    def test_teachers_parents_and_students_can_neither_see_nor_add_one(self):
        self.upload_passport(self.administrator)
        for who in (self.teacher, self.parent, self.student):
            self.assertEqual(self.listed(who).status_code, 403)
            refused = self.initiate(
                owner_type="student_registration", owner_id=self.registration_id, category="profile_photo",
                data=make_png(), who=who,
            )
            self.assertEqual(refused.status_code, 403)

    def test_a_registration_that_does_not_exist_here_is_not_found(self):
        missing = self.initiate(
            owner_type="student_registration", owner_id="REG-NOT-HERE", category="profile_photo",
            data=make_png(), who=self.administrator,
        )
        self.assertEqual(missing.status_code, 404)
        self.assertIsNone(passport.current(self.school, "REG-NOT-HERE"))
