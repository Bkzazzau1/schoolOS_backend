import uuid

from django.db import models

from apps.academics.models import AcademicClass, AcademicTerm, ClassSubject, CurriculumTopic, Subject
from apps.schools.models import Membership, School

from .constants import PaperKind, PaperState, QuestionType


class QuestionPaper(models.Model):
    """A test, examination or assignment a teacher sets for one class subject and term.

    The questions are kept sealed (`sealed_content`, with the vault key that also seals bank details, kept outside the
    database): a copy of the database alone does not show a paper. Papers are not synced records, so they never reach
    a pupil's device, nor a teacher's except while open. Marks are added up by the server (`total_marks`, in halves).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="question_papers")
    #: The app's own id for the "new paper" request, so sending it twice makes one paper.
    request_id = models.CharField(max_length=80)
    class_subject = models.ForeignKey(ClassSubject, on_delete=models.PROTECT, related_name="question_papers")
    term = models.ForeignKey(AcademicTerm, on_delete=models.PROTECT, related_name="question_papers")
    author = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="question_papers")
    kind = models.CharField(max_length=16, choices=PaperKind.choices, default=PaperKind.EXAM)
    title = models.CharField(max_length=200, blank=True)
    minutes = models.PositiveSmallIntegerField(default=60)
    instructions = models.TextField(blank=True)
    #: The day it is sat, if the teacher says: the question bank keeps its questions from other teachers until then.
    exam_date = models.DateField(null=True, blank=True)
    #: Bigger print, for younger pupils.
    large_type = models.BooleanField(default=False)
    sealed_content = models.BinaryField()
    total_halves = models.PositiveIntegerField(null=True, blank=True)
    question_count = models.PositiveSmallIntegerField(default=0)
    state = models.CharField(max_length=16, choices=PaperState.choices, default=PaperState.DRAFT)
    #: Goes up by one with every change, so two people never overwrite each other and an approval is of what was seen.
    version = models.PositiveIntegerField(default=1)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="reviewed_question_papers"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    #: Why the last reviewer sent it back (shown to the teacher while it is a draft again).
    return_reason = models.TextField(blank=True)
    discarded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "author", "request_id"], name="paper_request_uq"),
        ]
        indexes = [
            models.Index(fields=["school", "state"], name="paper_school_state_idx"),
            models.Index(fields=["author", "state"], name="paper_author_state_idx"),
        ]


class PaperEvent(models.Model):
    """What happened to a paper, and who did it: created, sent for review, taken back, approved, returned, opened
    again, discarded, and every time its PDF was made. Only ever added to."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    paper = models.ForeignKey(QuestionPaper, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=24)
    actor = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="question_paper_events")
    version = models.PositiveIntegerField()
    reason = models.TextField(blank=True)
    #: For a PDF: which one ("paper" or "scheme") and whether it was marked as a draft.
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["paper", "created_at"], name="paper_event_paper_idx")]


class BankQuestion(models.Model):
    """One question from an approved paper, kept for reuse (the question bank), sealed like the paper.

    Teachers of the same subject see it from `visible_from` (after the paper has been sat); its author sees it at
    once. The same question approved twice is kept once (`fingerprint`).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="bank_questions")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="bank_questions")
    academic_class = models.ForeignKey(AcademicClass, on_delete=models.PROTECT, related_name="bank_questions")
    topic = models.ForeignKey(
        CurriculumTopic, null=True, blank=True, on_delete=models.SET_NULL, related_name="bank_questions"
    )
    question_type = models.CharField(max_length=16, choices=QuestionType.choices)
    marks_halves = models.PositiveIntegerField(null=True, blank=True)
    sealed_question = models.BinaryField()
    fingerprint = models.CharField(max_length=64)
    source_paper = models.ForeignKey(QuestionPaper, on_delete=models.PROTECT, related_name="bank_questions")
    author = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="bank_questions")
    visible_from = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "subject", "fingerprint"], name="bank_question_uq"),
        ]
        indexes = [
            models.Index(fields=["school", "subject", "visible_from"], name="bank_subject_idx"),
        ]

