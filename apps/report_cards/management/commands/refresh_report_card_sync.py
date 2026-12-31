from django.core.management.base import BaseCommand
from django.db import transaction

from apps.report_cards.models import ReportCard
from apps.report_cards.services import REPORT_CARD_ENTITY, publish_report_card_sync
from apps.sync.models import SyncRecord


class Command(BaseCommand):
    help = (
        "Rewrite each report card's synced copy from the card itself, so devices receive the fields added since it was "
        "last written (such as its session and grading key). Cards never synced, or removed, are left alone. Safe to "
        "run repeatedly: a card whose copy is already right keeps its version."
    )

    def handle(self, *args, **options):
        live = {
            (school_id, entity_id): version
            for school_id, entity_id, version in SyncRecord.objects.filter(
                entity_type=REPORT_CARD_ENTITY, deleted=False
            ).values_list("school_id", "entity_id", "version")
        }
        checked = changed = 0
        for card in ReportCard.objects.select_related("school").iterator():
            before = live.get((card.school_id, card.external_id))
            if before is None:
                continue
            with transaction.atomic():
                record = publish_report_card_sync(card)
            checked += 1
            if record.version != before:
                changed += 1
        self.stdout.write(self.style.SUCCESS(f"Report card copies checked: {checked}, rewritten: {changed}."))
