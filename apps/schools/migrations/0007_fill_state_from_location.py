"""Fills in the state of schools created before it was asked for, from the
location their owner typed - only where the location names exactly one state.
The LGA is left for the owner (or SkulGen's console) to fill in."""

from django.db import migrations


def fill_state(apps, schema_editor):
    from apps.schools.places import guess_state

    School = apps.get_model("schools", "School")
    for school in School.objects.filter(state="").exclude(location="").only("id", "location"):
        state = guess_state(school.location)
        if state:
            School.objects.filter(id=school.id).update(state=state)


class Migration(migrations.Migration):
    dependencies = [
        ("schools", "0006_school_state_and_lga"),
    ]

    operations = [
        migrations.RunPython(fill_state, migrations.RunPython.noop),
    ]
