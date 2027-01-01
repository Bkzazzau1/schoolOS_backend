"""The school's side of staff self-registration (apps/invitations/join.py), for the owner, principal and
administrator. Deciding on a registration is not here: it is a staff proposal, approved or declined at
staff/schools/<school>/proposals/<id>/approve|reject/ like any other.

  GET    owner/schools/<s>/staff-join/                            the shared link, recent email invitations
  POST   owner/schools/<s>/staff-join/shared-link/   {fresh?}     the shared link (a new one when fresh)
  DELETE owner/schools/<s>/staff-join/shared-link/                turn the shared link off
  POST   owner/schools/<s>/staff-join/invitations/   {email}      send a link to one address
  POST   owner/schools/<s>/staff-join/invitations/<id>/resend/    send it again
  DELETE owner/schools/<s>/staff-join/invitations/<id>/           cancel it
"""

from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected
from apps.core.permissions import require_membership
from apps.staff.constants import INVITER_ROLES

from . import join
from .service import InvitationError
from .views_public import error_response

_ROLES = sorted(INVITER_ROLES)


def _refused(rejected: Rejected) -> Response:
    return Response({"code": "rejected", "message": rejected.message}, status=422)


class JoinOverviewView(APIView):
    def get(self, request, school_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        try:
            return Response(join.overview(member.school))
        except InvitationError as error:
            return error_response(error)


class SharedLinkBody(serializers.Serializer):
    fresh = serializers.BooleanField(required=False, default=False)


class SharedLinkView(APIView):
    def post(self, request, school_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        body = SharedLinkBody(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            link = join.shared_link(member.school, by=member, fresh=body.validated_data["fresh"])
            return Response({"url": join.url_for(link), "expiresAt": link.expires_at.isoformat()})
        except InvitationError as error:
            return error_response(error)

    def delete(self, request, school_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        join.turn_off_shared(member.school)
        return Response({"ok": True})


class InviteBody(serializers.Serializer):
    email = serializers.CharField(max_length=254)


class InvitationsView(APIView):
    def post(self, request, school_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        body = InviteBody(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            link = join.invite(member.school, body.validated_data["email"], by=member)
            return Response(join.describe_invitation(link), status=201)
        except Rejected as rejected:
            return _refused(rejected)
        except InvitationError as error:
            return error_response(error)


class InvitationResendView(APIView):
    def post(self, request, school_id, link_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        try:
            return Response(join.describe_invitation(join.resend(member.school, link_id)))
        except Rejected as rejected:
            return _refused(rejected)
        except InvitationError as error:
            return error_response(error)


class InvitationView(APIView):
    def delete(self, request, school_id, link_id):
        member = require_membership(request.user, school_id, roles=_ROLES)
        try:
            join.cancel(member.school, link_id)
        except InvitationError as error:
            return error_response(error)
        return Response({"ok": True})
