"""Growth numbers for SkulGen's own sales (console Marketing > Growth).

Month by month: schools that joined and where they came from, free starts that ended, schools paying for the
first time, schools paying at each month's end, schools whose paid time ran out without being renewed, schools
SkulGen closed, and leads. Every figure is read from the records it describes - School, SchoolFreeStart,
BillingInvoice (paid ones only), Referral, PromoRedemption and Lead - never estimated.

What counts as paying: a PAID SkulGen bill. "Paid for the first time" needs real money (an amount paid above
zero); a bill covered entirely by a free month from a reward is paid time, but not a first payment. A school
is "paying" at a moment when a paid bill covers that moment and it has paid real money by then, so a new
school living on its welcome free month is still on free time, not a customer yet.

SkulGen's own schools - the Google Play review school and the SkulGen Test School - are never counted.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.billing.models import BillingInvoice, BillingInvoiceLine, InvoiceStatus, SchoolFreeStart
from apps.leads.models import OPEN_STATUSES, Lead, LeadSource, LeadStatus
from apps.promotions.models import PromoRedemption, Referral, ReferralStatus
from apps.schools.models import School

#: (school name, organization name) of the schools SkulGen runs itself, as the seed_play_review and
#: seed_test_school commands make them (a test keeps these in step with those commands).
OWN_SCHOOLS = (
    ("Play Review Academy", "Play Review Academy (Google Play review)"),
    ("SkulGen Test School", "SkulGen Test School (testing only)"),
)

#: Where a school came from, in the order they are tried: an invite says the most, then the lead SkulGen
#: worked, then a promo code. One source per school, so the sources add up to the schools that joined.
SOURCES = (
    ("invite", "Invited by a school"),
    (LeadSource.WEBSITE.value, LeadSource.WEBSITE.label),
    (LeadSource.UNION.value, LeadSource.UNION.label),
    (LeadSource.MANUAL.value, LeadSource.MANUAL.label),
    ("promo", "Promo code"),
    ("own", "Came on their own"),
)
SOURCE_LABELS = dict(SOURCES)

#: "At the end of the month" is the last instant inside it.
_TICK = timedelta(microseconds=1)

#: The windows the page offers, in months.
WINDOWS = (6, 12, 24)
DEFAULT_WINDOW = 12


def own_school_ids() -> set:
    match = Q()
    for school_name, organization_name in OWN_SCHOOLS:
        match |= Q(name=school_name, organization__name=organization_name)
    return set(School.objects.filter(match).values_list("id", flat=True))


def month_windows(months: int, now=None) -> list[tuple[date, datetime, datetime]]:
    """(first day, start, end) of each calendar month in Lagos time, oldest first, ending with this month."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    year, month = today.year, today.month
    starts = []
    for _ in range(months):
        starts.append(date(year, month, 1))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    starts.reverse()
    windows = []
    for first in starts:
        following = date(first.year + 1, 1, 1) if first.month == 12 else date(first.year, first.month + 1, 1)
        windows.append(
            (
                first,
                timezone.make_aware(datetime.combine(first, time.min)),
                timezone.make_aware(datetime.combine(following, time.min)),
            )
        )
    return windows


def school_sources(school_ids) -> dict:
    """school id -> source key, for every school given."""
    school_ids = set(school_ids)
    sources = {}
    for school_id in Referral.objects.filter(referred_id__in=school_ids).exclude(status=ReferralStatus.CANCELLED).values_list(
        "referred_id", flat=True
    ):
        sources[school_id] = "invite"
    for school_id, source in (
        Lead.objects.filter(school_id__in=school_ids - set(sources)).order_by("created_at").values_list("school_id", "source")
    ):
        sources.setdefault(school_id, source)
    for school_id in PromoRedemption.objects.filter(school_id__in=school_ids - set(sources)).values_list("school_id", flat=True):
        sources.setdefault(school_id, "promo")
    for school_id in school_ids:
        sources.setdefault(school_id, "own")
    return sources


@dataclass
class PaidTime:
    """A school's paid bills: when it first paid real money, and the stretches its paid bills cover."""

    first_real_payment: datetime | None = None
    periods: list[tuple[datetime, datetime]] = field(default_factory=list)

    def covers(self, moment: datetime) -> bool:
        return (
            self.first_real_payment is not None
            and self.first_real_payment <= moment
            and any(start <= moment < end for start, end in self.periods)
        )

    @property
    def paid_until(self) -> datetime | None:
        return max((end for _, end in self.periods), default=None)


def paid_time(exclude: set) -> dict:
    """school id -> PaidTime, from every paid SkulGen bill. Bills from before each school was billed on its own
    (no school on the bill) are read through their per-school lines."""
    schools: dict = {}

    def note(school_id, paid_at, real, start, end):
        if school_id is None or school_id in exclude:
            return
        paid = schools.setdefault(school_id, PaidTime())
        when = paid_at or start
        if real and when is not None and (paid.first_real_payment is None or when < paid.first_real_payment):
            paid.first_real_payment = when
        if start is not None and end is not None and end > start:
            paid.periods.append((start, end))

    paid = BillingInvoice.objects.filter(status=InvoiceStatus.PAID)
    for school_id, paid_at, amount, start, end in paid.filter(school__isnull=False).values_list(
        "school_id", "paid_at", "amount_paid_minor", "period_start", "period_end"
    ):
        note(school_id, paid_at, amount > 0, start, end)
    for school_id, paid_at, amount, line_start, line_end, start, end in BillingInvoiceLine.objects.filter(
        invoice__status=InvoiceStatus.PAID, invoice__school__isnull=True
    ).values_list(
        "school_id",
        "invoice__paid_at",
        "invoice__amount_paid_minor",
        "period_start",
        "period_end",
        "invoice__period_start",
        "invoice__period_end",
    ):
        note(school_id, paid_at, amount > 0, line_start or start, line_end or end)
    return schools


def _in(moment, start, end) -> bool:
    return moment is not None and start <= moment < end


def _rate(part: int, whole: int) -> int | None:
    return min(100, round(part / whole * 100)) if whole else None


def growth_report(*, months: int = DEFAULT_WINDOW, now=None) -> dict:
    now = now or timezone.now()
    months = months if months in WINDOWS else DEFAULT_WINDOW
    windows = month_windows(months, now)
    window_start = windows[0][1]
    own = own_school_ids()

    schools = list(School.objects.exclude(id__in=own).values_list("id", "created_at", "closed_at"))
    joined = {school_id: created for school_id, created, _ in schools}
    closed = {school_id: closed_at for school_id, _, closed_at in schools if closed_at is not None}
    free_starts = dict(SchoolFreeStart.objects.exclude(school_id__in=own).values_list("school_id", "ends_at"))
    paid = paid_time(own)
    sources = school_sources(joined)

    # Paid time that ran out and was never renewed (yet): counted once, in the month it ran out.
    lapsed = {}
    for school_id, time_paid in paid.items():
        until = time_paid.paid_until
        if until is not None and until <= now and time_paid.first_real_payment is not None and school_id not in closed:
            lapsed[school_id] = until

    leads = list(Lead.objects.values_list("source", "status", "created_at", "signed_up_at"))

    rows = []
    for first, start, end in windows:
        moment = min(end, now)
        paying_at_end = sum(1 for time_paid in paid.values() if time_paid.covers(moment - _TICK))
        paying_at_start = sum(1 for time_paid in paid.values() if time_paid.covers(start - _TICK)) if start <= now else 0
        stopped = sum(1 for until in lapsed.values() if _in(until, start, end))
        rows.append(
            {
                "month": first,
                "current": start <= now < end,
                "joined": sum(1 for created in joined.values() if _in(created, start, end)),
                "free_starts_ended": sum(1 for ends in free_starts.values() if _in(ends, start, end) and ends <= now),
                "first_payments": sum(1 for p in paid.values() if _in(p.first_real_payment, start, end)),
                "paying_at_end": paying_at_end,
                "stopped": stopped,
                "stopped_rate": _rate(stopped, paying_at_start),
                "closed": sum(1 for closed_at in closed.values() if _in(closed_at, start, end)),
                "new_leads": sum(1 for _, _, created, _ in leads if _in(created, start, end)),
                "leads_signed_up": sum(1 for _, _, _, signed in leads if _in(signed, start, end)),
            }
        )
    peak = max((row["joined"] for row in rows), default=0) or 1
    for row in rows:
        row["height_pct"] = round(row["joined"] / peak * 100)

    # Schools that joined in the window, by where they came from, and how many of them went on to pay.
    in_window = [school_id for school_id, created in joined.items() if created >= window_start]
    by_source = []
    for key, label in SOURCES:
        members = [school_id for school_id in in_window if sources.get(school_id) == key]
        paid_count = sum(1 for school_id in members if paid.get(school_id, PaidTime()).first_real_payment is not None)
        still_free = sum(
            1
            for school_id in members
            if paid.get(school_id, PaidTime()).first_real_payment is None and free_starts.get(school_id, now) > now
        )
        decided = len(members) - still_free
        by_source.append(
            {
                "key": key,
                "label": label,
                "joined": len(members),
                "paid": paid_count,
                "still_free": still_free,
                "rate": _rate(paid_count, decided),
            }
        )
    source_peak = max((row["joined"] for row in by_source), default=0) or 1
    for row in by_source:
        row["width_pct"] = round(row["joined"] / source_peak * 100)

    lead_rows = []
    for key, label in LeadSource.choices:
        mine = [(status, created) for source, status, created, _ in leads if source == key and created >= window_start]
        lead_rows.append(
            {
                "label": label,
                "new": len(mine),
                "open": sum(1 for status, _ in mine if status in OPEN_STATUSES),
                "signed_up": sum(1 for status, _ in mine if status in (LeadStatus.SIGNED_UP, LeadStatus.WON)),
                "lost": sum(1 for status, _ in mine if status == LeadStatus.LOST),
            }
        )
    for row in lead_rows:
        row["rate"] = _rate(row["signed_up"], row["new"])

    # Of the schools whose free start has ended (in the window), how many had paid real money by then or since.
    ended = [school_id for school_id, ends in free_starts.items() if window_start <= ends <= now]
    converted = sum(1 for school_id in ended if paid.get(school_id, PaidTime()).first_real_payment is not None)
    totals = {
        "joined": len(in_window),
        "paying_now": sum(1 for time_paid in paid.values() if time_paid.covers(now)),
        "first_payments": sum(row["first_payments"] for row in rows),
        "stopped": sum(row["stopped"] for row in rows),
        "free_starts_ended": len(ended),
        "converted": converted,
        "conversion_rate": _rate(converted, len(ended)),
        "in_free_start": sum(
            1
            for school_id, ends in free_starts.items()
            if ends > now and paid.get(school_id, PaidTime()).first_real_payment is None and school_id not in closed
        ),
    }
    return {
        "months": months,
        "windows": WINDOWS,
        "rows": rows,
        "newest_first": list(reversed(rows)),
        "by_source": by_source,
        "leads": lead_rows,
        "totals": totals,
        "own_schools_left_out": len(own),
    }

