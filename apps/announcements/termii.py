"""Sending a text message through Termii, for a server given a Termii API key.

Built against Termii's own documentation (developers.termii.com, "Messaging
API", read December 2026):

    POST {TERMII_BASE_URL}/api/sms/send
    {"api_key": ..., "to": "2348031234567", "from": "<sender ID>",
     "sms": "...", "type": "plain", "channel": "generic"}
    -> 200 {"code": "ok", "message_id": "...", "message": "Successfully Sent", ...}

Each Termii account has its own base URL, shown on its dashboard, so it is a
setting, not written here. The sender ID (3 to 11 letters, such as "SkulGen")
must first be approved by Termii. The "generic" route is for promotional
messages: it does not reach numbers on Do-Not-Disturb, and MTN does not deliver
it between 8 PM and 8 AM, so campaign texts wait for the morning
(sending.sms_quiet_hours). The "dnd" route reaches everyone but must be switched
on for the account by Termii and is meant for transactional messages.

The key is read from the server's settings and never logged.
"""

import json
import urllib.error
import urllib.request

from django.conf import settings

from apps.core.outbound import USER_AGENT

TIMEOUT_SECONDS = 20


class SmsError(Exception):
    """Termii refused a message, or could not be reached. ``permanent`` means
    trying again will not help (a bad number, an unapproved sender ID)."""

    def __init__(self, message: str, *, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


def is_configured() -> bool:
    return bool(settings.TERMII_API_KEY and settings.TERMII_BASE_URL and settings.TERMII_SENDER_ID)


def send(to: str, text: str) -> str:
    """Hands one text to Termii. Returns Termii's message id; raises SmsError."""
    if not is_configured():
        raise SmsError("SMS is not set up on this server (TERMII_API_KEY, TERMII_BASE_URL, TERMII_SENDER_ID).")
    body = {
        "api_key": settings.TERMII_API_KEY,
        "to": to,
        "from": settings.TERMII_SENDER_ID,
        "sms": text,
        "type": "plain",
        "channel": settings.TERMII_CHANNEL,
    }
    request = urllib.request.Request(
        settings.TERMII_BASE_URL.rstrip("/") + "/api/sms/send",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answer = _json(response.read())
    except urllib.error.HTTPError as error:
        answer = _json(error.read())
        reason = str(answer.get("message") or answer.get("error") or f"HTTP {error.code}")[:180]
        # 429 and 5xx are worth another try; any other refusal is about the message itself.
        raise SmsError(f"Termii: {reason}", permanent=error.code < 500 and error.code != 429) from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SmsError(f"Termii could not be reached: {error}") from None
    reference = answer.get("message_id_str") or answer.get("message_id")
    if not reference:
        raise SmsError(f"Termii: {str(answer.get('message') or 'no message id in the answer')[:180]}")
    return str(reference)


def _json(raw: bytes) -> dict:
    try:
        answer = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}
