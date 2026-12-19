"""PlatformAnnouncement (a pop-up only) becomes Campaign. Every announcement
already sent stays, as a sent campaign with only the pop-up ticked, going to every
kind of person; one sent to an organization now names that organization's schools. The rest
(dropping the organization column, the delivery queue) is in 0003."""

from django.conf import settings
from django.db import migrations, models

ALL_GROUPS = ["owners", "leadership", "staff", "parents", "students"]


def carry_over(apps, schema_editor):
    Campaign = apps.get_model("announcements", "Campaign")
    School = apps.get_model("schools", "School")
    for campaign in Campaign.objects.all():
        campaign.audience_groups = ALL_GROUPS
        campaign.status = "sent"
        campaign.by_popup = True
        campaign.is_marketing = False
        campaign.sent_at = campaign.effective_from
        campaign.finished_at = campaign.effective_from
        if campaign.organization_id:
            campaign.school_scope = "chosen"
            campaign.save()
            campaign.schools.set(School.objects.filter(organization_id=campaign.organization_id))
        else:
            campaign.school_scope = "all"
            campaign.save()


class Migration(migrations.Migration):
    dependencies = [
        ("announcements", "0001_initial"),
        ("schools", "0007_fill_state_from_location"),
        ("transferverify", "0010_schoolproprietorassociation_open_to_applications"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveIndex(model_name="platformannouncement", name="announcement_org_window_idx"),
        migrations.RenameModel(old_name="PlatformAnnouncement", new_name="Campaign"),
        migrations.AlterModelOptions(name="campaign", options={"ordering": ["-created_at", "-id"]}),
        migrations.AlterField(
            model_name="campaign", name="effective_from", field=models.DateTimeField(blank=True, null=True)
        ),
        migrations.AddField(model_name="campaign", name="picture", field=models.BinaryField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="campaign", name="picture_type", field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name="campaign", name="button_label", field=models.CharField(blank=True, max_length=40)),
        migrations.AddField(model_name="campaign", name="button_url", field=models.URLField(blank=True, max_length=500)),
        migrations.AddField(model_name="campaign", name="sms_text", field=models.CharField(blank=True, max_length=480)),
        migrations.AddField(model_name="campaign", name="by_popup", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="campaign", name="by_inbox", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="campaign", name="by_email", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="campaign", name="by_sms", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="campaign", name="is_marketing", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="campaign", name="audience_groups", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(
            model_name="campaign",
            name="school_scope",
            field=models.CharField(
                choices=[("all", "Every school"), ("filtered", "Schools that match"), ("chosen", "Schools picked by hand")],
                default="all",
                max_length=10,
            ),
        ),
        migrations.AddField(model_name="campaign", name="states", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="campaign", name="lgas", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="campaign", name="plan_statuses", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="campaign", name="school_types", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(
            model_name="campaign",
            name="unions",
            field=models.ManyToManyField(blank=True, related_name="+", to="transferverify.schoolproprietorassociation"),
        ),
        migrations.AddField(
            model_name="campaign",
            name="schools",
            field=models.ManyToManyField(blank=True, related_name="+", to="schools.school"),
        ),
        migrations.AddField(
            model_name="campaign",
            name="status",
            field=models.CharField(
                choices=[("draft", "Draft"), ("scheduled", "Scheduled"), ("sending", "Sending"), ("sent", "Sent")],
                default="draft",
                max_length=10,
            ),
        ),
        migrations.AddField(model_name="campaign", name="reach", field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name="campaign", name="sent_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="campaign", name="finished_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="campaign", name="updated_at", field=models.DateTimeField(auto_now=True)),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
    ]
