"""The emails of staff self-registration (apps/invitations/join.py): the invitation link, the code that proves an
email address, and the owner's decision.

Each goes in the school's name from SkulGen's sending address, with replies going to the school, like the other
invitation emails. None contains a password, a NIN, bank details or a salary. Sending never raises: a failed
invitation is recorded on its link so the school can see it and send it again; a failed code can be asked for again.
"""

import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from apps.staff.constants import SYSTEM_ROLES

from .mail import reply_to_for, sender_for
from .models import StaffJoinLink, StaffRegistration

logger = logging.getLogger(__name__)


def _send(school, to: str, subject: str, lines: list[str]) -> None:
    EmailMultiAlternatives(subject, "\n".join(lines) + "\n", sender_for(school), [to],
                           reply_to=reply_to_for(school)).send()


def send_invitation(link_id) -> None:
    from .join import url_for

    link = StaffJoinLink.objects.select_related("school").filter(id=link_id).first()
    if link is None or not link.is_usable or not link.email:
        return
    school = link.school
    expires = timezone.localtime(link.expires_at).strftime("%d %B %Y")
    try:
        _send(school, link.email, f"{school.name} invites you to join its staff", [
            "Hello,",
            "",
            f"{school.name} would like you to register as a member of its staff on SkulGen.",
            "",
            "Open this link, fill in your details and choose the password you will sign in with:",
            url_for(link),
            "",
            f"It works until {expires} and opens in any browser. Once the school approves you, you can sign in.",
            "",
            "If you were not expecting this, you can ignore this email.",
        ])
    except Exception as error:  # noqa: BLE001 - recorded, and the school can send it again
        link.send_error = type(error).__name__[:100]
        link.save(update_fields=["send_error"])
        logger.warning("staff join invitation %s not sent: %s", link.id, type(error).__name__)
        return
    link.sent_at, link.send_error = timezone.now(), ""
    link.save(update_fields=["sent_at", "send_error"])


def send_code(reg_id, code: str) -> None:
    reg = StaffRegistration.objects.select_related("school").filter(id=reg_id).first()
    if reg is None:
        return
    try:
        _send(reg.school, reg.email, f"Your code to join {reg.school.name}", [
            f"Hello {reg.name},",
            "",
            f"To send your registration to {reg.school.name}, enter this code on the registration page:",
            "",
            f"    {code}",
            "",
            "It works for 30 minutes. If you did not register, you can ignore this email.",
        ])
    except Exception as error:  # noqa: BLE001 - they can ask for another code
        logger.warning("staff join code for %s not sent: %s", reg.id, type(error).__name__)


def send_decision(reg_id, *, approved: bool, role: str = "", existing_account: bool = False) -> None:
    reg = StaffRegistration.objects.select_related("school").filter(id=reg_id).first()
    if reg is None:
        return
    school = reg.school
    if approved:
        password = "your existing SkulGen password" if existing_account else "the password you chose when you registered"
        subject = f"You are now on the staff of {school.name}"
        lines = [
            f"Hello {reg.name},",
            "",
            f"{school.name} has approved your registration. Your role: {SYSTEM_ROLES.get(role, 'Staff member')}.",
            "",
            f"Sign in with: {reg.email}",
            f"Password: {password}",
            "",
            f"Sign in at {settings.SIGN_IN_WEB_URL} in any browser, or in the SkulGen app for Android "
            f"from {settings.APP_DOWNLOAD_URL}",
        ]
    else:
        subject = f"Your registration with {school.name}"
        lines = [
            f"Hello {reg.name},",
            "",
            f"{school.name} did not approve your registration. If you think this is a mistake, contact the school.",
        ]
    try:
        _send(school, reg.email, subject, lines)
    except Exception as error:  # noqa: BLE001 - the decision stands; the school can tell them
        logger.warning("staff join decision for %s not sent: %s", reg.id, type(error).__name__)
