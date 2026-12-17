"""Sending a real push notification to a real device - the push counterpart to
apps/administration/communication_delivery.py's own SMS/email seam.

SkulGen runs entirely on its own server and uses no third-party push service
(no Firebase, by decision). No provider is built in: `get_push_provider()`
hands back the honest `UnconfiguredPushProvider`, so every send refuses rather
than pretending to have reached a device, and people read their notifications
in the app's own inbox, filled whenever the app syncs. A self-hosted provider
can be added behind `PushProvider` later without touching any caller.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass


class DeliveryError(Exception):
    """Something the provider itself refused or could not do. `code` is a stable string."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class DeliveryUnavailable(DeliveryError):
    """No real push provider is configured on this server."""

    def __init__(self, message: str = "No real push provider is configured on this server yet."):
        super().__init__("delivery_unavailable", message)


@dataclass(frozen=True)
class PushReceipt:
    """What a real provider hands back for one token - never a claim this server invents itself."""

    token: str
    sent: bool
    detail: str = ""


class PushProvider(ABC):
    @abstractmethod
    def send(self, *, tokens: Iterable[str], title: str, body: str, data: dict) -> list[PushReceipt]:
        """Hands a real notification to a real push provider for each token. Raises
        DeliveryUnavailable when no real provider is configured on this server; raises
        DeliveryError for a genuine provider-side failure."""


class UnconfiguredPushProvider(PushProvider):
    """The honest default: this server has no push provider."""

    def send(self, *, tokens: Iterable[str], title: str, body: str, data: dict) -> list[PushReceipt]:
        raise DeliveryUnavailable()


_override: PushProvider | None = None


@contextmanager
def use_push_provider(provider: PushProvider):
    """Swaps in a fake push provider for the duration of a `with` block, the same shape
    communication_delivery.py's own use_sms_provider/use_email_provider already use."""
    global _override
    previous, _override = _override, provider
    try:
        yield provider
    finally:
        _override = previous


def get_push_provider() -> PushProvider:
    if _override is not None:
        return _override
    return UnconfiguredPushProvider()
