"""The welcome email for a staff member whose login was made the moment they were
approved (apps.invitations.accept.provision_staff_login).

Their first password is their own phone number, so nobody ever has to send them
one. This email tells them the login exists and how to use it: where to sign in,
with which email address, and that the first password is their phone number - by
its last three digits only, so someone with two numbers knows which one. It never
contains the password, a salary, a NIN or a link that signs them in.

It goes in the school's name from SkulGen's sending address, with replies going to
the school, the same as the invitation email. The outcome is kept on the login
(when it was sent, or the kind of error), so the school can see it and send it again
for as long as the person has not signed in.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from apps.core.identity import normalize_phone
from apps.staff.constants import DIRECTORY, INVITE_PENDING, PROFILE, SYSTEM_ROLES
from apps.sync import records

from .mail import reply_to_for, sender_for
from .models import StaffLink
from .service import InvitationError

logger = logging.getLogger(__name__)

#: How soon the school may send it again.
RESEND_AFTER = timedelta(seconds=60)


def on_first_password(link: StaffLink) -> bool:
    """True while the login was made at approval and the person has never signed in
    to choose their own password - the only time this email is true or useful."""
    membership = link.membership
    user = membership.user
    return link.linked_via_id is None and membership.is_active and user.is_active and user.must_change_password


def _phone_ending(link: StaffLink) -> str:
    """The last three digits of the phone number that is still their password, or ""
    when the number on the staff record is no longer the password (it was edited)."""
    profile = records.read(link.school, PROFILE, link.staff_id) or {}
    directory = records.read(link.school, DIRECTORY, link.staff_id) or {}
    phone = normalize_phone((profile.get("personal") or {}).get("phone") or directory.get("phone") or "")
    if phone and link.membership.user.check_password(phone):
        return phone[-3:]
    return ""


def _compose(link: StaffLink) -> tuple[str, str]:
    school, user = link.school, link.membership.user
    directory = records.read(school, DIRECTORY, link.staff_id) or {}
    profile = records.read(school, PROFILE, link.staff_id) or {}
    name = directory.get("name") or user.get_full_name() or "there"
    role = SYSTEM_ROLES.get(link.membership.role, "Staff member")
    ending = _phone_ending(link)
    password = "your phone number, written as 11 digits starting with 0 and no spaces"
    if ending:
        password += f" (the number ending in {ending})"

    subject = f"Your SkulGen login for {school.name}"
    lines = [
        f"Hello {name},",
        "",
        f"{school.name} has added you to SkulGen. Your login is ready.",
        "",
        f"Role: {role}",
        f"Sign in with: {user.email}",
        f"First password: {password}",
        "",
        f"Sign in at {settings.SIGN_IN_WEB_URL} in any browser, or in the SkulGen app for Android "
        f"from {settings.APP_DOWNLOAD_URL}",
        "",
        "As soon as you sign in, you will be asked to choose your own password.",
    ]
    if profile.get("onboardingStatus") == INVITE_PENDING:
        lines.append(
            "Then complete your registration: your details, your bank account for salary, "
            "and the documents the school needs."
        )
    lines += [
        "",
        "If you cannot sign in, tap \"Forgot password?\" on the sign-in screen, or ask the school office.",
        "",
        "If you were not expecting this, you can ignore this email"
        + (" or reply to let the school know." if reply_to_for(school) else "."),
    ]
    return subject, "\n".join(lines) + "\n"


def send_welcome(link_id) -> bool:
    """Email the person how to sign in. Records when it was sent, or the kind of
    error. Never raises; False when nothing was sent."""
    link = StaffLink.objects.select_related("school", "membership__user").filter(id=link_id).first()
    if link is None or not on_first_password(link):
        return False
    try:
        subject, body = _compose(link)
        EmailMultiAlternatives(
            subject, body, sender_for(link.school), [link.membership.user.email], reply_to=reply_to_for(link.school)
        ).send()
    except Exception as error:  # noqa: BLE001 - recorded, and the school can send it again
        logger.warning("Welcome email for %s could not be sent: %s", link.staff_id, type(error).__name__)
        link.welcome_error = type(error).__name__[:100]
        link.save(update_fields=["welcome_error"])
        return False
    link.welcome_sent_at = timezone.now()
    link.welcome_error = ""
    link.save(update_fields=["welcome_sent_at", "welcome_error"])
    return True


def send_again(school, staff_id: str) -> None:
    """The school asks for it to be sent again. Raises InvitationError if it cannot be."""
    link = StaffLink.objects.select_related("school", "membership__user").filter(school=school, staff_id=staff_id).first()
    if link is None:
        raise InvitationError("not_linked", "This staff member has no login yet. Send them an invitation instead.", 404)
    if not on_first_password(link):
        raise InvitationError(
            "already_signed_in",
            "They have already signed in and chose their own password. If they forgot it, "
            "they can tap \"Forgot password?\" on the sign-in screen.",
            409,
        )
    if link.welcome_sent_at and timezone.now() - link.welcome_sent_at < RESEND_AFTER:
        raise InvitationError("too_soon", "It was sent a moment ago. Wait a minute before sending it again.", 429)
    if not send_welcome(link.id):
        raise InvitationError("email_failed", "The email could not be sent just now. Try again later.", 422)
