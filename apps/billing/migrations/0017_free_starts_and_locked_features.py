"""Plans begin (approved by the owner of SkulGen on 2026-12-22).

- Every school that already exists gets its 30-day free start from today, so nobody is locked
  out the day plans begin. The Google Play review school is never locked: reviewers must be
  able to see everything.
- The standard plan includes the five features a paid plan unlocks after the free start.
"""

from datetime import datetime, timedelta, timezone as dt_timezone

from django.db import migrations
from django.utils import timezone

FREE_START_DAYS = 30
REVIEW_SCHOOL = "Play Review Academy"
REVIEW_ORGANIZATION = "Play Review Academy (Google Play review)"
NEVER = datetime(2099, 12, 31, tzinfo=dt_timezone.utc)
LOCKED_FEATURES = (
    "staff_phone_clock_in",
    "report_card_generation",
    "cbt_exam_publish",
    "student_id_cards",
    "parent_store_ordering",
)


def begin(apps, schema_editor):
    School = apps.get_model("schools", "School")
    SchoolFreeStart = apps.get_model("billing", "SchoolFreeStart")
    Plan = apps.get_model("billing", "Plan")
    PlanEntitlement = apps.get_model("billing", "PlanEntitlement")

    ends = timezone.now() + timedelta(days=FREE_START_DAYS)
    for school in School.objects.select_related("organization").iterator():
        review = school.name == REVIEW_SCHOOL and getattr(school.organization, "name", "") == REVIEW_ORGANIZATION
        SchoolFreeStart.objects.get_or_create(
            school=school,
            defaults={
                "ends_at": NEVER if review else ends,
                "note": "Google Play review school: never locked." if review else "",
            },
        )

    plan = Plan.objects.filter(code="standard").first()
    if plan is not None:
        for code in LOCKED_FEATURES:
            PlanEntitlement.objects.get_or_create(
                plan=plan, code=code, defaults={"enabled": True, "limit_value": None, "metadata": {}}
            )


def keep(apps, schema_editor):
    # Free starts and plan features are commercial history: never removed on a rollback.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0016_school_free_start"),
        ("schools", "0008_school_closure"),
    ]

    operations = [migrations.RunPython(begin, keep)]
