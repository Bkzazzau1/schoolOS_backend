"""Seal every question paper and bank question again under the newest vault key, after a key was added to the front
of BANKCONNECT_SECRET_KEYS. The old key can be dropped only after this (and the other features' own reseal commands)
has run."""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.papers import sealing
from apps.papers.models import BankQuestion, QuestionPaper


class Command(BaseCommand):
    help = "Seal question papers and bank questions again under the newest vault key."

    def handle(self, *args, **options):
        papers = questions = 0
        with transaction.atomic():
            for paper in QuestionPaper.objects.select_for_update().only("id", "sealed_content"):
                QuestionPaper.objects.filter(id=paper.id).update(sealed_content=sealing.reseal(paper.sealed_content))
                papers += 1
            for item in BankQuestion.objects.select_for_update().only("id", "sealed_question"):
                BankQuestion.objects.filter(id=item.id).update(sealed_question=sealing.reseal(item.sealed_question))
                questions += 1
        self.stdout.write(f"Sealed again: {papers} papers, {questions} bank questions.")
