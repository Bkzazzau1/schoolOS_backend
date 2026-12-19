"""Sending email through Brevo's web API, for a server given a Brevo API key.

Brevo accepts mail two ways: its SMTP relay (set EMAIL_URL, with an SMTP key)
or this API (set BREVO_API_KEY). Both send from addresses on a domain verified
in Brevo. Everything else in SkulGen just sends email as usual; this only
decides how it leaves the server.

The key is read from the server's settings and never logged.
"""

import base64
import json
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

ENDPOINT = "https://api.brevo.com/v3/smtp/email"
TIMEOUT_SECONDS = 20


class BrevoError(Exception):
    """Brevo refused a message, or could not be reached."""


def _address(raw: str) -> dict:
    name, email = parseaddr(raw)
    return {"email": email, **({"name": name} if name else {})}


def payload_for(message) -> dict:
    """One Django email as the JSON Brevo's API takes."""
    body = {
        "sender": _address(message.from_email or settings.DEFAULT_FROM_EMAIL),
        "to": [_address(a) for a in message.to],
        "subject": message.subject,
    }
    if message.cc:
        body["cc"] = [_address(a) for a in message.cc]
    if message.bcc:
        body["bcc"] = [_address(a) for a in message.bcc]
    if message.reply_to:
        body["replyTo"] = _address(message.reply_to[0])
    if message.extra_headers:
        body["headers"] = {str(k): str(v) for k, v in message.extra_headers.items()}
    html = next((content for content, kind in getattr(message, "alternatives", []) if kind == "text/html"), None)
    if message.content_subtype == "html":
        html = message.body
    else:
        body["textContent"] = message.body
    if html:
        body["htmlContent"] = html
    attachments = []
    for item in message.attachments:
        if isinstance(item, tuple):
            filename, content, _ = item
            data = content.encode() if isinstance(content, str) else content
            attachments.append({"name": filename, "content": base64.b64encode(data).decode()})
    if attachments:
        body["attachment"] = attachments
    return body


class BrevoAPIBackend(BaseEmailBackend):
    def __init__(self, api_key=None, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = api_key or settings.BREVO_API_KEY

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            if not message.recipients():
                continue
            try:
                self._send(payload_for(message))
                sent += 1
            except BrevoError:
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, payload: dict) -> None:
        request = urllib.request.Request(
            ENDPOINT,
            data=json.dumps(payload).encode(),
            headers={"api-key": self.api_key, "content-type": "application/json", "accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
                if answer.status >= 300:
                    raise BrevoError(f"Brevo answered {answer.status}.")
        except urllib.error.HTTPError as refused:
            reason = refused.read(500).decode("utf-8", "replace")
            raise BrevoError(f"Brevo refused the email ({refused.code}): {reason}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as problem:
            raise BrevoError(f"Could not reach Brevo: {problem}") from None
