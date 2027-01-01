"""Who signs lesson plans, signing with one's own signature, and returning a plan (docs/contracts/lesson-plan-signing.md)."""

from apps.lesson_delivery import access, signatures
from apps.lesson_delivery.constants import RETURNED_KIND, SIGNED_KIND, WAITING_KIND
from apps.lesson_delivery.models import LessonPlanReview, LessonPlanState
from apps.media.models import MediaAsset
from apps.notifications.models import Notification
from apps.schools.models import Role
from apps.sync import registry
from apps.sync.models import SyncRecord

from .base import NORTH, LessonPlansTestCase, as_base64, drawn_signature


class WhoSignsTests(LessonPlansTestCase):
    def test_a_primary_plan_goes_to_the_primary_head_teacher_and_the_owner_not_the_principal(self):
        head = self.head_teacher("primary")
        secondary_head = self.head_teacher("secondary", email="head2@school.ng")
        plan = self.plan(self.primary_maths)
        self.assertTrue(access.may_sign(head, plan))
        self.assertTrue(access.may_sign(self.owner, plan))
        self.assertFalse(access.may_sign(self.principal, plan))
        self.assertFalse(access.may_sign(secondary_head, plan))
        self.assertEqual({m.id for m in access.signers(plan)}, {head.id, self.owner.id})

    def test_a_secondary_plan_goes_to_the_principal_the_secondary_head_and_the_owner(self):
        head = self.head_teacher("secondary")
        primary_head = self.head_teacher("primary", email="head2@school.ng")
        plan = self.plan(self.jss_maths)
        self.assertTrue(access.may_sign(self.principal, plan))
        self.assertTrue(access.may_sign(head, plan))
        self.assertFalse(access.may_sign(primary_head, plan))
        self.assertEqual({m.id for m in access.signers(plan)}, {head.id, self.owner.id, self.principal.id})

    def test_nobody_else_signs(self):
        plan = self.plan(self.primary_maths)
        for person in (self.admin, self.other_teacher, self.members["accountant"], self.members["parent"],
                       self.members["staff"]):
            self.assertFalse(access.may_sign(person, plan), person.role)
            self.assertFalse(access.may_sign_any(person), person.role)

    def test_the_duty_lets_someone_sign_within_their_stage_if_they_have_one(self):
        anyone = self.member(Role.ADMINISTRATOR, "vp@school.ng")
        self.job(anyone, duties=["lessonplans.sign"], title="Vice Principal Academics")
        self.assertTrue(access.may_sign(anyone, self.plan(self.primary_maths)))
        self.assertTrue(access.may_sign(anyone, self.plan(self.jss_maths)))
        self.assertEqual(access.title_of(anyone), "Vice Principal Academics")

    def test_a_section_head_signs_with_their_stage_title(self):
        SyncRecord.objects.create(
            school=self.school, entity_type="academic_section", entity_id="nursery",
            payload={"id": "nursery", "name": "Nursery", "stage": "Nursery", "leaderTitle": "Head Teacher"},
        )
        nursery_head = self.member(Role.TEACHER, "nursery@school.ng")
        self.job(nursery_head, role="sectionHead", section_id="nursery", title="Head Teacher")
        self.assertEqual(access.title_of(nursery_head), "Head of Nursery")

        # An old "Head of section" job: Primary's head is the Headmistress the owner named for the section.
        primary = SyncRecord.objects.get(school=self.school, entity_type="academic_section", entity_id="primary")
        primary.payload = {**primary.payload, "leaderTitle": "Headmistress", "leaderName": "Mrs Aisha Bello"}
        primary.save()
        head = self.member(Role.TEACHER, "primaryhead@school.ng")
        self.job(head, role="sectionHead", section_id="primary", title="Head of section", name="Mrs Aisha Bello")
        self.assertEqual(access.title_of(head), "Headmistress")

        # Someone else heading Primary under the old title is its Head of Primary; a title the owner chose is kept.
        other = self.member(Role.TEACHER, "other@school.ng")
        self.job(other, role="sectionHead", section_id="primary", title="Head of section")
        self.assertEqual(access.title_of(other), "Head of Primary")
        chosen = self.member(Role.TEACHER, "chosen@school.ng")
        self.job(chosen, role="sectionHead", section_id="primary", title="Headmaster")
        self.assertEqual(access.title_of(chosen), "Headmaster")

    def test_nobody_signs_their_own_plan(self):
        head = self.head_teacher("primary", role=Role.TEACHER)
        from django.utils import timezone

        from apps.academics.models import TeachingAssignment

        TeachingAssignment.objects.filter(class_subject=self.primary_maths).update(ended_at=timezone.now())
        self.teach(head, self.primary_maths)  # the head teaches this lesson from now on
        own = self.plan(self.primary_maths, day=3, who=head)
        self.assertFalse(access.may_sign(head, own))
        self.assertTrue(access.may_sign(self.owner, own))
        self.assertNotIn(head.id, {m.id for m in access.signers(own)})

    def test_a_campus_limit_keeps_a_signer_to_their_campus(self):
        vp = self.member(Role.ADMINISTRATOR, "vp@school.ng")
        self.job(vp, duties=["lessonplans.sign"], campus_id=NORTH)
        self.assertTrue(access.may_sign(vp, self.plan(self.primary_maths)))
        self.assertFalse(access.may_sign(vp, self.plan(self.jss_maths)))

    def test_the_signing_list_shows_only_plans_this_person_signs(self):
        head = self.head_teacher("primary")
        primary = self.plan(self.primary_maths)
        self.plan(self.jss_maths)
        self.plan(self.primary_maths, day=3, submit=False)  # a draft waits for nobody
        response = self.get("signing/", head)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([p["id"] for p in response.json()["plans"]], [str(primary.id)])
        self.assertFalse(response.json()["hasSignature"])
        self.assertEqual(self.get("signing/", self.other_teacher).status_code, 403)
        self.assertEqual(self.get("signing/", self.admin).status_code, 403)

    def test_a_signer_cannot_open_a_draft_or_another_stage(self):
        head = self.head_teacher("primary")
        draft = self.plan(self.primary_maths, submit=False)
        secondary = self.plan(self.jss_maths)
        self.assertEqual(self.get(f"{draft.id}/", head).status_code, 404)
        self.assertEqual(self.get(f"{secondary.id}/", head).status_code, 404)
        self.assertEqual(self.get(f"{draft.id}/", self.teacher).status_code, 200)
        self.assertEqual(self.get(f"{secondary.id}/", self.other_teacher).status_code, 404)


class SigningTests(LessonPlansTestCase):
    def test_signing_needs_a_signature_on_file(self):
        head = self.head_teacher("primary")
        plan = self.plan(self.primary_maths)
        body = self.decide(plan, "sign", head, status=422)
        self.assertEqual(body["code"], "no_signature")
        plan.refresh_from_db()
        self.assertEqual(plan.state, LessonPlanState.SUBMITTED)

    def test_signing_approves_the_plan_with_the_signature_name_and_title_frozen(self):
        head = self.head_teacher("primary")
        self.sign_with(head)
        used = signatures.current(head)
        plan = self.plan(self.primary_maths)
        body = self.decide(plan, "sign", head)
        self.assertEqual(body["state"], "approved")
        self.assertTrue(body["signed"])
        self.assertEqual(body["signedTitle"], "Head Teacher")
        self.assertEqual(body["signedBy"], head.user.email)
        self.assertEqual(body["history"][0]["decision"], "signed")
        review = LessonPlanReview.objects.get(plan=plan)
        self.assertEqual(review.signature_id, used.id)
        # A new signature later does not change a plan already signed.
        self.sign_with(head, drawn_signature(size=(500, 180)))
        review.refresh_from_db()
        self.assertEqual(review.signature_id, used.id)
        self.assertNotEqual(signatures.current(head).id, used.id)

    def test_the_teacher_sees_who_signed_in_their_synced_plan_and_is_told(self):
        self.sign_with(self.principal)
        plan = self.plan(self.jss_maths)
        self.decide(plan, "sign", self.principal)
        payload = SyncRecord.objects.get(school=self.school, entity_type="teacher_lesson_plan",
                                         entity_id=plan.external_id).payload
        self.assertEqual(payload["state"], "approved")
        self.assertTrue(payload["signed"])
        self.assertEqual(payload["signedTitle"], "Principal")
        self.assertEqual(payload["reviewerName"], self.principal.user.email)
        told = Notification.objects.get(recipient=self.teacher, kind=SIGNED_KIND)
        self.assertIn("JSS 1A Mathematics", told.message)

    def test_returning_needs_a_comment_and_tells_the_teacher(self):
        head = self.head_teacher("primary")
        plan = self.plan(self.primary_maths)
        self.assertEqual(self.decide(plan, "return", head, status=422)["code"], "comment_needed")
        body = self.decide(plan, "return", head, comment="Add a plenary.")
        self.assertEqual(body["state"], "needsChanges")
        self.assertFalse(body["signed"])
        self.assertEqual(body["reviewerName"], head.user.email)
        told = Notification.objects.get(recipient=self.teacher, kind=RETURNED_KIND)
        self.assertIn("Add a plenary.", told.message)
        self.assertEqual(LessonPlanReview.objects.get(plan=plan).signature_id, None)

    def test_a_changed_plan_cannot_be_signed_from_an_old_read(self):
        head = self.head_teacher("primary")
        self.sign_with(head)
        plan = self.plan(self.primary_maths)
        self.assertEqual(self.decide(plan, "sign", head, status=422, version=plan.version + 5)["code"], "changed")

    def test_the_same_request_twice_signs_once(self):
        head = self.head_teacher("primary")
        self.sign_with(head)
        plan = self.plan(self.primary_maths)
        self.decide(plan, "sign", head, requestId="same-1")
        again = self.decide(plan, "sign", head, requestId="same-1")
        self.assertEqual(again["state"], "approved")
        self.assertEqual(LessonPlanReview.objects.filter(plan=plan).count(), 1)

    def test_a_signed_plan_is_not_signed_again_and_others_may_not_sign(self):
        head = self.head_teacher("primary")
        self.sign_with(head)
        self.sign_with(self.principal)
        plan = self.plan(self.primary_maths)
        self.assertEqual(self.decide(plan, "sign", self.principal, status=404)["code"], "not_found")
        self.decide(plan, "sign", head)
        self.assertEqual(self.decide(plan, "sign", head, status=422)["code"], "locked")

    def test_a_returned_plan_resubmitted_waits_again_and_signers_are_told_once(self):
        head = self.head_teacher("primary")
        plan = self.plan(self.primary_maths)
        self.assertEqual(Notification.objects.filter(recipient=head, kind=WAITING_KIND).count(), 1)
        self.plan(self.primary_maths, day=3)  # a second plan while the first message is unread
        self.assertEqual(Notification.objects.filter(recipient=head, kind=WAITING_KIND).count(), 1)
        self.decide(plan, "return", head, comment="More detail.")
        from apps.lesson_delivery import services

        with self.captureOnCommitCallbacks(execute=True):
            services.upsert_plan(membership=self.teacher, payload={
                "id": plan.external_id, "timetableEntryId": plan.timetable_entry.external_id,
                "lessonDate": plan.lesson_date.isoformat(), "topicId": str(plan.curriculum_topic_id),
                "action": "submit", "objectives": "Better.", "starter": "", "activities": "More detail.",
                "assessment": "Quiz.", "resources": "",
            })
        plan.refresh_from_db()
        self.assertEqual(plan.state, LessonPlanState.SUBMITTED)
        self.assertEqual(plan.review_comment, "")
        self.assertIn(str(plan.id), [p["id"] for p in self.get("signing/", head).json()["plans"]])

    def test_the_principals_sync_approval_still_works_and_needs_a_signature(self):
        plan = self.plan(self.jss_maths)
        body = {"id": "REV-1", "planId": plan.external_id, "planVersion": plan.version, "decision": "approved",
                "comment": ""}
        self.rejected(self.push("lesson_plan_review", "REV-1", body, who=self.principal), "Add your signature first")
        self.sign_with(self.principal)
        self.ok(self.push("lesson_plan_review", "REV-1", body, who=self.principal))
        plan.refresh_from_db()
        self.assertEqual(plan.state, LessonPlanState.APPROVED)
        stored = self.stored("lesson_plan_review", "REV-1").payload
        self.assertTrue(stored["signed"])
        self.assertEqual(stored["signerTitle"], "Principal")

    def test_a_head_teacher_may_sign_through_sync_too_but_not_another_stage(self):
        head = self.head_teacher("primary")
        self.sign_with(head)
        secondary = self.plan(self.jss_maths)
        body = {"id": "REV-2", "planId": secondary.external_id, "planVersion": secondary.version,
                "decision": "approved", "comment": ""}
        self.rejected(self.push("lesson_plan_review", "REV-2", body, who=head), "You do not sign")
        self.rejected(self.push("lesson_plan_review", "REV-3", {**body, "id": "REV-3"}, who=self.other_teacher))

    def test_review_records_reach_only_the_people_who_sign_that_stage(self):
        head = self.head_teacher("primary")
        self.sign_with(self.principal)
        plan = self.plan(self.jss_maths)
        self.decide(plan, "sign", self.principal)
        record = SyncRecord.objects.get(school=self.school, entity_type="lesson_plan_review")
        handler = registry.get("lesson_plan_review")
        self.assertIsNotNone(handler.visible(self.principal, record.payload))
        self.assertIsNotNone(handler.visible(self.owner, record.payload))
        self.assertIsNone(handler.visible(head, record.payload))
        self.assertIsNone(handler.visible(self.other_teacher, record.payload))


class SignatureTests(LessonPlansTestCase):
    def test_a_drawn_signature_is_kept_cropped_and_private(self):
        head = self.head_teacher("primary")
        self.assertFalse(self.get("signature/", head).json()["hasSignature"])
        response = self.post("signature/", {"picture": as_base64(drawn_signature())}, head)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body["hasSignature"])
        self.assertTrue(body["picture"].startswith("data:image/png;base64,"))
        asset = MediaAsset.objects.get(owner_type="staff_signature", owner_id=str(head.id))
        self.assertEqual(asset.visibility, "private")
        self.assertEqual(asset.mime_type, "image/png")
        from apps.media import registry as media_registry

        kind = media_registry.get("staff_signature")
        self.assertFalse(kind.can_view(head, str(head.id)))
        self.assertFalse(kind.can_contribute(head, str(head.id)))

    def test_a_photo_on_paper_becomes_ink_on_a_clear_page(self):
        import io

        from PIL import Image

        cleaned = signatures.clean(drawn_signature(see_through=False))
        with Image.open(io.BytesIO(cleaned)) as picture:
            self.assertEqual(picture.mode, "RGBA")
            corner = picture.getpixel((1, 1))
            self.assertEqual(corner[3], 0)
            self.assertLess(picture.width, 600)

    def test_only_someone_who_signs_keeps_a_signature(self):
        response = self.post("signature/", {"picture": as_base64(drawn_signature())}, self.teacher)
        self.assertEqual(response.status_code, 403)

    def test_a_blank_or_wrong_picture_is_refused(self):
        import io

        from PIL import Image

        blank = io.BytesIO()
        Image.new("RGBA", (400, 150), (0, 0, 0, 0)).save(blank, format="PNG")
        head = self.head_teacher("primary")
        for picture, code in ((as_base64(blank.getvalue()), "empty"), (as_base64(b"GIF89a not really"), "not_a_picture"),
                              ("***", "rejected")):
            response = self.post("signature/", {"picture": picture}, head)
            self.assertEqual(response.status_code, 422, response.content)
            self.assertEqual(response.json()["code"], code)
