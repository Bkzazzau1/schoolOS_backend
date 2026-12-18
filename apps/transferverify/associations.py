"""The association layer: a school's Proprietor requesting to join a
SchoolProprietorAssociation, and an association administrator approving or
suspending member schools. Platform-level (not tenant-scoped) - see the
models' own docstrings for why this is a real Django app surface with a live
REST API rather than a sync entity.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.errors import Rejected
from apps.schools.models import Membership, Role

from .models import (
    AssociationAdministrator,
    AssociationMembershipStatus,
    AssociationStatus,
    SchoolAssociationMembership,
    SchoolProprietorAssociation,
)


def _assert_proprietor(membership: Membership) -> None:
    if not membership.is_active or membership.role != Role.PROPRIETOR:
        raise Rejected("Only the owner can manage this school's association memberships.")


def _assert_association_admin(user, association: SchoolProprietorAssociation) -> AssociationAdministrator:
    """An administrator of this chapter, or of any chapter above it: a state
    chapter's administrator runs its local government chapters too."""
    line = [association.id, *[a.id for a in association.ancestors()]]
    links = {
        link.association_id: link
        for link in AssociationAdministrator.objects.filter(association_id__in=line, user=user, is_active=True)
    }
    for association_id in line:  # nearest first
        if association_id in links:
            return links[association_id]
    raise Rejected("You are not an administrator of this association.")


def _association(association_id) -> SchoolProprietorAssociation:
    try:
        return SchoolProprietorAssociation.objects.get(id=association_id)
    except (SchoolProprietorAssociation.DoesNotExist, ValueError, TypeError):
        raise Rejected("That association does not exist.")


def _membership_row(membership_id) -> SchoolAssociationMembership:
    try:
        return (
            SchoolAssociationMembership.objects.select_related("association", "school")
            .select_for_update()
            .get(id=membership_id)
        )
    except (SchoolAssociationMembership.DoesNotExist, ValueError, TypeError):
        raise Rejected("That membership request does not exist.")


def serialize_association(association: SchoolProprietorAssociation) -> dict:
    return {
        "id": str(association.id),
        "name": association.name,
        "registrationReference": association.registration_reference,
        "geographicScope": association.geographic_scope,
        "description": association.description,
        "status": association.status,
        "isOpenForMembership": association.is_open_for_membership,
    }


def serialize_school_membership(item: SchoolAssociationMembership) -> dict:
    return {
        "id": str(item.id),
        "associationId": str(item.association_id),
        "associationName": item.association.name,
        "schoolId": str(item.school_id),
        "schoolName": item.school.name,
        "status": item.status,
        "requestedByMembershipId": str(item.requested_by_id),
        "requestedAt": item.requested_at.isoformat(),
        "decidedAt": item.decided_at.isoformat() if item.decided_at else None,
        "decisionNote": item.decision_note,
        "suspendedAt": item.suspended_at.isoformat() if item.suspended_at else None,
        "exitedAt": item.exited_at.isoformat() if item.exited_at else None,
    }


def open_associations() -> list[SchoolProprietorAssociation]:
    """The catalog a Proprietor browses to decide where to request joining."""
    return list(SchoolProprietorAssociation.objects.filter(status=AssociationStatus.ACTIVE).order_by("name"))


def _school_memberships_qs(school):
    return SchoolAssociationMembership.objects.select_related("association", "school").filter(school=school)


def school_memberships(school) -> list[SchoolAssociationMembership]:
    return list(_school_memberships_qs(school).order_by("-requested_at"))


def active_association_ids(school) -> set[str]:
    """Every association id this school currently has an ACTIVE membership
    in - the only ids a publish action may put in association_scope."""
    joined = [
        item.association
        for item in _school_memberships_qs(school).filter(status=AssociationMembershipStatus.ACTIVE)
    ]
    # A member of a local chapter is a member of the chapters above it too, so
    # a case published to the state chapter reaches every school in the state.
    # A suspended chapter in that line carries nobody.
    ids = set()
    for association in joined:
        for chapter in [association, *association.ancestors()]:
            if chapter.status == AssociationStatus.ACTIVE:
                ids.add(str(chapter.id))
    return ids


@transaction.atomic
def request_to_join(*, membership: Membership, association_id: str) -> SchoolAssociationMembership:
    _assert_proprietor(membership)
    association = _association(association_id)
    if not association.is_open_for_membership:
        raise Rejected("This association is not currently accepting members.")

    existing = SchoolAssociationMembership.objects.select_for_update().filter(
        association=association, school=membership.school
    ).first()
    if existing is not None:
        if existing.status in {AssociationMembershipStatus.PENDING, AssociationMembershipStatus.ACTIVE}:
            raise Rejected("This school already has a request or an active membership with this association.")
        # A previously exited/rejected/suspended school may ask again - reopen the same row
        # rather than fight the one-row-per-(association, school) constraint with a new one.
        existing.status = AssociationMembershipStatus.PENDING
        existing.requested_by = membership
        existing.requested_at = timezone.now()
        existing.decided_at = None
        existing.decided_by = None
        existing.decision_note = ""
        existing.suspended_at = None
        existing.exited_at = None
        existing.save()
        return existing

    return SchoolAssociationMembership.objects.create(
        association=association, school=membership.school, requested_by=membership
    )


@transaction.atomic
def exit_membership(*, membership: Membership, membership_id: str) -> SchoolAssociationMembership:
    """The Proprietor voluntarily leaves an association their school belongs
    to - distinct from an association administrator suspending them."""
    _assert_proprietor(membership)
    item = _membership_row(membership_id)
    if item.school_id != membership.school_id:
        raise Rejected("That association membership does not exist for this school.")
    if item.status not in {AssociationMembershipStatus.PENDING, AssociationMembershipStatus.ACTIVE}:
        raise Rejected("This membership has already ended.")
    item.status = AssociationMembershipStatus.EXITED
    item.exited_at = timezone.now()
    item.save(update_fields=["status", "exited_at", "updated_at"])
    return item


def association_members(*, user, association_id: str, status: str | None = None) -> list[SchoolAssociationMembership]:
    association = _association(association_id)
    _assert_association_admin(user, association)
    qs = SchoolAssociationMembership.objects.select_related("school", "association").filter(association=association)
    if status:
        qs = qs.filter(status=status)
    return list(qs.order_by("-requested_at"))


def _membership_row_in(association_id, membership_id) -> SchoolAssociationMembership:
    item = _membership_row(membership_id)
    if str(item.association_id) != str(association_id):
        raise Rejected("That membership request does not belong to this association.")
    return item


@transaction.atomic
def approve_membership(*, user, association_id: str, membership_id: str, note: str = "") -> SchoolAssociationMembership:
    item = _membership_row_in(association_id, membership_id)
    admin = _assert_association_admin(user, item.association)
    if item.status != AssociationMembershipStatus.PENDING:
        raise Rejected("Only a pending request can be approved.")
    item.status = AssociationMembershipStatus.ACTIVE
    item.decided_at = timezone.now()
    item.decided_by = admin
    item.decision_note = note
    item.save(update_fields=["status", "decided_at", "decided_by", "decision_note", "updated_at"])
    return item


@transaction.atomic
def reject_membership(*, user, association_id: str, membership_id: str, note: str = "") -> SchoolAssociationMembership:
    item = _membership_row_in(association_id, membership_id)
    admin = _assert_association_admin(user, item.association)
    if item.status != AssociationMembershipStatus.PENDING:
        raise Rejected("Only a pending request can be rejected.")
    item.status = AssociationMembershipStatus.EXITED
    item.decided_at = timezone.now()
    item.decided_by = admin
    item.decision_note = note
    item.exited_at = timezone.now()
    item.save(update_fields=["status", "decided_at", "decided_by", "decision_note", "exited_at", "updated_at"])
    return item


@transaction.atomic
def suspend_membership(*, user, association_id: str, membership_id: str, note: str = "") -> SchoolAssociationMembership:
    item = _membership_row_in(association_id, membership_id)
    admin = _assert_association_admin(user, item.association)
    if item.status != AssociationMembershipStatus.ACTIVE:
        raise Rejected("Only an active membership can be suspended.")
    item.status = AssociationMembershipStatus.SUSPENDED
    item.suspended_at = timezone.now()
    item.decided_by = admin
    item.decision_note = note
    item.save(update_fields=["status", "suspended_at", "decided_by", "decision_note", "updated_at"])
    return item


# --- Setting a union up, and what its own administrator sees ---------------
#
# Creating an association and naming its administrators is SkulGen's own
# decision (apps.console, platform staff only): it is the step that vouches a
# union is real. Everything after that - which schools are members - belongs
# to the union's administrator.


@transaction.atomic
def create_association(
    *, name: str, registration_reference: str = "", geographic_scope: str = "", description: str = "",
    parent: SchoolProprietorAssociation | None = None, level: str = "",
) -> SchoolProprietorAssociation:
    name = " ".join((name or "").split())
    if not name:
        raise Rejected("Give the union a name.")
    if SchoolProprietorAssociation.objects.filter(name__iexact=name).exists():
        raise Rejected("A union with this name already exists.")
    return SchoolProprietorAssociation.objects.create(
        name=name,
        registration_reference=(registration_reference or "").strip(),
        geographic_scope=(geographic_scope or "").strip(),
        description=(description or "").strip(),
        parent=parent,
        level=" ".join((level or "").split())[:80],
        # Open to schools straight away: an operator creating it here is the verification.
        status=AssociationStatus.ACTIVE,
    )


@transaction.atomic
def set_association_status(*, association_id, status: str) -> SchoolProprietorAssociation:
    association = _association(association_id)
    if status not in {AssociationStatus.ACTIVE, AssociationStatus.SUSPENDED}:
        raise Rejected("A union can only be made active or suspended.")
    association.status = status
    association.save(update_fields=["status", "updated_at"])
    return association


@transaction.atomic
def add_association_administrator(*, association_id, email: str, full_name: str = ""):
    """Names someone as a union's administrator. Returns (link, temporary
    password): the password is only set - and only returned, once - when the
    person had no SkulGen login before; someone who already signs in keeps
    their own password and gets None."""
    import secrets

    from django.contrib.auth import get_user_model
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    association = _association(association_id)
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
    elif not user.is_active:
        raise Rejected("That account is switched off and cannot administer a union.")

    link, created = AssociationAdministrator.objects.get_or_create(association=association, user=user)
    if not created and link.is_active:
        raise Rejected("This person already administers this union.")
    if not link.is_active:
        link.is_active = True
        link.save(update_fields=["is_active"])
    return link, temporary_password


@transaction.atomic
def remove_association_administrator(*, association_id, administrator_id) -> AssociationAdministrator:
    try:
        link = AssociationAdministrator.objects.get(id=administrator_id, association_id=association_id)
    except (AssociationAdministrator.DoesNotExist, ValueError, TypeError):
        raise Rejected("That administrator does not belong to this union.")
    link.is_active = False
    link.save(update_fields=["is_active"])
    return link


def directly_administered(user) -> list[SchoolProprietorAssociation]:
    return list(
        SchoolProprietorAssociation.objects.filter(
            administrators__user=user, administrators__is_active=True
        ).order_by("name")
    )


def administered_associations(user) -> list[SchoolProprietorAssociation]:
    """Every chapter this person runs: the ones they are named on, and every
    chapter under those."""
    found: dict = {}
    for association in directly_administered(user):
        found[association.id] = association
        for chapter in association.descendants():
            found[chapter.id] = chapter
    return sorted(found.values(), key=lambda a: a.name.lower())


@transaction.atomic
def update_association(
    *, association_id, name: str, level: str = "", geographic_scope: str = "", registration_reference: str = ""
) -> SchoolProprietorAssociation:
    association = _association(association_id)
    name = " ".join((name or "").split())
    if not name:
        raise Rejected("Give the union a name.")
    if SchoolProprietorAssociation.objects.filter(name__iexact=name).exclude(id=association.id).exists():
        raise Rejected("A union with this name already exists.")
    association.name = name
    association.level = " ".join((level or "").split())[:80]
    association.geographic_scope = (geographic_scope or "").strip()
    association.registration_reference = (registration_reference or "").strip()
    association.save(update_fields=["name", "level", "geographic_scope", "registration_reference", "updated_at"])
    return association


@transaction.atomic
def delete_association(*, association_id) -> str:
    """Removes a chapter that was set up by mistake. Only an empty one: a
    chapter that schools have joined, that has chapters under it, or that has
    a register, meetings or notices is history, and is suspended instead."""
    association = _association(association_id)
    if association.chapters.exists():
        raise Rejected("This has chapters under it. Remove or move those first.")
    if association.school_memberships.exists():
        raise Rejected("Schools have joined or asked to join this one. Suspend it instead of deleting it.")
    if association.members.exists() or association.meetings.exists() or association.notices.exists():
        raise Rejected("This one has members, meetings or notices on record. Suspend it instead of deleting it.")
    name = association.name
    association.administrators.all().delete()
    association.delete()
    return name


@transaction.atomic
def create_chapter(*, user, parent_id, name: str, level: str = "", geographic_scope: str = "") -> SchoolProprietorAssociation:
    """A chapter under one the signed-in administrator already runs - the
    state chapter vouching for its own local government chapters."""
    parent = _association(parent_id)
    _assert_association_admin(user, parent)
    return create_association(name=name, level=level, geographic_scope=geographic_scope, parent=parent)


@transaction.atomic
def add_chapter_administrator(*, user, association_id, email: str, full_name: str = ""):
    association = _association(association_id)
    _assert_association_admin(user, association)
    return add_association_administrator(association_id=association.id, email=email, full_name=full_name)


@transaction.atomic
def remove_chapter_administrator(*, user, association_id, administrator_id) -> AssociationAdministrator:
    association = _association(association_id)
    _assert_association_admin(user, association)
    link = AssociationAdministrator.objects.filter(id=administrator_id, association=association).first()
    if link is None:
        raise Rejected("That administrator does not belong to this chapter.")
    if link.user_id == user.id:
        raise Rejected("You cannot remove yourself. Ask another administrator, or SkulGen, to do it.")
    return remove_association_administrator(association_id=association.id, administrator_id=link.id)


@transaction.atomic
def reinstate_membership(*, user, association_id: str, membership_id: str, note: str = "") -> SchoolAssociationMembership:
    """Lifts a suspension the union's administrator put on a school."""
    item = _membership_row_in(association_id, membership_id)
    admin = _assert_association_admin(user, item.association)
    if item.status != AssociationMembershipStatus.SUSPENDED:
        raise Rejected("Only a suspended membership can be reinstated.")
    item.status = AssociationMembershipStatus.ACTIVE
    item.suspended_at = None
    item.decided_at = timezone.now()
    item.decided_by = admin
    item.decision_note = note
    item.save(update_fields=["status", "suspended_at", "decided_at", "decided_by", "decision_note", "updated_at"])
    return item


def association_overview(*, user, association_id: str) -> dict:
    """What a union's administrator may know about the network as a whole:
    how many schools, and how much the network is being used. Deliberately
    totals only - never which school published a case, how many it has, or
    anything about a child or a family. The union decides who is a member;
    it is not a party to any school's cases."""
    from datetime import timedelta

    from .models import NetworkSearchAudit, TransferAlert, TransferAlertState

    association = _association(association_id)
    _assert_association_admin(user, association)
    members = list(
        SchoolAssociationMembership.objects.select_related("school").filter(association=association)
        .order_by("school__name")
    )
    active_school_ids = [m.school_id for m in members if m.status == AssociationMembershipStatus.ACTIVE]
    open_states = [TransferAlertState.ACTIVE, TransferAlertState.VERIFICATION_PENDING, TransferAlertState.DISPUTED]
    open_cases = sum(
        1
        for scope in TransferAlert.objects.filter(
            source_school_id__in=active_school_ids, state__in=open_states
        ).values_list("association_scope", flat=True)
        if str(association.id) in (scope or [])
    )
    return {
        "association": association,
        "pending": [m for m in members if m.status == AssociationMembershipStatus.PENDING],
        "active": [m for m in members if m.status == AssociationMembershipStatus.ACTIVE],
        "suspended": [m for m in members if m.status == AssociationMembershipStatus.SUSPENDED],
        "left": [m for m in members if m.status == AssociationMembershipStatus.EXITED],
        "open_cases": open_cases,
        "searches_30_days": NetworkSearchAudit.objects.filter(
            searching_school_id__in=active_school_ids, searched_at__gte=timezone.now() - timedelta(days=30)
        ).count(),
    }
