"""Codes a school types: SkulGen's promo codes and other schools' invite codes, in one box.

  normalize(raw)             what a typed code is matched as: capital letters and digits, spaces and dashes dropped
  invite_code_for(school)    the school's own invite code, made the first time it is asked for
  save_promo(...)            the console's new/edit promo code form
  use_code(school, raw, ..)  a school uses a code: a promo code gives a reward now; an invite code links the two schools
                             (apps.promotions.referrals) and gives the welcome reward
"""

import random
import re

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import PromoCode, PromoRedemption, ReferralCode, RewardSource
from .rewards import RewardProblem, check_terms, describe, give

MIN_LENGTH = 4
MAX_LENGTH = 20


def normalize(raw) -> str:
    return re.sub(r"[\s\-]", "", str(raw or "")).upper()


def _well_formed(code: str) -> bool:
    return MIN_LENGTH <= len(code) <= MAX_LENGTH and re.fullmatch(r"[A-Z0-9]+", code) is not None


def code_taken(code: str, *, except_promo=None) -> bool:
    promos = PromoCode.objects.filter(code=code)
    if except_promo is not None:
        promos = promos.exclude(pk=except_promo.pk)
    return promos.exists() or ReferralCode.objects.filter(code=code).exists()


def _invite_prefix(name: str) -> str:
    """The first word of the school's name that has letters, up to six of them: 'St. Kings College' -> KINGS."""
    for word in str(name or "").split():
        letters = re.sub(r"[^A-Za-z]", "", word).upper()
        if len(letters) >= 3 and letters not in {"THE", "AND"}:
            return letters[:6]
    return "SCHOOL"


def invite_code_for(school) -> ReferralCode:
    existing = ReferralCode.objects.filter(school=school).first()
    if existing is not None:
        return existing
    prefix = _invite_prefix(school.name)
    for _ in range(40):
        code = f"{prefix}{random.randint(1000, 9999)}"
        if code_taken(code):
            continue
        try:
            with transaction.atomic():
                return ReferralCode.objects.create(school=school, code=code)
        except IntegrityError:  # someone else made this school's code, or the same code, at the same moment
            existing = ReferralCode.objects.filter(school=school).first()
            if existing is not None:
                return existing
    raise RuntimeError("Could not make an invite code.")


def save_promo(data: dict, *, actor=None, promo: PromoCode | None = None) -> PromoCode:
    """Checks and saves the console's promo code form. Raises RewardProblem.

    Once a code has been used, its letters stay as they are (schools have it on their bills); everything else may change, and a
    change only affects schools that use it from then on - rewards already given keep their own copy.
    """
    code = normalize(data.get("code"))
    if promo is not None and promo.redemptions.exists() and code != promo.code:
        raise RewardProblem("This code has been used, so its letters cannot change. Make a new code instead.")
    if not _well_formed(code):
        raise RewardProblem(f"A code is {MIN_LENGTH} to {MAX_LENGTH} capital letters and numbers, such as LAUNCH2027.")
    if code_taken(code, except_promo=promo):
        raise RewardProblem(f"{code} is already in use, as a promo code or a school's invite code.")
    percent_off, months = check_terms(data.get("percent_off"), data.get("months"))
    starts_on, ends_on = data.get("starts_on") or None, data.get("ends_on") or None
    if starts_on and ends_on and ends_on < starts_on:
        raise RewardProblem("The last day cannot be before the first day.")
    max_uses = data.get("max_uses")
    if max_uses in ("", None):
        max_uses = None
    else:
        try:
            max_uses = int(max_uses)
        except (TypeError, ValueError):
            raise RewardProblem("Enter how many schools may use it as a whole number, or leave it empty for no limit.")
        if max_uses < 1:
            raise RewardProblem("At least one school must be able to use it (or leave it empty for no limit).")
    fields = {
        "code": code,
        "percent_off": percent_off,
        "months": months,
        "note": " ".join(str(data.get("note") or "").split())[:300],
        "starts_on": starts_on,
        "ends_on": ends_on,
        "max_uses": max_uses,
        "new_schools_only": bool(data.get("new_schools_only")),
    }
    if promo is None:
        return PromoCode.objects.create(**fields, created_by=actor)
    for name, value in fields.items():
        setattr(promo, name, value)
    promo.save()
    return promo


def has_been_billed(school) -> bool:
    from apps.billing.models import BillingInvoiceLine

    return BillingInvoiceLine.objects.filter(school=school).exists()


def _day(day) -> str:
    return f"{day.day} {day:%B %Y}"


def _promo_problem(promo: PromoCode, school) -> str:
    today = timezone.localdate()
    if not promo.is_active:
        return f"The code {promo.code} has been switched off."
    if promo.starts_on and today < promo.starts_on:
        return f"The code {promo.code} starts on {_day(promo.starts_on)}."
    if promo.ends_on and today > promo.ends_on:
        return f"The code {promo.code} ended on {_day(promo.ends_on)}."
    if PromoRedemption.objects.filter(promo_code=promo, school=school).exists():
        return f"{school.name} has already used {promo.code}."
    if promo.max_uses is not None and promo.redemptions.count() >= promo.max_uses:
        return f"The code {promo.code} has been used by as many schools as it allows."
    if promo.new_schools_only and has_been_billed(school):
        return f"The code {promo.code} is for schools that have not had a SkulGen bill yet."
    return ""


@transaction.atomic
def use_code(school, raw, *, actor=None, how: str = "app") -> dict:
    """A school uses a code. Returns {"kind": "promo"|"invite", "message": ...}. Raises RewardProblem saying why not."""
    from . import referrals

    code = normalize(raw)
    if not _well_formed(code):
        raise RewardProblem("Check the code: it is letters and numbers, such as LAUNCH2027.")
    promo = PromoCode.objects.select_for_update().filter(code=code).first()
    if promo is not None:
        problem = _promo_problem(promo, school)
        if problem:
            raise RewardProblem(problem)
        reward = give(school, percent_off=promo.percent_off, months=promo.months, source=RewardSource.PROMO, promo_code=promo)
        PromoRedemption.objects.create(promo_code=promo, school=school, reward=reward, redeemed_by=actor)
        label = describe(promo.percent_off, promo.months)
        return {"kind": "promo", "message": f"Code {promo.code} added. {school.name} gets {label} on its SkulGen bills."}
    invite = ReferralCode.objects.select_related("school").filter(code=code).first()
    if invite is not None:
        return referrals.join_with(school, invite, actor=actor, how=how)
    raise RewardProblem(f"There is no code {code}. Check it and try again.")
