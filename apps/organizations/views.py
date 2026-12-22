from collections.abc import Mapping

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.schools.models import School
from apps.schools.places import STATE_LABELS, STATE_VALUES, set_place

from .models import OrganizationMembership
from .services import (
    create_organization,
    provision_school,
    serialize_organization_membership,
    serialize_school_membership,
)


def _request_payload(request) -> Mapping:
    if not isinstance(request.data, Mapping):
        raise ValidationError({"message": "The request body must be a JSON object."})
    return request.data


def _organization_membership(user, organization_id):
    membership = (
        OrganizationMembership.objects.select_related("organization")
        .filter(
            user=user,
            organization_id=organization_id,
            is_active=True,
            organization__is_active=True,
        )
        .first()
    )
    if membership is None:
        raise PermissionDenied("You do not have access to this organization.")
    return membership


def _school_payload(school: School) -> dict:
    return {
        "id": str(school.id),
        "organizationId": str(school.organization_id) if school.organization_id else None,
        "name": school.name,
        "schoolType": school.school_type,
        "location": school.location,
        "state": school.state,
        "stateLabel": STATE_LABELS.get(school.state, ""),
        "lga": school.lga,
        "isActive": school.is_active,
    }


class OrganizationListCreateView(APIView):
    """List the person's account-level memberships or create an organization."""

    def get(self, request):
        memberships = (
            OrganizationMembership.objects.select_related("organization")
            .filter(
                user=request.user,
                is_active=True,
                organization__is_active=True,
            )
            .order_by("organization__name", "role")
        )
        return Response(
            {"organizations": [serialize_organization_membership(m) for m in memberships]}
        )

    def post(self, request):
        payload = _request_payload(request)
        name = payload.get("name")
        if not isinstance(name, str):
            raise ValidationError({"message": "Enter an organization name."})
        organization, membership = create_organization(actor=request.user, name=name)
        return Response(
            {
                "organization": {
                    "id": str(organization.id),
                    "name": organization.name,
                    "slug": organization.slug,
                },
                "membership": serialize_organization_membership(membership),
            },
            status=status.HTTP_201_CREATED,
        )


class OrganizationSchoolsView(APIView):
    """Schools owned by an organization, and the atomic create-school command."""

    def get(self, request, organization_id):
        _organization_membership(request.user, organization_id)
        schools = School.objects.filter(
            organization_id=organization_id,
            is_active=True,
        ).order_by("name")
        return Response({"schools": [_school_payload(school) for school in schools]})

    def post(self, request, organization_id):
        payload = _request_payload(request)
        name = payload.get("name")
        school_type = payload.get("schoolType")
        location = payload.get("location")
        if not isinstance(name, str):
            raise ValidationError({"message": "Enter the school name."})
        if not isinstance(school_type, str):
            raise ValidationError({"message": "Choose a school type."})
        if not isinstance(location, str):
            raise ValidationError({"message": "Enter the school location."})

        # State and LGA are asked for by builds from 29 on; older builds don't send them.
        state = payload.get("state") or ""
        lga = payload.get("lga") or ""
        if not isinstance(state, str) or (state and state not in STATE_VALUES):
            raise ValidationError({"message": "Choose the school's state from the list."})
        if not isinstance(lga, str):
            raise ValidationError({"message": "Enter the school's LGA."})
        # A promo code or another school's invite code, typed while creating the school (builds from 36 on). A code that
        # cannot be used stops the whole creation, so the owner can correct it or clear it rather than lose the reward.
        code = payload.get("code") or ""
        if not isinstance(code, str):
            raise ValidationError({"message": "Enter the code as text."})

        code_message = ""
        with transaction.atomic():
            school, membership = provision_school(
                actor=request.user,
                organization_id=organization_id,
                name=name,
                school_type=school_type,
                location=location,
            )
            if state or lga:
                set_place(school, state=state, lga=lga)
            # Every new school starts with 30 days free, everything open; it may pay at any time.
            from apps.billing.school_plan import give_free_start

            give_free_start(school)
            if code.strip():
                from apps.promotions.codes import use_code
                from apps.promotions.rewards import RewardProblem

                try:
                    code_message = use_code(school, code, actor=request.user, how="app")["message"]
                except RewardProblem as problem:
                    raise ValidationError({"message": problem.message, "field": "code"}) from problem
        return Response(
            {
                "school": _school_payload(school),
                "membership": serialize_school_membership(membership),
                "codeMessage": code_message,
            },
            status=status.HTTP_201_CREATED,
        )


class OrganizationSchoolPlaceView(APIView):
    """PUT organizations/<org>/schools/<school>/place/ {state, lga}

    Which state and LGA one of the organization's schools is in - for schools
    created before the app asked. Only the account's owner or administrator.
    """

    def put(self, request, organization_id, school_id):
        membership = _organization_membership(request.user, organization_id)
        if not membership.can_create_schools:
            raise PermissionDenied("Your account role cannot change this organization's schools.")
        school = School.objects.filter(id=school_id, organization_id=organization_id, is_active=True).first()
        if school is None:
            raise PermissionDenied("This school is not in your organization.")
        payload = _request_payload(request)
        state, lga = payload.get("state"), payload.get("lga")
        if not isinstance(state, str) or not state:
            raise ValidationError({"message": "Choose the school's state."})
        if not isinstance(lga, str) or not lga.strip():
            raise ValidationError({"message": "Enter the school's LGA."})
        try:
            set_place(school, state=state, lga=lga)
        except ValueError as problem:
            raise ValidationError({"message": str(problem)}) from problem
        return Response({"school": _school_payload(school)})
