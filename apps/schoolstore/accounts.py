"""A family's STORE account number: asked for from the school's active collection provider the first time the store puts something on the
family's account, and kept for the family's later store purchases.

The provider is called by a job (`run`), never inside a database transaction, in three steps like a fee account's generation: mark the
request as being worked on; call the provider with no lock held; record the account once. The same idempotency key and provider reference
go with every try of one request, so a retry or two workers racing can never make two accounts.

Providers often allow only ONE account per customer unless asked (Monnify says so outright). Where the provider refuses a second account
for a family that already has its fees account - or hands back the fees account's own number - the request fails with a plain explanation
of what the school can ask its provider for, and the Finance Office can try again later.
"""

import hashlib
import logging

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.bankconnect import provider_connections
from apps.bankconnect.models import CollectionProviderConnection
from apps.bankconnect.providers import registry
from apps.bankconnect.providers.base import BadCredentials, ConnectorError, ProviderRejected, ProviderUnavailable, ProvisionRequest
from apps.bankconnect.vault import VaultError
from apps.receivables import collection_accounts
from apps.receivables.errors import Refused
from apps.receivables.models import AccountMode, AccountPurpose, Family

from .models import RequestStatus, StoreAccountRequest

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


def active_connection(school):
    return CollectionProviderConnection.objects.filter(school=school, is_active_provider=True).first()


def _provider_name(connection) -> str:
    connector = registry.get_connector(connection.provider)
    return connector.info.display_name if connector else connection.provider.title()


def ensure_account(family: Family) -> StoreAccountRequest | None:
    """Ask for the family's store account if it has none and none is already being made. Called inside the caller's transaction; the
    provider is called once that transaction has committed."""
    if collection_accounts.live_account(family, AccountPurpose.STORE) is not None:
        return None
    waiting = StoreAccountRequest.objects.filter(family=family, status__in=(RequestStatus.QUEUED, RequestStatus.WORKING)).first()
    if waiting is not None:
        return waiting
    connection = active_connection(family.school)
    if connection is None:
        return None
    number = StoreAccountRequest.objects.filter(family=family).count() + 1
    key = f"store-{family.id.hex}-{number}"
    request = StoreAccountRequest.objects.create(school=family.school, family=family, connection=connection, idempotency_key=key)
    transaction.on_commit(lambda: run_inline(request.id))
    return request


def provider_reference(request: StoreAccountRequest) -> str:
    return "SOS-ST-" + hashlib.sha256(request.idempotency_key.encode()).hexdigest()[:20].upper()


def run_inline(request_id) -> None:
    """For a server with no worker, or to answer the Finance Office quickly: make the account right after the sale."""
    if getattr(settings, "SMART_COLLECTION_INLINE_JOBS", False):
        try:
            run(request_id)
        except Exception:  # never let a provider problem break the sale that was already recorded
            logger.exception("store account request %s failed unexpectedly", request_id)


def drain(limit: int | None = None) -> int:
    """Run waiting requests (the collection worker's round). Returns how many were tried."""
    ids = list(StoreAccountRequest.objects.filter(status=RequestStatus.QUEUED).order_by("created_at").values_list("id", flat=True)[:limit or 50])
    for request_id in ids:
        try:
            run(request_id)
        except Exception:
            logger.exception("store account request %s failed unexpectedly", request_id)
    return len(ids)


def _fail(request_id, code: str, message: str) -> str:
    with transaction.atomic():
        request = StoreAccountRequest.objects.select_for_update().get(pk=request_id)
        if request.status == RequestStatus.DONE:
            return RequestStatus.DONE
        request.status, request.error_code, request.error_message = RequestStatus.FAILED, code[:40], message[:400]
        request.save(update_fields=["status", "error_code", "error_message", "updated_at"])
    _audit(request, "store_account_failed", code=code)
    return RequestStatus.FAILED


def _again(request_id) -> str:
    with transaction.atomic():
        request = StoreAccountRequest.objects.select_for_update().get(pk=request_id)
        request.status, request.error_code, request.error_message = RequestStatus.QUEUED, "provider_unavailable", "The provider did not answer. It will be tried again."
        request.save(update_fields=["status", "error_code", "error_message", "updated_at"])
    return RequestStatus.QUEUED


def _second_account_refused(provider: str, detail: str = "") -> str:
    said = f" {provider} said: \u201c{detail}\u201d" if detail else ""
    return (
        f"{provider} did not make a second account number for this family's store purchases.{said} Many providers give each customer "
        f"only one account unless asked: ask {provider} to allow two accounts per customer, then press Try again. Until then the family "
        "can pay for store items at the counter."
    )


def run(request_id) -> str:
    """Make one family's store account. Returns the request's status afterwards."""
    # -- 1: take the request ----------------------------------------------------------------------------------
    with transaction.atomic():
        request = StoreAccountRequest.objects.select_for_update().select_related("family", "connection", "school").get(pk=request_id)
        if request.status != RequestStatus.QUEUED:
            return request.status
        existing = collection_accounts.live_account(request.family, AccountPurpose.STORE)
        if existing is not None:
            request.status, request.account = RequestStatus.DONE, existing
            request.save(update_fields=["status", "account", "updated_at"])
            return RequestStatus.DONE
        connection = request.connection
        if not connection.is_active_provider:
            request.status, request.error_code = RequestStatus.FAILED, "provider_not_active"
            request.error_message = "The school's collection provider changed before this account was made. Press Try again to use the new one."
            request.save(update_fields=["status", "error_code", "error_message", "updated_at"])
            return RequestStatus.FAILED
        request.status = RequestStatus.WORKING
        request.attempts += 1
        request.save(update_fields=["status", "attempts", "updated_at"])
        family, attempts = request.family, request.attempts

    # -- 2: the provider, with no transaction and no lock -----------------------------------------------------------
    provider = _provider_name(connection)
    try:
        connector, secret = provider_connections.open_for_provider(connection)
    except VaultError:
        provider_connections.record_failure(connection, "vault_error")
        return _fail(request_id, "vault_error", "The stored credential could not be opened. Replace the provider's credentials, then try again.")
    except ConnectorError as error:
        return _fail(request_id, error.code, error.message)
    from apps.smartcollect.generation import customer_of

    try:
        provisioned = connector.provision_family_collection_account(
            secret,
            ProvisionRequest(
                idempotency_key=request.idempotency_key, account_reference=provider_reference(request), family_code=family.code,
                family_name=family.display_name, customer=customer_of(family), account_name=f"{family.display_name} store"[:100],
                mode=AccountMode.STATIC, description=f"School store - {family.display_name}",
            ),
            **provider_connections.provider_call_args(connection),
        )
    except ProviderUnavailable:
        if attempts >= MAX_ATTEMPTS:
            return _fail(request_id, "provider_unavailable", f"{provider} did not answer after several tries. Press Try again when it is back.")
        return _again(request_id)
    except BadCredentials:
        provider_connections.record_failure(connection, "bad_credentials")
        return _fail(request_id, "bad_credentials", f"{provider} did not accept the school's credentials. Replace them, then try again.")
    except ProviderRejected as error:
        return _fail(request_id, error.code, _second_account_refused(provider, error.message))
    except ConnectorError as error:
        return _fail(request_id, error.code, error.message)

    # -- 3: record it, once ----------------------------------------------------------------------------------------------
    try:
        with transaction.atomic():
            request = StoreAccountRequest.objects.select_for_update().get(pk=request_id)
            if request.status == RequestStatus.DONE:
                return RequestStatus.DONE
            account = collection_accounts.create_from_provider(
                family, connection, provisioned, actor=None, mode=AccountMode.STATIC, idempotency_key=request.idempotency_key,
                purpose=AccountPurpose.STORE,
            )
            request.status, request.account, request.error_code, request.error_message = RequestStatus.DONE, account, "", ""
            request.save(update_fields=["status", "account", "error_code", "error_message", "updated_at"])
            from . import ledger

            ledger.sync_account(family)
    except Refused as refused:
        if refused.code == "identifier_in_use":
            # The provider handed back a number the school already has - in practice the family's own FEES account. Fees and store money
            # must never share a number, so it is not used.
            return _fail(request_id, "second_account_refused", _second_account_refused(provider, "it gave back the family's existing account number"))
        return _fail(request_id, refused.code, refused.message)
    except IntegrityError:
        return _fail(request_id, "second_account_refused", _second_account_refused(provider, "it gave back an account number already in use"))
    _audit(request, "store_account_made", account=str(account.id), provider=connection.provider)
    return RequestStatus.DONE


@transaction.atomic
def try_again(actor, family_id) -> StoreAccountRequest:
    """The Finance Office asks again for a family's store account after it could not be made."""
    from .ledger import StoreRefused, _require

    family = Family.objects.filter(school=actor.school if actor else None, id=family_id).first()
    if family is None:
        raise StoreRefused("That family was not found.", "not_found")
    _require(actor, family.school)
    from .ledger import on_campus

    on_campus(actor, family.id)
    if collection_accounts.live_account(family, AccountPurpose.STORE) is not None:
        raise StoreRefused("This family already has a store account.", "account_exists")
    if active_connection(family.school) is None:
        raise StoreRefused("Connect a collection provider first: the family's account number comes from it.", "no_provider")
    request = ensure_account(family)
    if request is None:
        raise StoreRefused("The store account could not be asked for.", "not_requested")
    return request


def latest_request(family: Family) -> StoreAccountRequest | None:
    return StoreAccountRequest.objects.filter(family=family).order_by("-created_at").first()


def _audit(request: StoreAccountRequest, kind: str, **detail) -> None:
    from apps.receivables import audit

    audit.record(request.school, kind, actor=None, obj=request, family=str(request.family_id), **detail)
