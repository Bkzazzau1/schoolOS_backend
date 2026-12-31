"""How one subject's total splits into continuous assessment and exam.

A card shows both as parts of the same total, the way Nigerian schools write it: CA 32 of 40, exam 45 of 60, total 77. Each
part's maximum comes from the weights the Teacher gave the assessments, so the two parts always add up to the total the card
already showed. Nothing here can change a total, an average, a grade or a position.
"""

from dataclasses import dataclass
from decimal import Decimal

from apps.assessments.models import AssessmentType

_TENTH = Decimal("0.1")
_ZERO = Decimal("0")
_HUNDRED = Decimal("100")


@dataclass(frozen=True)
class SubjectResult:
    """A part is None when the subject has no released score of that kind: "no exam yet" is never written as zero."""

    percent: Decimal | None = None
    ca_score: Decimal | None = None
    ca_maximum: Decimal | None = None
    exam_score: Decimal | None = None
    exam_maximum: Decimal | None = None
    included: int = 0


def subject_result(scores) -> SubjectResult:
    """`scores` are one student's released, entered scores in one class subject and term. Everything that is not an exam
    (tests, quizzes, practicals, projects) counts as continuous assessment."""
    sums = {True: _ZERO, False: _ZERO}
    weights = {True: _ZERO, False: _ZERO}
    included = 0
    for score in scores:
        assessment = score.assessment
        if assessment.maximum_score <= 0:
            continue
        is_exam = assessment.assessment_type == AssessmentType.EXAM
        sums[is_exam] += score.score / Decimal(assessment.maximum_score) * _HUNDRED * assessment.weight
        weights[is_exam] += assessment.weight
        included += 1

    total_weight = weights[True] + weights[False]
    if total_weight <= 0:
        return SubjectResult()
    percent = ((sums[True] + sums[False]) / total_weight).quantize(_TENTH)
    if weights[True] <= 0:
        return SubjectResult(percent=percent, ca_score=percent, ca_maximum=_HUNDRED, included=included)
    if weights[False] <= 0:
        return SubjectResult(percent=percent, exam_score=percent, exam_maximum=_HUNDRED, included=included)

    ca_maximum = (weights[False] / total_weight * _HUNDRED).quantize(_TENTH)
    exam_maximum = _HUNDRED - ca_maximum
    ca_score = (sums[False] / total_weight).quantize(_TENTH)
    # The exam is what is left of the total, so rounding never makes the printed parts disagree with it. When that would put
    # the exam a tenth over its own maximum, the tenth belongs to the CA.
    exam_score = min(percent - ca_score, exam_maximum)
    return SubjectResult(
        percent=percent,
        ca_score=percent - exam_score,
        ca_maximum=ca_maximum,
        exam_score=exam_score,
        exam_maximum=exam_maximum,
        included=included,
    )
