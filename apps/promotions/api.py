"""GET/POST /api/v1/schools/<school>/rewards/ - a school's own rewards and invites, for the people who pay its SkulGen bills.

GET   its rewards (free months and discounts, with what is left), the codes it has used, and its invite code with the schools it
      invited.
POST  {"code": "..."} uses a promo code or another school's invite code. 400 {"message": ...} says why a code cannot be used.

Only the account's owner or billing administrator (or, for an early school with no account, its proprietor): rewards come off the
school's SkulGen bills, which only they see.
"""

from collections.abc import Mapping

from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.schools.models import Membership, Role, School

from . import referrals
from .codes import use_code
from .models import PromoRedemption, Reward
from .rewards import RewardProblem, describe, serialize


def _pays_for(user, school) -> bool:
    from apps.billing.views import _school_billing_authority

    if school.organization_id is None:
        return Membership.objects.filter(user=user, school=school, role=Role.PROPRIETOR, is_active=True).exists()
    return _school_billing_authority(user, school)


def _school_for(request, school_id) -> School:
    school = School.objects.filter(pk=school_id, is_active=True).select_related("organization").first()
    if school is None or not _pays_for(request.user, school):
        raise PermissionDenied("Only the people who pay for this school's SkulGen account can see its rewards.")
    return school


def rewards_payload(school) -> dict:
    rewards = Reward.objects.filter(school=school).select_related("promo_code", "referral__referrer", "referral__referred")
    rewards = sorted(rewards, key=lambda r: (r.status != "active", -r.created_at.timestamp()))
    used = PromoRedemption.objects.filter(school=school).select_related("promo_code").order_by("-created_at")
    return {
        "schoolId": str(school.id),
        "rewards": [serialize(r) for r in rewards],
        "monthsLeft": sum(r.months_left for r in rewards if r.status == "active"),
        "codesUsed": [
            {"code": u.promo_code.code, "label": describe(u.reward.percent_off, u.reward.months), "usedAt": u.created_at.isoformat()}
            for u in used
        ],
        "invites": referrals.summary_for(school),
    }


class SchoolRewardsView(APIView):
    def get(self, request, school_id):
        return Response(rewards_payload(_school_for(request, school_id)))

    def post(self, request, school_id):
        school = _school_for(request, school_id)
        if not isinstance(request.data, Mapping) or not isinstance(request.data.get("code"), str):
            raise ValidationError({"message": "Enter the code."})
        try:
            result = use_code(school, request.data["code"], actor=request.user, how="app")
        except RewardProblem as problem:
            raise ValidationError({"message": problem.message}) from problem
        return Response({**rewards_payload(school), "message": result["message"], "kind": result["kind"]})
