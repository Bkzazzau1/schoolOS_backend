"""Which builds of the SkulGen app have been released, and where.

Every release blocks the one before it: once a build is recorded for a channel, every
older build on that channel is refused by the API (apps.releases.middleware) and shows
"Update SkulGen" instead. A record is never deleted; one made by mistake is withdrawn,
and the release before it applies again.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

#: Where an installed app came from. The app sends its own (X-SkulGen-Channel).
CHANNELS = {
    "web": "Web app (app.skulgen.com)",
    "apk": "Android, downloaded from skulgen.com",
    "play": "Android, from Google Play",
    "windows": "Windows",
    "ios": "iPhone and iPad",
}


class AppRelease(models.Model):
    channel = models.CharField(max_length=20, choices=list(CHANNELS.items()))
    #: The build number (the "+27" in 1.0.0+27). Builds below the newest are refused.
    build = models.PositiveIntegerField()
    version = models.CharField(max_length=40, blank=True)
    note = models.CharField(max_length=200, blank=True)
    released_at = models.DateTimeField()
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    #: Set when the record was a mistake. A withdrawn release blocks nothing.
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["channel", "-build"]
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "build"], condition=Q(withdrawn_at__isnull=True), name="one_live_release_per_build"
            )
        ]
        indexes = [models.Index(fields=["channel", "withdrawn_at", "build"])]

    def __str__(self):
        return f"{self.channel} build {self.build}"

    @property
    def channel_label(self) -> str:
        return CHANNELS.get(self.channel, self.channel)
