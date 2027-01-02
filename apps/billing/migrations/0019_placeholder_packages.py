"""The three packages SkulGen starts with (decided 2027-01-02), with placeholder prices nobody can pay.

What each includes, and every price, is changed in the console (Packages); a real price is ticked as final there.
Running this again, or on a server that already has packages, changes nothing.
"""

from django.db import migrations
from django.utils import timezone

BASIC = ["report_cards", "timetable", "announcements", "appearance", "scholarships", "expenses", "gallery"]
STANDARD = BASIC + ["weekly_learning", "assignments", "lesson_plans", "syllabus", "cbt", "question_papers",
                    "id_cards", "staff_clock_in", "school_store", "excursions", "clubs_and_houses", "performance"]
PREMIUM = STANDARD + ["smart_collection", "mandates", "payroll", "transferverify", "transport", "boarding",
                      "visitors", "alumni", "campuses", "owner_reports"]

PACKAGES = (
    ("basic", "Basic", 1, 30_000,
     "Run the school: records, registers, scores, report cards, fees and the parent app.", BASIC),
    ("standard", "Standard", 2, 50_000,
     "Everything in Basic, plus teaching and exams: lesson plans, CBT, question papers, homework, ID cards and "
     "staff clock-in.", STANDARD),
    ("premium", "Premium", 3, 80_000,
     "Everything in Standard, plus money and growth: Smart Money Collection, direct debit, payroll, transport, "
     "boarding, alumni and several campuses.", PREMIUM),
)


def add(apps, schema_editor):
    FeaturePackage = apps.get_model("billing", "FeaturePackage")
    PackagePrice = apps.get_model("billing", "PackagePrice")
    if FeaturePackage.objects.exists():
        return
    now = timezone.now()
    for code, name, position, per_student, summary, features in PACKAGES:
        package = FeaturePackage.objects.create(code=code, name=name, position=position, summary=summary,
                                                features=sorted(set(features)))
        PackagePrice.objects.create(package=package, per_student_minor=per_student, min_students=50,
                                    approved=False, effective_from=now)


class Migration(migrations.Migration):
    dependencies = [("billing", "0018_feature_packages")]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
