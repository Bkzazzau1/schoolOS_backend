from io import StringIO

from django.core.management import call_command

from apps.assessments.models import AssessmentType
from apps.report_cards.models import ReportCard
from apps.report_cards.services import REPORT_CARD_ENTITY, publish_report_card_sync
from apps.sync.models import SyncRecord

from .test_ca_exam_breakdown import CompiledCardFixture


class RefreshReportCardSyncTests(CompiledCardFixture):
    def setUp(self):
        super().setUp()
        self.score(AssessmentType.EXAM, 45, 60, "60")
        self.card = self.compile()
        publish_report_card_sync(ReportCard.objects.get(external_id=self.card["id"]))
        self.record = SyncRecord.objects.get(school=self.school, entity_type=REPORT_CARD_ENTITY, entity_id=self.card["id"])

    def refresh(self) -> str:
        out = StringIO()
        call_command("refresh_report_card_sync", stdout=out)
        return out.getvalue()

    def test_a_copy_written_before_the_new_fields_gets_them(self):
        old = {key: value for key, value in self.record.payload.items() if key not in ("session", "gradingKey")}
        SyncRecord.objects.filter(pk=self.record.pk).update(payload=old)
        self.assertIn("rewritten: 1", self.refresh())
        self.record.refresh_from_db()
        self.assertEqual(self.record.payload["session"], "2026/2027")
        self.assertEqual(self.record.payload["gradingKey"][0], {"grade": "A", "from": 70})
        self.assertEqual(self.record.version, 2)

    def test_a_copy_already_right_keeps_its_version(self):
        self.assertIn("checked: 1, rewritten: 0", self.refresh())
        self.record.refresh_from_db()
        self.assertEqual(self.record.version, 1)

    def test_a_removed_card_stays_removed(self):
        SyncRecord.objects.filter(pk=self.record.pk).update(deleted=True, payload={})
        self.assertIn("checked: 0", self.refresh())
        self.record.refresh_from_db()
        self.assertTrue(self.record.deleted)
        self.assertEqual(self.record.payload, {})
