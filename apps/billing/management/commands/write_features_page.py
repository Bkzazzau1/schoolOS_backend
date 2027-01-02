"""Writes website/features/index.html, the skulgen.com features page, from the feature list
(apps/billing/features_list.py).

    python manage.py write_features_page

The page lists every feature as plain HTML, so it reads without JavaScript. In the browser it then asks
api.skulgen.com/api/v1/public/packages/ for the packages, what each includes and the final prices, so a change made
in the console shows without writing the page again. A test checks that the page in the repo is what this writes:
run it after changing the feature list, then publish the page (website/README.md).
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string

from apps.billing import features as catalog

PAGE = Path(settings.BASE_DIR) / "website" / "features" / "index.html"


def render() -> str:
    groups = []
    for name in catalog.GROUPS:
        listed = [f for f in catalog.FEATURES if f.group == name]
        if listed:
            groups.append({"name": name, "features": listed})
    # The same page whichever line endings a checkout gave the template.
    return render_to_string("billing/features_page.html", {"groups": groups}).replace("\r\n", "\n")


class Command(BaseCommand):
    help = "Write website/features/index.html from the feature list."

    def handle(self, *args, **options):
        PAGE.parent.mkdir(parents=True, exist_ok=True)
        PAGE.write_text(render(), encoding="utf-8", newline="\n")
        self.stdout.write(f"Wrote {PAGE.relative_to(settings.BASE_DIR)} ({len(catalog.FEATURES)} features).")
