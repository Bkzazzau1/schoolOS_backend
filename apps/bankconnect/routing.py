"""Passing a payment to the right school when several schools share ONE provider account.

An organisation may run several schools on one Paystack business or one Monnify merchant. Each school connects it, and each connection
gets its own webhook address, but the provider sends every payment to the ONE address set in its dashboard. So a payment can arrive at
school A's address although it was made into a family account of school B. The account a family pays into identifies the family for
certain, so it also identifies the school: the payment is recorded at the school whose family account it was paid into.

Only between SIBLING connections: the same provider, the same environment, the same credential (compared by a keyed fingerprint, never
the credential itself) and schools of the same organisation. Whoever holds a provider key can sign any message with it, so a payment is
never passed to a school that does not share that exact key: one school can never put a payment into another school's books.

When nothing matches, or the account number belongs to more than one sibling school, the payment stays with the school it arrived at,
exactly as before.
"""

import hashlib
import hmac

from django.conf import settings
from django.db.models import Q

from .constants import ConnectionStatus

#: Connections a payment may be passed to: in use. (A disabled one has no live family accounts; a revoked one has no credential.)
_IN_USE = (ConnectionStatus.CONNECTED, ConnectionStatus.NEEDS_REAUTH, ConnectionStatus.ERROR)


def fingerprint(info, secret: dict) -> str:
    """The same for two connections made with the same provider credential, and useless for recovering it: an HMAC keyed with the
    server's own secret over the fields that identify the provider account (`ProviderInfo.identity_fields`). Empty for a provider that
    names none, which is then never shared."""
    values = [str(secret.get(name) or "").strip() for name in info.identity_fields]
    if not info.identity_fields or not all(values):
        return ""
    message = "\x1f".join([info.code, *values]).encode()
    return hmac.new(f"bankconnect-routing:{settings.SECRET_KEY}".encode(), message, hashlib.sha256).hexdigest()


def siblings(connection) -> list:
    """The other schools' connections to the same provider account, in the same organisation."""
    from .models import CollectionProviderConnection

    organization_id = connection.school.organization_id
    if not connection.credential_fingerprint or organization_id is None:
        return []
    return list(
        CollectionProviderConnection.objects.select_related("school")
        .filter(
            provider=connection.provider, environment=connection.environment, credential_fingerprint=connection.credential_fingerprint,
            school__organization_id=organization_id, status__in=_IN_USE,
        )
        .exclude(pk=connection.pk)
        .exclude(school_id=connection.school_id)
        .order_by("created_at")
    )


def target_for(connection, receiving_reference: str, *, external_id: str = "", among=None):
    """The connection a payment into `receiving_reference` belongs to: a sibling's, when exactly one sibling school has a family account
    with that number or reference; otherwise the connection it arrived at. A payment already recorded at one of them stays there, so the
    same payment is never recorded at two schools."""
    from apps.receivables.models import FamilyCollectionAccount

    from .models import BankTransaction

    reference = str(receiving_reference or "").strip()
    family = among if among is not None else siblings(connection)
    if not family:
        return connection
    by_id = {c.id: c for c in (connection, *family)}
    external_id = " ".join(str(external_id or "").split())[:160]  # exactly as ingestion stores it
    if external_id:
        already = (
            BankTransaction.objects.filter(connection_id__in=by_id, external_transaction_id=external_id)
            .values_list("connection_id", flat=True).first()
        )
        if already is not None:
            return by_id[already]
    if not reference:
        return connection
    owners = set(
        FamilyCollectionAccount.objects.filter(provider=connection.provider, connection_id__in=by_id)
        .filter(Q(account_number=reference) | Q(external_account_ref=reference))
        .values_list("connection_id", flat=True)
    )
    if len(owners) != 1:
        return connection  # nobody's, or more than one school's: left where it arrived, for a person
    return by_id[owners.pop()]


def shared_note(connection) -> str:
    """What a school is told when its provider account is also connected at other schools of its organisation."""
    family = siblings(connection)
    if not family:
        return ""
    names = ", ".join(sorted({c.school.name for c in family}))
    return (
        f"This provider account is also connected at {names}. The provider sends payment messages to one address only, so one of these "
        "schools' addresses is enough: SkulGen passes each payment to the school whose family account it was paid into."
    )
