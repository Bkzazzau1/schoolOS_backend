from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.access.models import MembershipActivity
from apps.academics.models import AcademicClass, ClassSubject
from apps.notifications.models import Notification
from apps.papers import media_owner
from apps.papers.models import BankQuestion, PaperEvent, QuestionPaper
from apps.schools.models import Role

from .base import NORTH, PapersTestCase, choice, paper_content


class SettingPapersTests(PapersTestCase):
    def test_a_teacher_sets_a_paper_for_a_subject_they_teach(self):
        paper = self.new_paper()
        self.assertEqual(paper["state"], "draft")
        self.assertEqual(paper["subject"]["name"], "Mathematics")
        self.assertEqual(paper["totalMarks"], 8)
        self.assertEqual(paper["questionCount"], 4)
        self.assertEqual(paper["problems"], [])
        self.assertTrue(paper["may"]["edit"])
        again = self.post("", {"requestId": "req-1", "classSubjectId": str(self.jss_maths.id), "termId": str(self.term.id)})
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["id"], paper["id"])
        self.assertEqual(QuestionPaper.objects.count(), 1)

    def test_not_for_a_subject_they_do_not_teach(self):
        response = self.post("", {"requestId": "x", "classSubjectId": str(self.jss_english.id), "termId": str(self.term.id)})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "not_your_subject")
        for who in (self.principal, self.owner):
            response = self.post("", {"requestId": "y", "classSubjectId": str(self.jss_maths.id),
                                      "termId": str(self.term.id)}, who=who)
            self.assertEqual(response.status_code, 422, who.role)

    def test_people_with_nothing_to_do_with_papers_are_refused(self):
        for role in ("administrator", "accountant", "parent", "student"):
            with self.subTest(role=role):
                self.assertEqual(self.get("", who=self.members[role]).status_code, 403)

    def test_the_owner_can_take_the_screen_away(self):
        MembershipActivity.objects.create(membership=self.teacher, activity="teacher.question-papers",
                                          effect=MembershipActivity.Effect.BLOCK, set_by=self.owner)
        self.assertEqual(self.get("").status_code, 403)

    def test_the_questions_are_sealed_in_the_database(self):
        paper = self.new_paper(content=paper_content({"id": "s", "questions": [choice("A secret question?")]}))
        stored = bytes(QuestionPaper.objects.get(id=paper["id"]).sealed_content)
        self.assertNotIn(b"secret", stored)
        self.assertEqual(self.detail(paper)["content"]["sections"][0]["questions"][0]["text"], "A secret question?")

    @override_settings(BANKCONNECT_SECRET_KEYS=[])
    def test_no_paper_is_kept_without_the_vault(self):
        response = self.post("", {"requestId": "v", "classSubjectId": str(self.jss_maths.id), "termId": str(self.term.id)})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "vault_unavailable")

    def test_saving_needs_the_version_that_was_opened(self):
        paper = self.new_paper()
        saved = self.act(paper, "save", {"title": "Mid-term test", "kind": "test"})
        self.assertEqual(saved["title"], "Mid-term test")
        self.assertEqual(saved["version"], paper["version"] + 1)
        stale = self.post(f"{paper['id']}/save/", {"version": paper["version"], "title": "Old"})
        self.assertEqual(stale.status_code, 422)
        self.assertEqual(stale.json()["code"], "changed")

    def test_nursery_papers_start_in_large_print(self):
        nursery = AcademicClass.objects.create(school=self.school, code="N1", name="Nursery 1", section="Nursery",
                                               level_order=1)
        subject = ClassSubject.objects.create(session=self.session, academic_class=nursery, subject=self.maths)
        self.teach(self.teacher, subject)
        self.assertTrue(self.new_paper(subject)["largeType"])
        self.assertFalse(self.new_paper()["largeType"])

    def test_choices_are_the_class_subjects_taught_with_their_terms_and_topics(self):
        found = self.get("choices/").json()
        self.assertTrue(found["canSet"])
        names = [(row["class"]["name"], row["subject"]["name"]) for row in found["classSubjects"]]
        self.assertEqual(names, [("JSS 1A", "Mathematics"), ("Primary 5A", "Mathematics")])
        jss = found["classSubjects"][0]
        self.assertEqual([t["name"] for t in jss["terms"]], ["First Term"])
        self.assertEqual([t["title"] for t in jss["topics"]], ["Simple equations"])
        self.assertFalse(self.get("choices/", who=self.principal).json()["canSet"])


class ReviewTests(PapersTestCase):
    def test_an_unfinished_paper_cannot_go_for_review(self):
        paper = self.new_paper(content=paper_content({"id": "s", "questions": [choice(answer=None)]}))
        response = self.post(f"{paper['id']}/submit/", {"version": paper["version"]})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "not_ready")
        self.assertIn("choose the right option", response.json()["problems"][0])

    def test_sent_for_review_the_reviewers_are_told_without_the_subject(self):
        paper = self.new_paper()
        sent = self.act(paper, "submit")
        self.assertEqual(sent["state"], "review")
        self.assertFalse(sent["may"]["edit"])
        told = Notification.objects.filter(kind="question_paper_review")
        self.assertEqual({n.recipient_id for n in told}, {self.owner.id, self.principal.id})
        for notice in told:
            self.assertNotIn("Mathematics", notice.title + notice.message)
            self.assertNotIn("JSS", notice.title + notice.message)

    def test_who_sees_a_paper(self):
        jss = self.new_paper()
        primary = self.new_paper(self.primary_maths)
        # A draft: only its teacher.
        for who in (self.owner, self.principal, self.other_teacher):
            self.assertEqual(self.get(f"{jss['id']}/", who=who).status_code, 404)
        self.act(jss, "submit")
        self.act(primary, "submit")
        self.assertEqual(self.get(f"{jss['id']}/", who=self.principal).status_code, 200)
        self.assertEqual(self.get(f"{primary['id']}/", who=self.principal).status_code, 404)
        self.assertEqual(self.get(f"{primary['id']}/", who=self.owner).status_code, 200)
        review = {p["id"] for p in self.get("", who=self.principal, params={"view": "review"}).json()["papers"]}
        self.assertEqual(review, {jss["id"]})
        self.assertEqual(self.get("", who=self.admin).status_code, 403)

    def test_the_principal_approves_secondary_papers_only(self):
        jss = self.new_paper()
        primary = self.new_paper(self.primary_maths)
        self.act(jss, "submit")
        self.act(primary, "submit")
        approved = self.act(jss, "approve", who=self.principal)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["reviewedBy"], "principal@school.ng")  # a test login has no name
        self.assertEqual(self.post(f"{primary['id']}/approve/", {"version": 2}, who=self.principal).status_code, 404)
        self.assertTrue(Notification.objects.filter(kind="question_paper_approved", recipient=self.teacher).exists())

    def test_a_section_head_reviews_their_own_stage(self):
        head = self.admin
        self.job(head, role="sectionHead", section_id="primary")
        jss, primary = self.new_paper(), self.new_paper(self.primary_maths)
        self.act(jss, "submit")
        self.act(primary, "submit")
        self.assertEqual(self.act(primary, "approve", who=head)["state"], "approved")
        self.assertEqual(self.get(f"{jss['id']}/", who=head).status_code, 404)

    def test_the_duty_to_approve_and_a_campus_limit(self):
        checker = self.member(Role.TEACHER, "checker@school.ng")
        self.job(checker, duties=["papers.approve"], campus_id=NORTH)
        jss, primary = self.new_paper(), self.new_paper(self.primary_maths)
        self.act(jss, "submit")
        self.act(primary, "submit")
        self.assertEqual(self.get(f"{jss['id']}/", who=checker).status_code, 404)  # the South campus
        self.assertEqual(self.act(primary, "approve", who=checker)["state"], "approved")

    def test_nobody_approves_their_own_paper(self):
        self.job(self.teacher, duties=["papers.approve"])
        paper = self.new_paper()
        self.act(paper, "submit")
        detail = self.detail(paper)
        self.assertFalse(detail["may"]["approve"])
        self.assertEqual(self.post(f"{paper['id']}/approve/", {"version": detail["version"]}).status_code, 422)

    def test_approval_is_of_the_version_the_reviewer_saw(self):
        paper = self.new_paper()
        self.act(paper, "submit")
        seen = self.detail(paper, who=self.owner)["version"]
        self.act(paper, "withdraw")
        self.act(paper, "save", {"title": "Changed"})
        self.act(paper, "submit")
        response = self.post(f"{paper['id']}/approve/", {"version": seen}, who=self.owner)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "changed")

    def test_sent_back_with_a_reason(self):
        paper = self.new_paper()
        self.act(paper, "submit")
        self.assertEqual(self.post(f"{paper['id']}/return/", {"version": 2}, who=self.owner).status_code, 422)
        back = self.act(paper, "return", {"reason": "Question 2 has two right answers."}, who=self.owner)
        self.assertEqual(set(back), {"id", "state", "version"})
        self.assertEqual(back["state"], "draft")
        mine = self.detail(paper)
        self.assertEqual(mine["returnReason"], "Question 2 has two right answers.")
        self.assertTrue(mine["may"]["edit"])
        self.assertTrue(Notification.objects.filter(kind="question_paper_returned", recipient=self.teacher).exists())
        self.act(paper, "submit")
        self.assertEqual(self.detail(paper)["returnReason"], "")

    def test_an_approved_paper_is_locked_until_opened_again(self):
        paper = self.approved()
        locked = self.post(f"{paper['id']}/save/", {"version": paper["version"], "title": "x"})
        self.assertEqual(locked.status_code, 422)
        self.assertEqual(locked.json()["code"], "locked")
        self.assertEqual(self.post(f"{paper['id']}/reopen/", {}, who=self.owner).status_code, 422)  # needs a reason
        reopened = self.act(paper, "reopen")
        self.assertEqual(reopened["state"], "draft")
        self.assertTrue(reopened["may"]["edit"])
        self.assertEqual(list(PaperEvent.objects.filter(paper_id=paper["id"]).order_by("created_at")
                              .values_list("action", flat=True)), ["created", "submitted", "approved", "reopened"])

    def test_a_discarded_draft_is_gone_from_view(self):
        paper = self.new_paper()
        self.assertEqual(self.act(paper, "discard"), {"id": paper["id"], "discarded": True})
        self.assertEqual(self.get(f"{paper['id']}/").status_code, 404)
        self.assertEqual(self.get("").json()["papers"], [])

    def test_another_school_never_sees_it(self):
        paper = self.new_paper()
        self.act(paper, "submit")
        self.client.force_authenticate(self.other_owner.user)
        response = self.client.get(f"/api/v1/schools/{self.other_school.id}/papers/{paper['id']}/",
                                   {"membership": str(self.other_owner.id)})
        self.assertEqual(response.status_code, 404)


class BankTests(PapersTestCase):
    def setUp(self):
        super().setUp()
        self.jss_b = AcademicClass.objects.create(school=self.school, code="JSS1B", name="JSS 1B", section="Secondary",
                                                  level_order=7)
        self.teach(self.other_teacher, ClassSubject.objects.create(session=self.session, academic_class=self.jss_b,
                                                                   subject=self.maths))

    def test_approved_questions_go_into_the_bank_once(self):
        self.approved()
        self.assertEqual(BankQuestion.objects.count(), 4)
        self.approved()  # the same questions again
        self.assertEqual(BankQuestion.objects.count(), 4)
        self.assertNotIn(b"What is", bytes(BankQuestion.objects.first().sealed_question))

    def test_other_teachers_see_them_only_after_the_exam(self):
        self.approved(examDate=(timezone.localdate() + timedelta(days=3)).isoformat())
        mine = self.get("bank/", params={"subjectId": str(self.maths.id)}).json()["questions"]
        self.assertEqual(len(mine), 4)
        self.assertTrue(all(q["mine"] for q in mine))
        self.assertEqual(self.get("bank/", who=self.other_teacher).json()["questions"], [])
        BankQuestion.objects.update(visible_from=timezone.localdate())
        theirs = self.get("bank/", who=self.other_teacher, params={"type": "choice"}).json()["questions"]
        self.assertEqual(len(theirs), 2)
        self.assertEqual(theirs[0]["subject"]["name"], "Mathematics")
        found = self.get("bank/", who=self.other_teacher, params={"q": "prime"}).json()["questions"]
        self.assertEqual([q["question"]["text"] for q in found], ["Pick the prime."])

    def test_teachers_of_other_subjects_do_not_see_them(self):
        self.approved()
        BankQuestion.objects.update(visible_from=timezone.localdate() - timedelta(days=1))
        english = self.member(Role.TEACHER, "english@school.ng")
        self.teach(english, self.jss_english)
        self.assertEqual(self.get("bank/", who=english).json()["questions"], [])

    def test_opening_a_paper_again_takes_its_questions_out(self):
        paper = self.approved()
        self.act(paper, "reopen")
        self.assertEqual(BankQuestion.objects.count(), 0)


class PdfAndPictureTests(PapersTestCase):
    def setUp(self):
        super().setUp()
        for target, value in (("apps.designs.shared.html_to_pdf", b"%PDF-1.7 test"),):
            patch = mock.patch(target, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        render = mock.patch("apps.designs.shared.render", return_value=mock.Mock(pages=[1, 2]))
        self.rendered = render.start()
        self.addCleanup(render.stop)

    def pdf(self, paper, part="paper", who=None):
        who = who or self.teacher
        self.client.force_authenticate(who.user)
        return self.client.get(self.url(f"{paper['id']}/pdf/"), {"membership": str(who.id), "part": part})

    def test_the_teacher_downloads_a_draft_and_it_is_recorded(self):
        paper = self.new_paper(content=paper_content({"id": "s", "questions": [choice("Plain words only")]}))
        response = self.pdf(paper)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("DRAFT", response["Content-Disposition"])
        event = PaperEvent.objects.get(paper_id=paper["id"], action="pdf")
        self.assertEqual(event.detail, {"part": "paper", "draft": True})
        self.assertEqual(self.pdf(paper, part="answers").status_code, 422)

    def test_nobody_else_downloads_a_draft(self):
        paper = self.new_paper()
        self.assertEqual(self.pdf(paper, who=self.owner).status_code, 404)

    def test_maths_needs_ziamath_on_the_server(self):
        paper = self.new_paper()
        with mock.patch("apps.papers.maths._ziamath", side_effect=__import__("apps.papers.maths").papers.maths.MathsUnavailable("no")):
            from apps.papers import maths

            maths.draw.cache_clear()
            response = self.pdf(paper, part="scheme")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "maths_unavailable")

    def test_pictures_belong_to_the_paper_and_only_its_teacher_adds_them(self):
        paper = self.new_paper()
        self.assertTrue(media_owner.can_contribute(self.teacher, paper["id"]))
        self.assertTrue(media_owner.can_view(self.teacher, paper["id"]))
        self.assertFalse(media_owner.can_view(self.owner, paper["id"]))
        self.act(paper, "submit")
        self.assertFalse(media_owner.can_contribute(self.teacher, paper["id"]))
        self.assertTrue(media_owner.can_view(self.owner, paper["id"]))
        self.assertFalse(media_owner.can_view(self.other_teacher, paper["id"]))

    def test_a_missing_picture_stops_the_paper_going_for_review(self):
        question = choice(picture={"asset": "0b0f9d7e-5d1c-4d0e-9d55-6f0c2b1a3e44", "size": "small"})
        paper = self.new_paper(content=paper_content({"id": "s", "questions": [question]}))
        self.assertTrue(any("picture" in p for p in paper["problems"]))
        self.assertEqual(self.post(f"{paper['id']}/submit/", {"version": paper["version"]}).status_code, 422)
