"""Every pupil day a register already made becomes that pupil's morning mark: before there were three
registers a day, the one register was the morning one."""

from django.db import migrations


def morning_marks(apps, schema_editor):
    StudentDay = apps.get_model("class_register", "StudentDay")
    StudentSessionMark = apps.get_model("class_register", "StudentSessionMark")
    days = StudentDay.objects.filter(source="register").exclude(marks__session="morning")
    StudentSessionMark.objects.bulk_create(
        [
            StudentSessionMark(
                day_id=day.id, session="morning", status=day.status, register_id=day.register_id,
                marked_by_id=day.marked_by_id, marked_by_name=day.marked_by_name, marked_at=day.marked_at,
                told_status=day.told_status,
            )
            for day in days.iterator()
        ],
        batch_size=500,
    )


class Migration(migrations.Migration):
    dependencies = [("class_register", "0003_register_times")]

    operations = [migrations.RunPython(morning_marks, migrations.RunPython.noop)]
