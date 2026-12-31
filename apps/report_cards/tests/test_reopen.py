"""Correcting a released report card (docs/features/print.md 4.3): the owner or the administrator reopens it with a
reason; it is a draft again and goes through release like any other card; until then the pupil and their parents no
longer have it, and every printed copy stops being current at once."""

import uuid

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.academics.models import AcademicLifecycleStatus
from apps.assessments.models import AssessmentType
from apps.designs.models import IssuedDocument
from apps.report_cards.models import ReportCard, ReportCardState
from apps.report_cards.services import (
    REPORT_CARD_ENTITY,
    generate_report_card,
    publish_report_card_sync,
    release_report_card,
    submit_report_card,
)
from apps.schools.models import Membership, Role
from apps.students.models import GuardianLink
from apps.sync.models import SyncRecord

from .test_ca_exam_breakdown import CompiledCardFixture


class ReopenTests(CompiledCardFixture):
    def setUp(self):
        super().setUp()
        users = get_user_model().objects

        def member(email, role):
            return Membership.objects.create(
                user=users.create_user(email, "a-long-test-password-1"), school=self.school, role=role
            )

        self.owner = member("owner@brightgate.ng", Role.PROPRIETOR)
        self.principal = member("principal@brightgate.ng", Role.PRINCIPAL)
        self.parent = member("parent@brightgate.ng", Role.PARENT)
        self.other_parent = member("other@brightgate.ng", Role.PARENT)
        GuardianLink.objects.create(student=self.student, account_user=self.parent.user, name="Sani Bello", phone="08030000001")
        self.api = APIClient()
        self.mutation = 0
        self.score(AssessmentType.EXAM, 45, 60, "60")
        self.card_id = self.compile()["id"]
        self.release_again()

    def release_again(self):
        card = ReportCard.objects.get(external_id=self.card_id)
        if card.state == ReportCardState.DRAFT:
            generate_report_card(school=self.school, student=self.student, term=self.term, actor=self.administrator)
            submit_report_card(actor=self.administrator, external_id=self.card_id)
        release_report_card(actor=self.administrator, external_id=self.card_id)
        publish_report_card_sync(ReportCard.objects.get(external_id=self.card_id), actor=self.administrator)

    def record(self):
        return SyncRecord.objects.get(school=self.school, entity_type=REPORT_CARD_ENTITY, entity_id=self.card_id)

    def reopen(self, who=None, reason="Mathematics exam score was entered wrongly."):
        who = who or self.administrator
        self.mutation += 1
        self.api.force_authenticate(who.user)
        return self.api.post("/api/v1/sync/push/", {
            "id": f"m-{uuid.uuid4().hex[:8]}", "tenantId": str(self.school.id), "membershipId": str(who.id),
            "entityType": REPORT_CARD_ENTITY, "entityId": self.card_id, "operation": "update",
            "baseVersion": self.record().version,
            "payload": {"id": self.card_id, "action": "reopen", "reason": reason},
        }, format="json")

    def pull(self, who, since=0):
        self.api.force_authenticate(who.user)
        response = self.api.get("/api/v1/sync/pull/", {"school": str(self.school.id), "since": since})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def cards(self, page):
        return [r for r in page["records"] if r["entityType"] == REPORT_CARD_ENTITY]

    def issued(self, version):
        return IssuedDocument.objects.create(
            school=self.school, kind="report_card", subject_id=self.card_id, subject_version=version, design={},
            data={}, fingerprint=uuid.uuid4().hex, token=uuid.uuid4().hex, initials="A. B.", session="2026/2027",
            term="Term 1",
        )

    def test_the_administrator_or_the_owner_reopens_it_with_a_reason_and_it_is_a_draft_again(self):
        for who in (self.administrator, self.owner):
            before = ReportCard.objects.get(external_id=self.card_id).version
            response = self.reopen(who)
            self.assertEqual(response.status_code, 200, response.content)
            card = ReportCard.objects.get(external_id=self.card_id)
            self.assertEqual(card.state, ReportCardState.DRAFT)
            self.assertEqual(card.version, before + 1)
            self.assertIsNone(card.released_at)
            self.assertIsNone(card.submitted_at)
            event = card.events.order_by("-revision").first()
            self.assertEqual((event.action, event.comment, event.actor_membership_id),
                             ("reopened", "Mathematics exam score was entered wrongly.", who.id))
            payload = self.record().payload
            self.assertEqual(payload["state"], "draft")
            self.assertNotIn("reason", payload)
            self.release_again()

    def test_a_reason_is_needed(self):
        response = self.reopen(reason="   ")
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn("Say why", response.json()["message"])
        self.assertEqual(ReportCard.objects.get(external_id=self.card_id).state, ReportCardState.RELEASED)

    def test_only_a_released_card_is_reopened(self):
        self.assertEqual(self.reopen().status_code, 200)
        response = self.reopen()
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn("Only a released report card", response.json()["message"])

    def test_nobody_else_reopens_it(self):
        for who in (self.principal, self.parent):
            response = self.reopen(who)
            self.assertIn(response.status_code, (403, 422), response.content)
        self.assertEqual(ReportCard.objects.get(external_id=self.card_id).state, ReportCardState.RELEASED)

    def test_a_card_in_a_closed_term_stays_as_it_is(self):
        self.term.status = AcademicLifecycleStatus.CLOSED
        self.term.save(update_fields=["status"])
        response = self.reopen()
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn("closed academic term", response.json()["message"])

    def test_the_familys_devices_drop_it_until_the_corrected_card_is_released(self):
        first = self.pull(self.parent)
        self.assertEqual([r["payload"]["state"] for r in self.cards(first)], ["released"])
        other_first = self.pull(self.other_parent)

        self.assertEqual(self.reopen().status_code, 200)
        later = self.pull(self.parent, since=first["cursor"])
        self.assertEqual([(r["entityId"], r["deleted"], r["payload"]) for r in self.cards(later)], [(self.card_id, True, {})])
        # Another family hears nothing about it, as before.
        self.assertEqual(self.cards(self.pull(self.other_parent, since=other_first["cursor"])), [])
        # The school's own people still see the draft, to correct it.
        self.assertEqual([r["payload"]["state"] for r in self.cards(self.pull(self.administrator))], ["draft"])

        self.release_again()
        again = self.pull(self.parent, since=later["cursor"])
        self.assertEqual([(r["deleted"], r["payload"]["state"]) for r in self.cards(again)], [(False, "released")])

    def test_a_card_never_released_is_not_announced_to_the_family(self):
        ReportCard.objects.filter(external_id=self.card_id).update(state=ReportCardState.DRAFT)
        record = self.record()
        record.save()  # a change the family would pull
        self.assertEqual(self.cards(self.pull(self.parent)), [])

    def test_every_printed_copy_stops_being_current_at_once(self):
        version = ReportCard.objects.get(external_id=self.card_id).version
        copy = self.issued(version)
        older = self.issued(version - 1)
        IssuedDocument.objects.filter(pk=older.pk).update(status=IssuedDocument.Status.REPLACED)
        self.assertEqual(self.reopen().status_code, 200)
        copy.refresh_from_db()
        self.assertEqual(copy.status, IssuedDocument.Status.REPLACED)
        self.assertIsNotNone(copy.status_changed_at)
