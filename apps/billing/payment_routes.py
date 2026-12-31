"""Other SkulGen payments that arrive on the same Paystack webhook as subscription bills.

SkulGen has one Paystack account, so one webhook (payments.process_paystack_webhook) hears about every payment made
to SkulGen. A subscription bill's reference starts "sos-"; anything else SkulGen sells (SkulGen Print orders,
apps/printing) uses its own prefix and registers it here, in its own AppConfig.ready(). The webhook sends a reference
with a registered prefix to that feature only, and never to settle_payment_attempt; a subscription reference never
reaches a feature. So a print payment can never mark a subscription bill paid, or the other way round.

Billing imports no feature for this: features register themselves.
"""

from typing import Callable

#: (reference, the provider's transaction data, where it came from) -> whether that reference was ours.
#: It must check the amount, the currency and the status itself, and count a payment once however often it is told.
Settle = Callable[[str, dict, str], bool]

#: Subscription bills (payments._create_payment_attempt). No feature may take it.
SUBSCRIPTION_PREFIX = "sos-"

_routes: dict[str, Settle] = {}


def register(prefix: str, settle: Settle) -> None:
    if not prefix or not prefix.endswith("-"):
        raise ValueError("A payment reference prefix ends with '-', like 'skp-'.")
    clashes = [taken for taken in (*_routes, SUBSCRIPTION_PREFIX) if taken.startswith(prefix) or prefix.startswith(taken)]
    if clashes:
        raise ValueError(f"The payment reference prefix {prefix!r} clashes with {clashes[0]!r}.")
    _routes[prefix] = settle


def route_for(reference: str) -> Settle | None:
    for prefix, settle in _routes.items():
        if reference.startswith(prefix):
            return settle
    return None
