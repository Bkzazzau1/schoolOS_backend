"""The class teacher's register, and each pupil's day that parents see.

This is the school's one pupil attendance (docs/contracts/attendance-register.md). The class teacher
calls the register up to three times a day: in the morning, the afternoon and, where the school runs extra
lessons, the evening. The head of each stage decides how many (RegisterTimes). Every calling is one
ClassDayRegister for the class, day and time; each pupil it names gets a StudentSessionMark, and one
StudentDay, which is what the pupil's parents see and are told about. A StudentDay is the one place a
pupil's day lives, so a later source (the fingerprint reader at the gate) adds to the same day instead of
keeping a second, different answer.
"""

import uuid

from django.db import models

from apps.academics.models import AcademicClass
from apps.schools.models import Membership, School
from apps.students.models import Student


class DayMark(models.TextChoices):
    PRESENT = "present", "Present"
    LATE = "late", "Late"
    ABSENT = "absent", "Absent"
    EXCUSED = "excused", "Excused"


class RegisterTime(models.TextChoices):
    """When in the day a register is called, in the order they happen."""

    MORNING = "morning", "Morning"
    AFTERNOON = "afternoon", "Afternoon"
    EVENING = "evening", "Evening"


class DaySource(models.TextChoices):
    REGISTER = "register", "Class register"
    GATE = "gate", "Fingerprint at the gate"


class ClassDayRegister(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="class_day_registers")
    academic_class = models.ForeignKey(AcademicClass, on_delete=models.PROTECT, related_name="day_registers")
    date = models.DateField()
    #: Morning, afternoon or evening. Every register before there were three a day is a morning one.
    session = models.CharField(max_length=16, choices=RegisterTime.choices, default=RegisterTime.MORNING,
                               db_default=RegisterTime.MORNING)
    #: Who last called it.
    teacher_membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="class_day_registers")
    submitted_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["academic_class", "date", "session"], name="class_register_once_a_time"),
        ]


class StudentDay(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="student_days")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="days")
    date = models.DateField()
    status = models.CharField(max_length=16, choices=DayMark.choices)
    source = models.CharField(max_length=16, choices=DaySource.choices)
    academic_class = models.ForeignKey(AcademicClass, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    class_name = models.CharField(max_length=120)
    register = models.ForeignKey(ClassDayRegister, null=True, blank=True, on_delete=models.SET_NULL, related_name="days")
    marked_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    marked_by_name = models.CharField(max_length=200, blank=True)
    marked_at = models.DateTimeField()
    #: What the parents were last told, so a register saved again tells them only what changed.
    told_status = models.CharField(max_length=16, blank=True)
    told_at = models.DateTimeField(null=True, blank=True)
    #: When the pupil was recognised arriving at, and leaving, the school gate (fingerprint
    #: reader). A register saved afterwards never clears these.
    arrived_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)
    #: Whether the parents were told about the arrival and the departure, so a second
    #: recognition the same day does not tell them again.
    told_arrival = models.BooleanField(default=False)
    told_departure = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["student", "date"], name="student_day_once"),
        ]
        indexes = [models.Index(fields=["school", "date"], name="student_day_school_date")]


class StudentSessionMark(models.Model):
    """How one pupil was marked in one register: the morning, the afternoon or the evening one."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    day = models.ForeignKey(StudentDay, on_delete=models.CASCADE, related_name="marks")
    session = models.CharField(max_length=16, choices=RegisterTime.choices)
    status = models.CharField(max_length=16, choices=DayMark.choices)
    register = models.ForeignKey(ClassDayRegister, null=True, blank=True, on_delete=models.SET_NULL, related_name="marks")
    marked_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    marked_by_name = models.CharField(max_length=200, blank=True)
    marked_at = models.DateTimeField()
    #: What the parents were last told about this mark ("" when they were not told).
    told_status = models.CharField(max_length=16, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "session"], name="student_session_mark_once")]


class RegisterTimes(models.Model):
    """How many registers a day one stage of a school calls: 1 (morning), 2 (and the afternoon) or 3 (and the
    evening, for extra lessons). Set by the head of the stage; a stage nobody has set calls two."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="register_times")
    #: The stage as the school's classes name it (AcademicClass.section), kept in lower case.
    stage = models.CharField(max_length=80)
    times = models.PositiveSmallIntegerField()
    set_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    set_by_name = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["school", "stage"], name="register_times_once_a_stage")]
