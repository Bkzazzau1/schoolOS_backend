"""App releases, from SkulGen's side: which build is current where, and recording a
release that Google Play has published (the web app and the downloadable APK are
recorded by the release itself, with manage.py record_app_release)."""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.releases import services
from apps.releases.models import CHANNELS, AppRelease


@staff_member_required
def releases(request):
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "record":
                release, created = services.record(
                    request.POST.get("channel", ""), request.POST.get("build", ""),
                    version=request.POST.get("version", ""), note=request.POST.get("note", ""), by=request.user,
                )
                if created:
                    messages.success(
                        request,
                        f"{release.channel_label}: build {release.build} recorded. Older builds there now show "
                        "'Update SkulGen'.",
                    )
                else:
                    messages.info(request, f"Build {release.build} was already recorded there. Nothing changed.")
            elif action == "withdraw":
                release = get_object_or_404(AppRelease, id=request.POST.get("release_id"))
                services.withdraw(release, by=request.user)
                messages.success(request, f"{release.channel_label}: build {release.build} withdrawn.")
            else:
                raise services.ReleaseProblem("Unknown action.")
        except services.ReleaseProblem as problem:
            messages.error(request, str(problem))
        return redirect(reverse("console:releases"))

    return render(
        request,
        "console/releases.html",
        {
            "channels": services.overview(),
            "channel_choices": CHANNELS.items(),
            "history": AppRelease.objects.select_related("recorded_by", "withdrawn_by")
            .order_by("-released_at", "-id")[:100],
        },
    )
