"""Console Marketing: promo codes and referrals (apps.promotions).

  promo_codes      every promo code: its reward, how many schools used it, whether it still works
  promo_edit       make a code, or change one
  promo_detail     one code and the schools that used it; switch it off or on
  referrals        what an invite earns (the programme), every invite, and the schools that invite most
"""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.promotions.codes import save_promo
from apps.promotions.models import PromoCode, PromoRedemption, Referral, ReferralProgram, ReferralStatus, Reward, RewardUse
from apps.promotions.referrals import cancel_referral, referrer_text, save_program, welcome_text
from apps.promotions.rewards import MAX_MONTHS, RewardProblem, describe


def promo_state(promo: PromoCode) -> tuple[str, str]:
    """(words, tone) for whether a code works today."""
    today = timezone.localdate()
    if not promo.is_active:
        return "Switched off", "muted"
    if promo.starts_on and today < promo.starts_on:
        return "Not started", "warn"
    if promo.ends_on and today > promo.ends_on:
        return "Ended", "muted"
    if promo.max_uses is not None and promo.uses >= promo.max_uses:
        return "Used up", "muted"
    return "Working", "good"


@staff_member_required
def promo_codes(request):
    promos = list(PromoCode.objects.annotate(uses=Count("redemptions")).order_by("-created_at"))
    for promo in promos:
        promo.reward_label = describe(promo.percent_off, promo.months)
        promo.state, promo.tone = promo_state(promo)
    rewards = Reward.objects.filter(source="promo")
    return render(
        request,
        "console/promo_codes.html",
        {
            "tab": "promo",
            "promos": promos,
            "working": sum(1 for p in promos if p.state == "Working"),
            "schools": PromoRedemption.objects.values("school").distinct().count(),
            "months_given": rewards.aggregate(n=Sum("months"))["n"] or 0,
            "taken_off_minor": RewardUse.objects.filter(reward__source="promo").aggregate(n=Sum("amount_minor"))["n"] or 0,
        },
    )


def _form_values(promo: PromoCode | None) -> dict:
    if promo is None:
        return {"percent_off": 100, "months": 1}
    return {
        "code": promo.code,
        "percent_off": promo.percent_off,
        "months": promo.months,
        "note": promo.note,
        "starts_on": promo.starts_on.isoformat() if promo.starts_on else "",
        "ends_on": promo.ends_on.isoformat() if promo.ends_on else "",
        "max_uses": promo.max_uses or "",
        "new_schools_only": promo.new_schools_only,
    }


def _dates(post) -> dict:
    """The form's dates as dates (an unreadable one is a problem, not ignored)."""
    from datetime import date

    found = {}
    for name in ("starts_on", "ends_on"):
        raw = post.get(name, "").strip()
        try:
            found[name] = date.fromisoformat(raw) if raw else None
        except ValueError:
            raise RewardProblem("Choose the dates with the date picker.")
    return found


@staff_member_required
def promo_edit(request, promo_id=None):
    promo = get_object_or_404(PromoCode, id=promo_id) if promo_id else None
    used = promo.redemptions.exists() if promo else False
    values = _form_values(promo)
    if request.method == "POST":
        post = request.POST
        values = {key: post.get(key, "") for key in ("code", "percent_off", "months", "note", "starts_on", "ends_on", "max_uses")}
        values["new_schools_only"] = post.get("new_schools_only") == "on"
        try:
            saved = save_promo({**values, **_dates(post)}, actor=request.user, promo=promo)
        except RewardProblem as problem:
            messages.error(request, problem.message)
        else:
            messages.success(request, f"{saved.code} saved: {describe(saved.percent_off, saved.months)}.")
            return redirect(reverse("console:promo_detail", args=[saved.id]))
    return render(
        request,
        "console/promo_code_form.html",
        {"tab": "promo", "promo": promo, "values": values, "used": used, "max_months": MAX_MONTHS},
    )


@staff_member_required
def promo_detail(request, promo_id):
    promo = get_object_or_404(PromoCode.objects.annotate(uses=Count("redemptions")), id=promo_id)
    if request.method == "POST":
        action = request.POST.get("action")
        if action in ("switch_off", "switch_on"):
            promo.is_active = action == "switch_on"
            promo.save(update_fields=["is_active", "updated_at"])
            messages.success(request, f"{promo.code} is {'working again' if promo.is_active else 'switched off: schools can no longer use it'}.")
        return redirect(reverse("console:promo_detail", args=[promo.id]))
    promo.reward_label = describe(promo.percent_off, promo.months)
    promo.state, promo.tone = promo_state(promo)
    redemptions = (
        PromoRedemption.objects.filter(promo_code=promo)
        .select_related("school", "reward", "redeemed_by")
        .annotate(taken_off=Sum("reward__uses__amount_minor"))
        .order_by("-created_at")
    )
    return render(request, "console/promo_code_detail.html", {"tab": "promo", "promo": promo, "redemptions": redemptions})


@staff_member_required
def referrals(request):
    program = ReferralProgram.current()
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "program":
                post = request.POST
                save_program(
                    {
                        "is_active": post.get("is_active") == "on",
                        "referrer_percent_off": post.get("referrer_percent_off"),
                        "referrer_months": post.get("referrer_months"),
                        "welcome_percent_off": post.get("welcome_percent_off"),
                        "welcome_months": post.get("welcome_months"),
                    },
                    actor=request.user,
                )
                messages.success(request, "Invite rewards saved. They apply to invites from now on; rewards already given stay as they are.")
            elif action == "cancel":
                referral = get_object_or_404(Referral, id=request.POST.get("referral_id"))
                cancel_referral(referral, actor=request.user, reason=request.POST.get("reason", ""))
                messages.success(request, f"The invite of {referral.referred.name} is cancelled.")
        except RewardProblem as problem:
            messages.error(request, problem.message)
        return redirect(reverse("console:referrals"))

    which = request.GET.get("status", "")
    rows = Referral.objects.select_related("referrer", "referred", "rewarding_invoice").order_by("-created_at")
    if which in ReferralStatus.values:
        rows = rows.filter(status=which)
    counts = dict(Referral.objects.values_list("status").annotate(n=Count("id")))
    top = (
        Referral.objects.exclude(status=ReferralStatus.CANCELLED)
        .values("referrer__id", "referrer__name")
        .annotate(invited=Count("id"), rewarded=Count("id", filter=Q(status=ReferralStatus.REWARDED)))
        .order_by("-rewarded", "-invited", "referrer__name")[:10]
    )
    return render(
        request,
        "console/referrals.html",
        {
            "tab": "referrals",
            "program": program,
            "referrer_label": referrer_text(program),
            "welcome_label": welcome_text(program),
            "rows": rows[:300],
            "which": which,
            "statuses": ReferralStatus.choices,
            "counts": {status: counts.get(status, 0) for status in ReferralStatus.values},
            "total": sum(counts.values()),
            "top": top,
            "max_months": MAX_MONTHS,
        },
    )


# --- One school's rewards, on its console page (school_views.school_detail) -----------------------------------------------------


def school_rewards(school) -> dict:
    from apps.promotions.codes import invite_code_for
    from apps.promotions.rewards import source_text

    rewards = list(Reward.objects.filter(school=school).select_related("promo_code", "referral__referrer", "referral__referred", "granted_by"))
    rewards.sort(key=lambda r: (r.status != "active", -r.created_at.timestamp()))
    for reward in rewards:
        reward.label = describe(reward.percent_off, reward.months)
        reward.from_text = source_text(reward)
    joined_with = Referral.objects.filter(referred=school).select_related("referrer").first()
    invited = Referral.objects.filter(referrer=school).exclude(status=ReferralStatus.CANCELLED)
    return {
        "rewards": rewards,
        "months_left": sum(r.months_left for r in rewards if r.status == "active"),
        "taken_off_minor": RewardUse.objects.filter(reward__school=school).aggregate(n=Sum("amount_minor"))["n"] or 0,
        "invite_code": invite_code_for(school).code if school.is_active else "",
        "joined_with": joined_with,
        "invited": invited.count(),
        "invited_paid": invited.filter(status=ReferralStatus.REWARDED).count(),
        "max_months": MAX_MONTHS,
    }


def handle_reward_action(request, school, action: str) -> bool:
    """The school page's reward forms. Returns False when the action is not one of them."""
    from apps.promotions.models import RewardSource
    from apps.promotions.rewards import cancel, give

    if action not in ("give_reward", "cancel_reward"):
        return False
    try:
        if action == "give_reward":
            reward = give(
                school,
                percent_off=request.POST.get("percent_off"),
                months=request.POST.get("months"),
                source=RewardSource.GRANTED,
                actor=request.user,
                note=request.POST.get("note", ""),
            )
            messages.success(request, f"{school.name} now has {describe(reward.percent_off, reward.months)} more. It comes off its next bills.")
        else:
            reward = get_object_or_404(Reward, id=request.POST.get("reward_id"), school=school)
            cancel(reward, actor=request.user, reason=request.POST.get("reason", ""))
            messages.success(request, f"The rest of {describe(reward.percent_off, reward.months)} is cancelled.")
    except RewardProblem as problem:
        messages.error(request, problem.message)
    return True
