import logging
from dataclasses import dataclass

from django.conf import settings
from django.db import IntegrityError, InterfaceError, OperationalError, transaction
from django.utils import timezone
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework.exceptions import APIException, PermissionDenied

from apps.billing.packages import refusal_for_change
from apps.billing.premium_access import require_premium_entitlement
from apps.core.errors import Rejected
from apps.core.permissions import active_membership

from . import registry
from .access_tiers import bypasses_subscription_gate, premium_code_for
from .models import MutationLog, SyncRecord

logger = logging.getLogger(__name__)

ACCEPTED = "accepted"
CONFLICT = "conflict"
REJECTED = "rejected"


@dataclass(frozen=True)
class Outcome:
    disposition: str
    server_version: int | None = None
    message: str = ""
    #: False only for a premium-payment-pending refusal (apps.billing.premium_access). Every
    #: other outcome - accepted, conflict, or an ordinary validation/authorization rejection -
    #: is intrinsic to the mutation itself and safe to remember forever under its id, the same
    #: as before. A payment-pending refusal is judged against the school's *current* invoice
    #: state, which can legitimately change after the fact (the school pays), so memorizing it
    #: would wrongly keep refusing the exact same mutation id forever even after payment -
    #: apply_mutation() skips MutationLog for this one case so a genuine retry (whether the
    #: person acts again, which the app's own offline queue already sends under a new id, or
    #: the rarer same-id retry after a dropped response) is re-judged fresh every time.
    cacheable: bool = True


def apply_mutation(user, data: dict) -> Outcome:
    """Decide one queued mutation from the app and apply it if allowed.

    Returns accepted, conflict (someone else changed the record first) or
    rejected (not allowed or not valid). The same mutation id always gets the
    same answer on a retry, so retrying after a lost response is safe - except
    a premium-payment-pending rejection (Outcome.cacheable=False), which is
    judged fresh every time against the school's current invoice state, since
    paying the invoice must let an identical retry succeed.

    Raises PermissionDenied when the caller has no such membership. That is a
    problem with the caller's identity rather than with the mutation, so it is
    not recorded as a decision.

    An essential or financial-continuity entity type (apps.sync.access_tiers) bypasses the
    subscription gate entirely - unpaid schools can still start a term, enroll students and
    manage records. Everything else keeps today's exact behaviour: blocked once the
    organization's subscription is restricted or suspended.
    """
    membership = active_membership(
        user,
        data["tenantId"],
        membership_id=data["membershipId"],
        bypass_subscription_check=bypasses_subscription_gate(data["entityType"]),
    )
    if membership is None:
        raise PermissionDenied("You are not a member of this school.")

    with transaction.atomic():
        previous = MutationLog.objects.filter(
            school=membership.school, mutation_id=data["id"]
        ).first()
        if previous is not None:
            if previous.membership_id != membership.id:
                return Outcome(REJECTED, message="This mutation id is already in use.")
            return Outcome(previous.disposition, previous.server_version, previous.message)

        outcome = _decide(membership, data)
        if outcome.cacheable:
            MutationLog.objects.create(
                school=membership.school,
                mutation_id=data["id"],
                membership=membership,
                entity_type=data["entityType"],
                entity_id=data["entityId"],
                operation=data["operation"],
                disposition=outcome.disposition,
                server_version=outcome.server_version,
                message=outcome.message,
            )
        return outcome


def _decide(membership, data: dict) -> Outcome:
    entity_type = data["entityType"]
    entity_id = data["entityId"]
    operation = data["operation"]
    base_version = data.get("baseVersion")

    handler = registry.get(entity_type)
    if handler is None and not settings.SYNC_ALLOW_UNLISTED_ENTITY_TYPES:
        return Outcome(REJECTED, message="This kind of record is not accepted yet.")

    record = (
        SyncRecord.objects.select_for_update()
        .filter(school=membership.school, entity_type=entity_type, entity_id=entity_id)
        .first()
    )
    ctx = registry.MutationContext(
        membership=membership,
        operation=operation,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=data.get("payload") or {},
        existing=record.payload if record is not None and not record.deleted else None,
        now=timezone.now().isoformat(),
    )

    try:
        with transaction.atomic():
            return _judge(membership, record, ctx, handler, entity_type, operation, base_version)
    except Rejected as rejected:
        return Outcome(REJECTED, message=rejected.message)
    except (OperationalError, InterfaceError):
        raise  # the database itself is unavailable: a 5xx, and the app tries again later
    except (APIException, DjangoPermissionDenied, Http404):
        raise  # an answer the API already gives on purpose (403, 404, ...)
    except Exception:
        # A fault in the school server's own code. Refuse this one change (not remembered, so a retry after
        # the fix is judged afresh) rather than answer 500: the app treats a 500 as "offline" and would hold
        # every later change from that phone behind this one for ever.
        logger.exception("sync push failed: %s %s %s", entity_type, operation, entity_id)
        return Outcome(
            REJECTED,
            message="The school server could not save this change. SkulGen has been told; try again later.",
            cacheable=False,
        )


def _judge(membership, record, ctx, handler, entity_type, operation, base_version) -> Outcome:
    if handler is not None:
        handler.authorize(ctx)
    if settings.PREMIUM_ENFORCEMENT_ENABLED:
        premium_code = premium_code_for(entity_type, ctx.payload)
        if premium_code is not None:
            try:
                require_premium_entitlement(membership.school, code=premium_code)
            except PermissionDenied as refused:
                # Judged against the school's invoice state right now, which can change
                # (the school pays) - never memorized, so a later retry is re-judged fresh.
                return Outcome(REJECTED, message=str(refused), cacheable=False)
        # New work in a feature the school's package does not include (reading it is never refused).
        outside = refusal_for_change(membership.school, entity_type)
        if outside is not None:
            return Outcome(REJECTED, message=outside, cacheable=False)
    if operation == "create":
        return _create(membership, record, ctx, handler)
    return _change(membership, record, ctx, handler, base_version)


def _stored_payload(handler, ctx):
    return handler.clean(ctx) if handler is not None else ctx.payload


def _create(membership, record, ctx, handler) -> Outcome:
    if record is not None and record.deleted and handler is not None and handler.revives_deleted:
        return _revive(membership, record, ctx, handler)
    if record is not None:
        return Outcome(CONFLICT, record.version, "This record already exists on the server.")
    payload = _stored_payload(handler, ctx)
    try:
        with transaction.atomic():
            created = SyncRecord.objects.create(
                school=membership.school,
                entity_type=ctx.entity_type,
                entity_id=ctx.entity_id,
                payload=payload,
                updated_by=membership,
            )
            if handler is not None:
                handler.after_write(ctx, payload)  # a Rejected here undoes the create
    except IntegrityError:
        # Another device created it at the same moment.
        existing = SyncRecord.objects.get(
            school=membership.school, entity_type=ctx.entity_type, entity_id=ctx.entity_id
        )
        return Outcome(CONFLICT, existing.version, "This record already exists on the server.")
    return Outcome(ACCEPTED, created.version)


def _revive(membership, record, ctx, handler) -> Outcome:
    """A create over a deleted record, for kinds that allow it (EntityHandler.revives_deleted): checked exactly like a new
    record (ctx.existing is None for a deleted one), and stored as a new version so every device downloads it."""
    payload = _stored_payload(handler, ctx)
    with transaction.atomic():
        record.payload = payload
        record.deleted = False
        record.version += 1
        record.updated_by = membership
        record.save()
        handler.after_write(ctx, payload)  # a Rejected here undoes the revival
    return Outcome(ACCEPTED, record.version)


def _change(membership, record, ctx, handler, base_version) -> Outcome:
    if record is None:
        return Outcome(REJECTED, message="This record does not exist on the server.")
    if record.deleted:
        return Outcome(CONFLICT, record.version, "This record was deleted on the server.")
    # A changed record is a conflict only when the app says which version it
    # started from. Chained offline edits (create then update before the first
    # sync) legitimately have no base version.
    if base_version is not None and base_version != record.version:
        return Outcome(CONFLICT, record.version, "This record changed on the server first.")

    stored = _stored_payload(handler, ctx) if ctx.operation == "update" else None
    with transaction.atomic():
        if stored is not None:
            record.payload = stored
        else:
            record.deleted = True
        record.version += 1
        record.updated_by = membership
        record.save()
        if stored is not None and handler is not None:
            handler.after_write(ctx, stored)  # a Rejected here undoes the update
    return Outcome(ACCEPTED, record.version)
