"""The pupil a design is previewed with: a long name with Hausa and Yoruba letters, twenty subjects with CA and exam,
and long comments - so a design that would cut anything off shows it before it is published."""

from .sources import ReportCardData, SubjectLine

_SUBJECTS = (
    ("English Language", 24, 52), ("Mathematics", 27, 61), ("Basic Science and Technology", 22, 48),
    ("Social Studies", 25, 50), ("Civic Education", 28, 57), ("Hausa Language", 29, 62),
    ("Yorùbá Language", 21, 44), ("Christian Religious Studies", 26, 55), ("Islamic Studies", 27, 58),
    ("Agricultural Science", 19, 41), ("Home Economics", 23, 49), ("Computer Studies", 30, 66),
    ("Physical and Health Education", 25, 53), ("Cultural and Creative Arts", 24, 51), ("French", 14, 33),
    ("Business Studies", 22, 47), ("Basic Technology", 20, 45), ("Security Education", 26, 54),
    ("History", 23, 50), ("Quantitative Reasoning and Verbal Reasoning", 28, 59),
)


def _grade(percent: float) -> str:
    for lowest, grade in ((70, "A"), (60, "B"), (50, "C"), (45, "D"), (40, "E")):
        if percent >= lowest:
            return grade
    return "F"


def report_card(section: str = "Secondary") -> ReportCardData:
    subjects = tuple(
        SubjectLine(subject=name, percent=float(ca + exam), grade=_grade(ca + exam),
                    ca_score=float(ca), ca_maximum=30.0, exam_score=float(exam), exam_maximum=70.0)
        for name, ca, exam in _SUBJECTS
    )
    average = sum(s.percent for s in subjects) / len(subjects)
    return ReportCardData(
        id="SAMPLE",
        state="released",
        version=1,
        student_name="Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀",
        student_code="SAMPLE",
        admission_number="SKG/2026/0001",
        class_name="JSS 2 Gold",
        section=section,
        term="First Term",
        session="2026/2027",
        subjects=subjects,
        overall_average=round(average, 2),
        overall_grade=_grade(average),
        class_position=3,
        class_size=42,
        attendance_percent=96,
        class_teacher_comment=(
            "Ƙasimu is a hardworking and respectful pupil who takes part in every lesson. He has improved in "
            "Mathematics and Computer Studies this term and helps his classmates with their work. He should read more "
            "at home, keep practising his French, and hand in his homework on time so his good results continue."
        ),
        principal_comment=(
            "A very good result. Keep it up, and aim for an even better performance in English Language and "
            "Agricultural Science next term."
        ),
        released_at="2026-12-18T10:00:00+01:00",
        grading_key=(("A", 70), ("B", 60), ("C", 50), ("D", 45), ("E", 40), ("F", 0)),
    )
