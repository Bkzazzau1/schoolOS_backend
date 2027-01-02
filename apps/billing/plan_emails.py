"""Telling a school its free start is ending: once a week before, once the day before.

Sent only while SkulGen has the locks switched on and can take payment online - before that,
"these features will lock" and "pay now" would both be untrue. Never to a school that has paid,
nor to one SkulGen never charges (the Google Play review school).
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from . import features, packages
from .models import SchoolFreeStart
from .school_plan import COMPLIMENTARY_FROM_YEAR, fee_for, paid_until, payments_available, student_count

logger = logging.getLogger(__name__)

WEEK = timedelta(days=7)
#: The day-before email goes out on the last daily run before the free start ends.
DAY = timedelta(hours=36)


def _naira(kobo: int) -> str:
    return f"₦{kobo // 100:,}"


def _price_lines(school) -> list[str]:
    students = student_count(school)
    who = f"{students} students" if students else "a school with no students added yet"
    lines = [f"The packages, at your price for {who} (a year is 3 terms, 10% off):"]
    for package, price in packages.choosable():
        if not price.approved:
            continue  # a placeholder is never quoted to a school
        try:
            term = fee_for(school, "term", students=students, package=package)
            year = fee_for(school, "year", students=students, package=package)
        except Exception:  # noqa: BLE001 - no figure is promised that the page would not show
            continue
        lines.append(f"  {package.name}: {_naira(term.fixed_fee_minor)} per term, or {_naira(year.fixed_fee_minor)} per year")
    return lines if len(lines) > 1 else []


def _lines(school, ends_at, *, tomorrow: bool) -> list[str]:
    when = f"{ends_at:%d %b %Y}".lstrip("0")
    opening = (
        f"{school.name}'s 30 days free on SkulGen end tomorrow ({when})."
        if tomorrow
        else f"{school.name}'s 30 days free on SkulGen end on {when}."
    )
    return [
        "Hello,",
        "",
        opening,
        "",
        "After that, your school keeps the features of the package it pays for. Paid or not, it always keeps:",
        *[f"  - {feature.name}" for feature in features.FEATURES if feature.core],
        "",
        *_price_lines(school),
        "",
        "To pay, sign in at https://app.skulgen.com in any web browser and open Subscription.",
        "Fingerprint gate terminals are not part of the plan: they are ordered separately.",
        "",
        "The SkulGen team",
    ]


def _send(school, subject: str, lines: list[str]) -> bool:
    from apps.promotions.emails import school_managers

    to = school_managers(school)
    if not to:
        return False
    try:
        EmailMultiAlternatives(subject, "\n".join(lines) + "\n", settings.DEFAULT_FROM_EMAIL, to).send()
    except Exception as error:  # noqa: BLE001 - tried again on the next run
        logger.warning("Free start reminder for %s could not be sent: %s", school.id, type(error).__name__)
        return False
    return True


def send_due_reminders(now=None) -> dict:
    """Sends every reminder that is due. Safe to run as often as you like: each is sent once."""
    now = now or timezone.now()
    sent = {"week": 0, "day": 0}
    if not (settings.PREMIUM_ENFORCEMENT_ENABLED and payments_available()):
        return sent
    due = (
        SchoolFreeStart.objects.select_related("school")
        .filter(ends_at__gt=now, ends_at__lte=now + WEEK, ends_at__year__lt=COMPLIMENTARY_FROM_YEAR)
        .filter(school__is_active=True, school__organization__isnull=False)
    )
    for record in due:
        school = record.school
        if paid_until(school, now) is not None:
            continue
        if record.ends_at <= now + DAY:
            if record.reminded_day_at is None and _send(
                school, f"Your SkulGen free start ends tomorrow: {school.name}", _lines(school, record.ends_at, tomorrow=True)
            ):
                record.reminded_day_at = now
                record.reminded_week_at = record.reminded_week_at or now
                record.save(update_fields=["reminded_day_at", "reminded_week_at", "updated_at"])
                sent["day"] += 1
        elif record.reminded_week_at is None and _send(
            school, f"7 days left of your SkulGen free start: {school.name}", _lines(school, record.ends_at, tomorrow=False)
        ):
            record.reminded_week_at = now
            record.save(update_fields=["reminded_week_at", "updated_at"])
            sent["week"] += 1
    return sent
