from typing import Any

from apps.core.errors import Rejected
from apps.owner.jobs import campus
from apps.core.validation import choice, integer, text
from apps.sync.registry import EntityHandler, MutationContext

from .models import BadDebtStatus, PublicationReason
from .services import (
    BAD_DEBT_ENTITY,
    advance_status,
    classify,
    publish_to_transferverify,
    replace_current_sync_payload,
    resolve,
    serialize_classification,
    update_classification,
    withdraw_publication,
)
from .visibility import bad_debt_classification_visible_payload


class BadDebtClassificationHandler(EntityHandler):
    """A school's own private bad debt classification. Authority for most
    actions is duty-based (the Proprietor, or a Finance delegate holding the
    finance.bad_debt_classification duty - see apps.transferverify.services),
    not role-based, so no fixed `roles` set applies: every action is
    re-checked independently of which role the acting membership happens to
    hold, the same way apps.concessions already works. publish and
    withdrawPublication are the one exception - always Proprietor-only, never
    delegable, because that is the action that would make a school's private
    financial fact reachable by another school.
    """

    entity_type = BAD_DEBT_ENTITY

    def authorize(self, ctx: MutationContext) -> None:
        if ctx.operation == "delete":
            raise Rejected("A bad debt classification is a historical record and cannot be deleted.")

    def visible(self, membership, payload):
        return bad_debt_classification_visible_payload(membership, payload)

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        p = ctx.payload
        entity_id = text(p, "id", max_len=128)
        if entity_id != ctx.entity_id:
            raise Rejected("id must match the classification entity id.")
        action = choice(
            p.get("action"),
            {"classify", "update", "advanceStatus", "resolve", "publish", "withdrawPublication"},
            "action",
        )
        cleaned: dict[str, Any] = {"id": entity_id, "action": action}
        for about in (ctx.existing or {}, p if action == "classify" else {}):
            if about.get("studentId") and not campus.sees_student_id(ctx.membership, about["studentId"]):
                raise Rejected("You look after one campus only, and this pupil is not on it.")
        if action == "classify":
            cleaned["studentId"] = text(p, "studentId", max_len=64)
            cleaned["outstandingAmountMinor"] = integer(p, "outstandingAmountMinor", minimum=1)
            cleaned["reason"] = text(p, "reason", max_len=2000, required=False)
            cleaned["notes"] = text(p, "notes", max_len=2000, required=False)
            cleaned["evidenceReference"] = text(p, "evidenceReference", max_len=200, required=False)
        elif action == "update":
            if "outstandingAmountMinor" in p:
                cleaned["outstandingAmountMinor"] = integer(p, "outstandingAmountMinor", minimum=1)
            cleaned["reason"] = text(p, "reason", max_len=2000, required=False)
            cleaned["notes"] = text(p, "notes", max_len=2000, required=False)
            cleaned["evidenceReference"] = text(p, "evidenceReference", max_len=200, required=False)
        elif action == "advanceStatus":
            # Never OUTSTANDING (that's only the starting state) or RESOLVED
            # (that has its own dedicated, always-available action below).
            cleaned["status"] = choice(
                p.get("status"),
                {BadDebtStatus.RECOVERY_IN_PROGRESS.value, BadDebtStatus.BAD_DEBT.value},
                "status",
            )
        elif action == "resolve":
            cleaned["note"] = text(p, "note", max_len=2000, required=False)
        elif action == "publish":
            cleaned["reason"] = choice(p.get("reason"), set(PublicationReason.values), "reason")
            cleaned["note"] = text(p, "note", max_len=2000, required=False)
            raw_scope = p.get("associationIds")
            if raw_scope is None:
                cleaned["associationIds"] = []
            elif isinstance(raw_scope, list) and all(isinstance(value, str) for value in raw_scope):
                cleaned["associationIds"] = raw_scope
            else:
                raise Rejected("associationIds must be a list of association ids.")
        # withdrawPublication needs nothing beyond id/action.
        return cleaned

    def after_write(self, ctx: MutationContext, stored: dict[str, Any]) -> None:
        action = stored["action"]
        if action == "classify":
            item = classify(membership=ctx.membership, payload=stored, publish_sync=False)
        elif action == "update":
            item = update_classification(
                membership=ctx.membership, external_id=stored["id"], payload=stored, publish_sync=False
            )
        elif action == "advanceStatus":
            item = advance_status(
                membership=ctx.membership, external_id=stored["id"], status=stored["status"], publish_sync=False
            )
        elif action == "resolve":
            item = resolve(
                membership=ctx.membership, external_id=stored["id"], note=stored.get("note", ""), publish_sync=False
            )
        elif action == "publish":
            item = publish_to_transferverify(
                membership=ctx.membership, external_id=stored["id"], reason=stored["reason"],
                note=stored.get("note", ""), association_ids=stored.get("associationIds") or [], publish_sync=False,
            )
        elif action == "withdrawPublication":
            item = withdraw_publication(membership=ctx.membership, external_id=stored["id"], publish_sync=False)
        else:
            raise Rejected("Unsupported bad debt classification action.")

        canonical = serialize_classification(item)
        replace_current_sync_payload(
            school=ctx.membership.school,
            entity_type=BAD_DEBT_ENTITY,
            entity_id=ctx.entity_id,
            payload=canonical,
            actor=ctx.membership,
        )
        stored.clear()
        stored.update(canonical)


HANDLERS = [BadDebtClassificationHandler()]
