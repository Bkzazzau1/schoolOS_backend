"""The fingerprints themselves, which never travel with the ordinary sync records.

- GET  schools/<id>/fingerprints/templates/?reader=<reader id>
  Every registered fingerprint at the school, for the phone or tablet the reader is
  attached to. Only for someone who may use a reader, and only naming a reader the
  school has in use.
- GET  schools/<id>/fingerprints/people/
  The pupils and staff whose fingers can be registered. The owner or the administrator.
- POST schools/<id>/fingerprints/enrol/
  {"reader", "kind", "personId", "finger", "template", "consentFrom"} - register one
  finger. The owner or the administrator.
- POST schools/<id>/fingerprints/remove/
  {"kind", "personId", "finger"?} - remove one finger, or all of them. The owner or the
  administrator; a parent for their own child; a member of staff for themselves.
"""

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bankconnect.vault import VaultError
from apps.core.errors import Rejected
from apps.core.permissions import require_membership
from apps.schoollife.community.common import display_name

from . import services, telling
from .models import PersonKind


def _refused(rejected: Rejected) -> Response:
    return Response({"code": "rejected", "message": rejected.message}, status=status.HTTP_400_BAD_REQUEST)


def _membership(request, school_id, roles=None):
    # Attendance and the parents' own choices are never held back by the school's plan.
    return require_membership(
        request.user,
        school_id,
        roles=roles,
        membership_id=request.query_params.get("membership"),
        bypass_subscription_check=True,
    )


class TemplatesView(APIView):
    def get(self, request, school_id):
        membership = _membership(request, school_id, roles=services.OPERATORS)
        reader_id = (request.query_params.get("reader") or "").strip().upper()
        if services.reader_in_use(membership.school_id, reader_id) is None:
            return Response(
                {"code": "reader_not_active", "message": "This reader is not one of the school's activated readers."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            people = services.templates_for(membership.school_id, membership)
        except VaultError:
            return Response(
                {"code": "storage_error", "message": "Fingerprints cannot be read on this server just now."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        response = Response({"readerId": reader_id, "at": services.now_iso(), "people": people})
        response["Cache-Control"] = "no-store"
        return response


class PeopleView(APIView):
    def get(self, request, school_id):
        membership = _membership(request, school_id, roles=services.ENROLLERS)
        return Response(services.candidates(membership.school_id, membership))


class EnrolView(APIView):
    def post(self, request, school_id):
        membership = _membership(request, school_id, roles=services.ENROLLERS)
        data = request.data if isinstance(request.data, dict) else {}
        kind = data.get("kind")
        person_id = data.get("personId")
        before = services.record_of(membership.school_id, kind, person_id) if isinstance(person_id, str) else None
        try:
            summary = services.enrol(
                membership=membership,
                reader_id=str(data.get("reader") or "").strip().upper(),
                kind=kind,
                person_id=person_id,
                finger=data.get("finger"),
                template=data.get("template"),
                consent_from=data.get("consentFrom") or "",
            )
        except Rejected as rejected:
            return _refused(rejected)
        if kind == PersonKind.STUDENT:
            student = services.find_student(membership.school_id, person_id)
            finger = data.get("finger")
            if student is not None:
                telling.tell_registered(
                    student,
                    summary["consentFrom"] if before is None else before.consent_from,
                    display_name(membership),
                    services.FINGER_NAMES[finger],
                )
        return Response(summary)


class RemoveView(APIView):
    def post(self, request, school_id):
        membership = _membership(request, school_id)
        data = request.data if isinstance(request.data, dict) else {}
        kind = data.get("kind")
        person_id = data.get("personId")
        finger = data.get("finger")
        before = services.record_of(membership.school_id, kind, person_id) if isinstance(person_id, str) else None
        whose = services.name_of(before) if before is not None else ""
        try:
            left = services.remove(membership=membership, kind=kind, person_id=person_id, finger=finger)
        except Rejected as rejected:
            return _refused(rejected)
        by = display_name(membership)
        if membership.role in services.ENROLLERS:
            if kind == PersonKind.STUDENT and left is None:
                student = services.find_student(membership.school_id, person_id)
                if student is not None:
                    telling.tell_removed_by_school(student, by)
        else:
            telling.tell_school_removed(membership.school_id, whose, by)
        return Response({"person": left})
