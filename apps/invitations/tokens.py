import base64
import hashlib
import hmac
import secrets

from django.conf import settings


def new_token() -> str:
    """The secret in the link: 256 bits, safe to put in a URL."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """What is stored. The link itself never is."""
    return hashlib.sha256(token.encode()).hexdigest()


def mask_email(email: str) -> str:
    """m***@school.ng: enough to recognise, not enough to learn the address."""
    name, _, domain = email.partition("@")
    return f"{name[:1]}***@{domain}"


def join_token(link_id) -> str:
    """A staff join link's secret, worked out from its id and the server's secret key, so it never has to be
    stored (apps.invitations.models.StaffJoinLink)."""
    digest = hmac.new(settings.SECRET_KEY.encode(), f"staff-join:{link_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")
