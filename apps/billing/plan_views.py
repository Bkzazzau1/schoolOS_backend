"""The school's own plan, from its Subscription page.

  GET  schools/<id>/plan/          the packages and their prices for its number of students, every feature with
                                   its own ticked, the free start, its bills
  POST schools/<id>/plan/pay/      {package, cadence: "term" | "year" | "upgrade"}: make the bill and open a
                                   Paystack checkout (without a package: the one it has now, or the first)
  POST schools/<id>/plan/check/    {reference}: after coming back from Paystack, whether it was paid

Seeing the plan: whoever manages billing for the school's account, or the school's proprietor.
Paying and checking: only whoever manages billing (the account owner or a billing administrator).
"""

from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import active_membership
from apps.schools.models import School

from .school_plan import PlanProblem, check_payment, start_payment, summary
from .views import _school_billing_authority


def _school(school_id) -> School:
    school = School.objects.filter(pk=school_id, is_active=True).select_related("organization").first()
    if school is None:
        raise PermissionDenied("You do not have access to this school.")
    return school


def _payer(request, school_id) -> School:
    school = _school(school_id)
    if not _school_billing_authority(request.user, school):
        raise PermissionDenied("Only the school's owner, or whoever manages its SkulGen billing, can pay.")
    return school


def _text(request, key: str) -> str:
    value = request.data.get(key) if hasattr(request.data, "get") else None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({"message": f"{key} is required."})
    return value.strip()


class SchoolPlanView(APIView):
    def get(self, request, school_id):
        school = _school(school_id)
        can_pay = _school_billing_authority(request.user, school)
        if not can_pay:
            membership = active_membership(request.user, school_id, bypass_subscription_check=True)
            if membership is None or membership.role != "proprietor":
                raise PermissionDenied("Only the school's owner can see its SkulGen plan.")
        return Response(summary(school, can_pay=can_pay))


class SchoolPlanPayView(APIView):
    def post(self, request, school_id):
        school = _payer(request, school_id)
        try:
            package = request.data.get("package") if hasattr(request.data, "get") else ""
            result = start_payment(school, _text(request, "cadence"), actor=request.user,
                                   package_code=package if isinstance(package, str) else "")
        except PlanProblem as problem:
            raise ValidationError({"message": problem.message}) from problem
        return Response(result, status=status.HTTP_201_CREATED)


class SchoolPlanCheckView(APIView):
    def post(self, request, school_id):
        school = _payer(request, school_id)
        try:
            result = check_payment(school, _text(request, "reference"))
        except PlanProblem as problem:
            raise ValidationError({"message": problem.message}) from problem
        return Response(result)
