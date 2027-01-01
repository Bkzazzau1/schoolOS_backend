"""Question papers (docs/features/print.md section 10.1, docs/contracts/question-papers.md)."""

from django.db import models


class PaperState(models.TextChoices):
    DRAFT = "draft", "Draft"
    REVIEW = "review", "Waiting for review"
    APPROVED = "approved", "Approved"


class PaperKind(models.TextChoices):
    TEST = "test", "Test"
    EXAM = "exam", "Examination"
    ASSIGNMENT = "assignment", "Assignment"


class QuestionType(models.TextChoices):
    CHOICE = "choice", "Multiple choice"
    TRUE_FALSE = "true_false", "True or false"
    FILL = "fill", "Fill in the blank"
    SHORT = "short", "Short answer"
    MATCHING = "matching", "Matching"
    THEORY = "theory", "Theory"


#: The duty the owner gives in Jobs & Delegation to let someone approve question papers (apps/owner/jobs/constants.py).
APPROVE_DUTY = "papers.approve"

#: The screens (apps/access/catalog): the teacher's, where papers are set, and the owner's, where they are approved.
TEACHER_SCREEN = "teacher.question-papers"
OWNER_SCREEN = "owner.question-papers"

#: A picture in a question: a private media file, `ownerType` "question_paper", `ownerId` the paper's id.
PICTURE_OWNER = "question_paper"
PICTURE_CATEGORY = "question_picture"

#: How wide a picture prints, in millimetres.
PICTURE_WIDTHS_MM = {"small": 45, "medium": 85, "large": 170}

# Limits: a paper is a few pages, not a book.
MAX_SECTIONS = 10
MAX_QUESTIONS = 200
MAX_OPTIONS = 5
MIN_OPTIONS = 2
MAX_PARTS = 10
MAX_MATCHING_LEFT = 12
MAX_MATCHING_RIGHT = 15
MAX_TABLE_ROWS = 15
MAX_TABLE_COLUMNS = 8
MAX_LINES = 40
MAX_GRAPH_CM = 24
MAX_MARKS = 100
MAX_TEXT = 4000
MAX_SHORT_TEXT = 500
MAX_TITLE = 200
MAX_INSTRUCTIONS = 2000
MAX_MINUTES = 600
MAX_REASON = 1000

#: A question's own id inside the paper, chosen by the app.
LOCAL_ID = r"^[A-Za-z0-9_-]{1,40}$"

#: How long a piece of the question bank is kept from teachers other than its author: until the paper's exam has
#: been sat (the day after its exam date, or after its term ends).
BANK_LIST_LIMIT = 100
