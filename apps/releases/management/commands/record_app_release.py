"""manage.py record_app_release CHANNEL BUILD [--app-version 1.0.0] [--note ...]

Run as the last step of a release, once the new build's files are live: from that
moment every older build on the channel is refused and shows "Update SkulGen".
"""

from django.core.management.base import BaseCommand, CommandError

from apps.releases.models import CHANNELS
from apps.releases.services import ReleaseProblem, record


class Command(BaseCommand):
    help = "Record that a build of the app is released on a channel; older builds there stop working."

    def add_arguments(self, parser):
        parser.add_argument("channel", choices=sorted(CHANNELS))
        parser.add_argument("build", type=int)
        parser.add_argument("--app-version", default="", help="The version name, such as 1.0.0.")
        parser.add_argument("--note", default="")

    def handle(self, *args, channel, build, app_version, note, **options):
        try:
            release, created = record(channel, build, version=app_version, note=note)
        except ReleaseProblem as problem:
            raise CommandError(str(problem)) from None
        if created:
            self.stdout.write(f"Recorded {channel} build {release.build}. Older {channel} builds now show 'Update SkulGen'.")
        else:
            self.stdout.write(f"{channel} build {release.build} was already recorded. Nothing changed.")
