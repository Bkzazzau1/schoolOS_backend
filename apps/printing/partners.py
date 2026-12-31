"""Partner printers and who signs in for them (print.md 8; step 8). SkulGen staff do all of this, in the console.

A printer's login must never be SkulGen staff (`is_staff` opens the whole console) and never a school's login (a
printer is not a school member). A new login gets a temporary password, shown once, that must be changed at the first
sign-in, as for a proprietors' union administrator (apps/transferverify/associations.py).
"""

import secrets

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from apps.core.errors import Rejected
from apps.schools.models import Membership

from . import access
from .models import PrintPartner, PrintPartnerUser

_FIELDS = ("name", "phone", "email", "area", "address", "note")


def _clean(values: dict) -> dict:
    found = {key: " ".join(str(values.get(key) or "").split()) if key != "address" and key != "note"
             else str(values.get(key) or "").strip() for key in _FIELDS}
    if not found["name"]:
        raise Rejected("Give the printer's name.")
    if len(found["name"]) > 120 or len(found["phone"]) > 40 or len(found["area"]) > 120:
        raise Rejected("That is too long.")
    if found["email"]:
        try:
            validate_email(found["email"])
        except ValidationError:
            raise Rejected("Enter a valid email address, or leave it empty.")
    try:
        capacity = int(str(values.get("daily_capacity") or "0").strip() or "0")
    except ValueError:
        raise Rejected("The daily capacity is a whole number of cards.")
    if capacity < 0 or capacity > 1_000_000:
        raise Rejected("The daily capacity is a whole number of cards.")
    found["daily_capacity"] = capacity
    return found


def create_partner(staff_user, values: dict) -> PrintPartner:
    access.require_staff(staff_user)
    found = _clean(values)
    if PrintPartner.objects.filter(name__iexact=found["name"]).exists():
        raise Rejected("There is already a printer with that name.")
    return PrintPartner.objects.create(**found)


def update_partner(staff_user, partner_id, values: dict) -> PrintPartner:
    access.require_staff(staff_user)
    partner = _partner(partner_id)
    found = _clean(values)
    if PrintPartner.objects.filter(name__iexact=found["name"]).exclude(id=partner.id).exists():
        raise Rejected("There is already a printer with that name.")
    for key, value in found.items():
        setattr(partner, key, value)
    partner.is_active = bool(values.get("is_active"))
    partner.save()
    return partner


def _partner(partner_id) -> PrintPartner:
    try:
        return PrintPartner.objects.get(id=partner_id)
    except (PrintPartner.DoesNotExist, ValueError, ValidationError):
        raise Rejected("There is no such printer.")


@transaction.atomic
def add_user(staff_user, partner_id, *, email: str, full_name: str = "") -> tuple[PrintPartnerUser, str | None]:
    """Let someone sign in to the printer portal for this printer. Returns the link and, only when a new login was
    made, its temporary password (shown once, never stored readable)."""
    access.require_staff(staff_user)
    partner = _partner(partner_id)
    email = (email or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise Rejected("Enter a valid email address.")
    User = get_user_model()
    user = User.objects.filter(email__iexact=email).first()
    temporary_password = None
    if user is None:
        first, _, last = " ".join((full_name or "").split()).partition(" ")
        temporary_password = secrets.token_urlsafe(9)
        user = User.objects.create_user(email, temporary_password, first_name=first, last_name=last)
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
    else:
        if user.is_staff or user.is_superuser:
            raise Rejected("That is a SkulGen staff login. A printer never signs in with one: it would open the "
                           "console to them. Use the printer's own email.")
        if Membership.objects.filter(user=user, is_active=True).exists():
            raise Rejected("That email already signs in to a school on SkulGen. Use the printer's own email.")
        if not user.is_active:
            raise Rejected("That login is switched off.")
    link, created = PrintPartnerUser.objects.get_or_create(partner=partner, user=user)
    if not created and link.is_active:
        raise Rejected("This person already signs in for this printer.")
    if not link.is_active:
        link.is_active = True
        link.save(update_fields=["is_active"])
    return link, temporary_password


def remove_user(staff_user, partner_id, link_id) -> PrintPartnerUser:
    access.require_staff(staff_user)
    try:
        link = PrintPartnerUser.objects.select_related("user", "partner").get(id=link_id, partner_id=partner_id)
    except (PrintPartnerUser.DoesNotExist, ValueError, ValidationError):
        raise Rejected("That login does not belong to this printer.")
    link.is_active = False
    link.save(update_fields=["is_active"])
    return link


def partners_for(user) -> list[PrintPartner]:
    """The printers this login signs in for. None for SkulGen staff (they use the console, never the portal), and
    none for a login that has since come to sign in to a school: a printer's login is only ever a printer's."""
    if user is None or not user.is_authenticated or not user.is_active or user.is_staff or user.is_superuser:
        return []
    if Membership.objects.filter(user=user, is_active=True).exists():
        return []
    return list(
        PrintPartner.objects.filter(users__user=user, users__is_active=True, is_active=True).distinct().order_by("name")
    )
