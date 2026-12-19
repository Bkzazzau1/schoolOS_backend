"""Recording releases, and deciding whether a build may still be used."""

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import CHANNELS, AppRelease


class ReleaseProblem(Exception):
    """Something the person recording a release should be told."""


def latest(channel: str) -> AppRelease | None:
    """The newest release on this channel that was not withdrawn."""
    return AppRelease.objects.filter(channel=channel, withdrawn_at__isnull=True).order_by("-build").first()


def latest_build(channel: str) -> int | None:
    return (
        AppRelease.objects.filter(channel=channel, withdrawn_at__isnull=True)
        .order_by("-build")
        .values_list("build", flat=True)
        .first()
    )


def newer_build(channel: str, build: int) -> int | None:
    """The newest build, if the given one is older than it and so may no longer be used."""
    newest = latest_build(channel)
    return newest if newest is not None and build < newest else None


def download_url(channel: str) -> str:
    """Where someone on this channel gets the newest build."""
    return {
        "web": settings.SIGN_IN_WEB_URL,
        "apk": settings.APP_DOWNLOAD_URL,
        "play": settings.PLAY_STORE_URL,
    }.get(channel, settings.APP_DOWNLOAD_URL)


def record(channel: str, build, *, version: str = "", note: str = "", by=None) -> tuple[AppRelease, bool]:
    """Record that this build is now released on this channel. From this moment every
    older build on it is refused. Recording the same build again changes nothing.
    Returns the release and whether it is new."""
    channel = (channel or "").strip().lower()
    if channel not in CHANNELS:
        raise ReleaseProblem(f"Unknown channel {channel!r}. Use one of: {', '.join(CHANNELS)}.")
    try:
        build = int(str(build).strip())
    except ValueError:
        raise ReleaseProblem("The build must be a whole number, such as 28.") from None
    if build <= 0:
        raise ReleaseProblem("The build must be a whole number above 0.")
    with transaction.atomic():
        current = (
            AppRelease.objects.select_for_update()
            .filter(channel=channel, withdrawn_at__isnull=True)
            .order_by("-build")
            .first()
        )
        if current is not None and current.build == build:
            return current, False
        if current is not None and build < current.build:
            raise ReleaseProblem(
                f"Build {build} is older than build {current.build}, already released on this channel."
            )
        release = AppRelease.objects.create(
            channel=channel, build=build, version=version.strip()[:40], note=note.strip()[:200],
            released_at=timezone.now(), recorded_by=by,
        )
    return release, True


def withdraw(release: AppRelease, *, by=None) -> AppRelease:
    """Undo a release recorded by mistake: it blocks nothing any more, and the release
    before it applies again. The record stays."""
    if release.withdrawn_at is not None:
        raise ReleaseProblem("That release was already withdrawn.")
    release.withdrawn_at = timezone.now()
    release.withdrawn_by = by
    release.save(update_fields=["withdrawn_at", "withdrawn_by"])
    return release


def overview() -> list[dict]:
    """Each channel, its newest release, and what that blocks - for the console."""
    rows = []
    for channel, label in CHANNELS.items():
        newest = latest(channel)
        rows.append({"channel": channel, "label": label, "latest": newest, "download_url": download_url(channel)})
    return rows
