"""A school's rewards: giving them, cancelling them, and spending them on its SkulGen bills.

Spending (take_rewards + record_uses) is called by both of apps.billing's invoice-creating paths - the automatic cycle's
_create_school_invoice_locked and the console's issue_latest_usage_invoice - after every other price rule (bracket or enterprise
price, the annual 10%, a negotiated SchoolDiscount) has already been applied, so a reward always comes off what the school would
otherwise really pay.

A bill's length in months is its period rounded to whole months (a 13-week term is 3). Each of those months takes at most one
reward: the most generous first (free months before a discount), the oldest first among equals. So 2 free months on a 3-month term
take two thirds off, and the third month can still use a discount.
"""

from dataclasses import dataclass, replace

from django.db import transaction
from django.utils import timezone

from .models import Reward, RewardSource, RewardUse

MAX_MONTHS = 24
_DAYS_PER_MONTH = 30.4375


class RewardProblem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def describe(percent_off: int, months: int) -> str:
    """'2 free months', '1 free month', '20% off for 3 months'."""
    plural = "" if months == 1 else "s"
    if percent_off >= 100:
        return f"{months} free month{plural}"
    return f"{percent_off}% off for {months} month{plural}"


def check_terms(percent_off, months) -> tuple[int, int]:
    """The two numbers every reward is made of, checked. Raises RewardProblem."""
    try:
        percent_off, months = int(percent_off), int(months)
    except (TypeError, ValueError):
        raise RewardProblem("Enter the discount as a number from 1 to 100, and the months as a whole number.")
    if not 1 <= percent_off <= 100:
        raise RewardProblem("The discount must be from 1% to 100% (100% is free).")
    if not 1 <= months <= MAX_MONTHS:
        raise RewardProblem(f"The months must be from 1 to {MAX_MONTHS}.")
    return percent_off, months


def source_text(reward: Reward) -> str:
    """Where the reward came from, in the school's own words."""
    if reward.source == RewardSource.PROMO and reward.promo_code_id:
        return f"Promo code {reward.promo_code.code}"
    if reward.source == RewardSource.WELCOME and reward.referral_id:
        return f"Welcome reward: invited by {reward.referral.referrer.name}"
    if reward.source == RewardSource.REFERRAL and reward.referral_id:
        return f"For inviting {reward.referral.referred.name}"
    if reward.source == RewardSource.GRANTED:
        return "From SkulGen" + (f": {reward.note}" if reward.note else "")
    return reward.get_source_display()


def serialize(reward: Reward) -> dict:
    return {
        "id": str(reward.id),
        "label": describe(reward.percent_off, reward.months),
        "percentOff": reward.percent_off,
        "months": reward.months,
        "monthsLeft": reward.months_left if not reward.cancelled_at else 0,
        "source": reward.source,
        "from": source_text(reward),
        "status": reward.status,
        "createdAt": reward.created_at.isoformat(),
    }


def give(school, *, percent_off, months, source: str, actor=None, note: str = "", promo_code=None, referral=None) -> Reward:
    percent_off, months = check_terms(percent_off, months)
    note = " ".join(str(note or "").split())[:300]
    if source == RewardSource.GRANTED and not note:
        raise RewardProblem("Say why SkulGen is giving this reward.")
    return Reward.objects.create(
        school=school,
        percent_off=percent_off,
        months=months,
        months_left=months,
        source=source,
        promo_code=promo_code,
        referral=referral,
        note=note,
        granted_by=actor,
    )


def cancel(reward: Reward, *, actor=None, reason: str = "") -> Reward:
    """Stops what is left of a reward being used. What it already took off a bill stays taken off."""
    reason = " ".join(str(reason or "").split())[:300]
    if reward.cancelled_at:
        raise RewardProblem("This reward is already cancelled.")
    if not reward.months_left:
        raise RewardProblem("This reward is already used up.")
    if not reason:
        raise RewardProblem("Say why the reward is being cancelled.")
    reward.cancelled_at = timezone.now()
    reward.cancelled_by = actor
    reward.cancelled_reason = reason
    reward.save(update_fields=["cancelled_at", "cancelled_by", "cancelled_reason"])
    return reward


def usable(school_id):
    """The school's rewards with months left, in the order a bill spends them."""
    return Reward.objects.filter(school_id=school_id, cancelled_at__isnull=True, months_left__gt=0).order_by(
        "-percent_off", "created_at", "id"
    )


def months_in(period_start, period_end) -> int | None:
    """A bill's length in whole months (at least one), or None when the bill has no period."""
    if period_start is None or period_end is None or period_end <= period_start:
        return None
    days = (period_end - period_start).total_seconds() / 86400
    return max(1, round(days / _DAYS_PER_MONTH))


@dataclass(frozen=True)
class Taken:
    reward: Reward
    months: int
    amount_minor: int


def _plan(rewards, amount_minor: int, months: int) -> list[Taken]:
    """How much of each reward one bill takes, and what each takes off. Pure arithmetic: nothing is saved."""
    plan, left = [], months
    shares = []
    for reward in rewards:
        if left <= 0:
            break
        use = min(reward.months_left, left)
        left -= use
        shares.append((reward, use, reward.percent_off * use))
    if not shares:
        return []
    total_share = sum(share for _, _, share in shares)
    # Rounded down as a whole, never per reward, so every month free really is a ₦0 bill.
    total_off = min(amount_minor, amount_minor * total_share // (100 * months))
    given = 0
    for index, (reward, use, share) in enumerate(shares):
        off = amount_minor * share // (100 * months) if index else 0
        plan.append([reward, use, off])
        given += off
    plan[0][2] = total_off - given  # the first (most generous) reward carries the rounding
    return [Taken(reward, use, off) for reward, use, off in plan]


def preview(school_id, *, amount_minor: int, period_start, period_end) -> int:
    """What the school's rewards would take off a bill like this, without using any of them."""
    months = bill_months(school_id, period_start, period_end)
    if not months or amount_minor <= 0:
        return 0
    return sum(t.amount_minor for t in _plan(list(usable(school_id)), amount_minor, months))


def bill_months(school_id, period_start, period_end) -> int | None:
    """How many months a bill covers: its own period, or - for a bill made without one (the console's manual invoice before the
    account has a billing period) - the school's current term. None when neither is known: then nothing is taken, and the rewards
    wait for the next bill rather than being spent against a length that was guessed."""
    months = months_in(period_start, period_end)
    if months:
        return months
    from apps.billing.academic_periods import active_term_for_school, term_bounds
    from apps.schools.models import School

    school = School.objects.filter(id=school_id).first()
    term = active_term_for_school(school, as_of_date=timezone.localdate()) if school else None
    return months_in(*term_bounds(term)) if term else None


def take_rewards(school_id, fee, *, period_start, period_end):
    """The fee with the school's rewards taken off, and what was taken (pass it to record_uses once the bill exists).

    Must run inside the transaction that creates the bill: the rewards are locked until it commits, so two bills can never spend
    the same month.
    """
    months = bill_months(school_id, period_start, period_end)
    if not months or fee.fixed_fee_minor <= 0:
        return fee, []
    rewards = list(usable(school_id).select_for_update())
    taken = _plan(rewards, fee.fixed_fee_minor, months)
    off = sum(t.amount_minor for t in taken)
    if not taken:
        return fee, []
    return replace(fee, fixed_fee_minor=fee.fixed_fee_minor - off, discount_minor=fee.discount_minor + off), taken


def record_uses(invoice, taken: list[Taken]) -> list[dict]:
    """Spends what take_rewards planned, against the bill now made. Returns a summary for the bill's metadata."""
    summary = []
    with transaction.atomic():
        for t in taken:
            RewardUse.objects.create(reward=t.reward, invoice=invoice, months=t.months, amount_minor=t.amount_minor)
            t.reward.months_left -= t.months
            t.reward.save(update_fields=["months_left"])
            summary.append(
                {
                    "rewardId": str(t.reward.id),
                    "label": describe(t.reward.percent_off, t.reward.months),
                    "months": t.months,
                    "amountMinor": t.amount_minor,
                }
            )
    return summary


def give_back(invoice) -> int:
    """Returns the months a bill took, when that bill is cancelled before anyone paid it (the owner chose another way to pay).
    Answers how many months came back. A cancelled reward stays cancelled: its months are not revived."""
    returned = 0
    with transaction.atomic():
        for use in RewardUse.objects.select_related("reward").select_for_update().filter(invoice=invoice):
            reward = use.reward
            if reward.cancelled_at is None:
                reward.months_left += use.months
                reward.save(update_fields=["months_left"])
                returned += use.months
            use.delete()
    return returned
