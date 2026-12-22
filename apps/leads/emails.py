"""The emails leads send. Each one is sent after the change is saved, and none of them ever raises: an email that could not go is
logged, and the lead is still there in the console.

  tell_team          a school asked for a demo (or asked again): to SkulGen's staff, with every detail and a console link
  thank_requester    to the person who asked, if they gave an email address: plain words only, nothing they typed is repeated
                     back (so the form cannot be used to send someone else a message from SkulGen)
  tell_owner_signed_up   to the staff member looking after a lead, when that school starts on SkulGen
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.urls import reverse

from apps.schools.models import SchoolType
from apps.schools.places import STATE_LABELS

from .models import Lead

logger = logging.getLogger(__name__)


def console_link(lead: Lead) -> str:
    return settings.CONSOLE_PUBLIC_URL + reverse("console:lead_detail", args=[lead.id])


def team_addresses() -> list[str]:
    """SkulGen's own active staff; the operations address when there are none."""
    found = list(get_user_model().objects.filter(is_staff=True, is_active=True).exclude(email="").values_list("email", flat=True))
    return sorted(set(found)) or [settings.OPS_ALERT_EMAIL]


def _send(subject: str, body: str, to: list[str], *, reply_to: list[str] | None = None) -> bool:
    try:
        EmailMultiAlternatives(subject, body, settings.DEFAULT_FROM_EMAIL, to, reply_to=reply_to).send()
    except Exception as error:  # noqa: BLE001 - the lead is saved; the email is a courtesy
        logger.warning("Lead email %r could not be sent: %s", subject, type(error).__name__)
        return False
    return True


def _details(lead: Lead) -> list[str]:
    rows = [
        ("School", lead.school_name),
        ("Contact", lead.contact_name + (f" ({lead.get_contact_role_display()})" if lead.contact_role else "")),
        ("Phone", lead.phone),
        ("Email", lead.email),
        ("Where", ", ".join(p for p in (lead.lga, STATE_LABELS.get(lead.state, "")) if p)),
        ("Type", SchoolType(lead.school_type).label if lead.school_type in SchoolType.values else ""),
        ("Size", lead.get_size_display() if lead.size else ""),
    ]
    return [f"{label}: {value}" for label, value in rows if value.strip()]


def tell_team(lead_id, *, again: bool) -> bool:
    lead = Lead.objects.filter(id=lead_id).first()
    if lead is None:
        return False
    if again:
        subject = f"Asked again for a demo: {lead.school_name}"
        intro = "A school that is already a lead asked for a demo again on skulgen.com. The request is on its timeline."
    else:
        subject = f"New demo request: {lead.school_name}"
        intro = "A school asked for a demo on skulgen.com."
    lines = [intro, "", *_details(lead)]
    latest = lead.activities.first()
    message = lead.message if not again else (latest.text if latest else "")
    if message:
        lines += ["", "What they wrote:", message]
    if lead.owner_id:
        lines += ["", f"Looked after by: {lead.owner.get_full_name() or lead.owner.email}"]
    lines += ["", f"Open it in the console: {console_link(lead)}"]
    return _send(subject, "\n".join(lines) + "\n", team_addresses(), reply_to=[lead.email] if lead.email else None)


def thank_requester(lead_id) -> bool:
    lead = Lead.objects.filter(id=lead_id).first()
    if lead is None or not lead.email:
        return False
    body = "\n".join(
        [
            "Hello,",
            "",
            "Thank you for asking for a SkulGen demo. Someone from our team will call or message you within one working day to find "
            "a time that suits you.",
            "",
            "SkulGen runs a school's fees, results, attendance and parents' app in one place, on phones and on the web.",
            "",
            "If you did not ask for this, you can ignore this email: we will not add you to any list.",
            "",
            "The SkulGen team",
            "https://skulgen.com",
        ]
    )
    return _send("Your SkulGen demo request", body + "\n", [lead.email])


def tell_owner_signed_up(lead: Lead) -> bool:
    if not lead.owner_id or not lead.owner.email:
        return False
    school = lead.school.name if lead.school_id else lead.school_name
    body = "\n".join(
        [
            f"{lead.contact_name or lead.school_name} has signed up for SkulGen and started {school}.",
            "",
            "The lead is marked Signed up. When they pay, mark it Won.",
            "",
            f"Open it in the console: {console_link(lead)}",
        ]
    )
    return _send(f"Signed up: {lead.school_name}", body + "\n", [lead.owner.email])
