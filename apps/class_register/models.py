"""The class teacher's daily register, and each pupil's day that parents see.

A class teacher calls the register once a day: every pupil is present, late, absent or
excused. That makes one ClassDayRegister for the class and day, and one StudentDay for
each pupil, which is what the pupil's parents see and are told about. A StudentDay is
the one place a pupil's day lives, so a later source (the fingerprint reader at the
gate) adds to the same day instead of keeping a second, different answer.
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


class DaySource(models.TextChoices):
    REGISTER = "register", "Class register"
    GATE = "gate", "Fingerprint at the gate"


class ClassDayRegister(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="class_day_registers")
    academic_class = models.ForeignKey(AcademicClass, on_delete=models.PROTECT, related_name="day_registers")
    date = models.DateField()
    #: Who last called it.
    teacher_membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="class_day_registers")
    submitted_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["academic_class", "date"], name="class_day_register_once_a_day"),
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
