"""Proprietors' unions (TransferVerify associations) on the web.

Two different people use these pages, and neither can reach the other's:

* SkulGen's own staff (`unions`) decide that a union exists and name who
  administers it - the same is_staff gate as the rest of the console.
* A union's administrator (everything under union/) is NOT SkulGen staff and
  belongs to no school. They sign in here, with their own form, and can do
  one thing: decide which schools are members of their union. They never see
  a student, a family, a debt, or which school published what.
"""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView, PasswordChangeView, redirect_to_login
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_POST

from apps.core.errors import Rejected
from apps.transferverify import associations
from .models import SignInLock
from apps.transferverify.models import (
    AssociationMembershipStatus,
    AssociationStatus,
    SchoolProprietorAssociation,
)


# --- SkulGen staff ---------------------------------------------------------


@staff_member_required
def unions(request):
    if request.method == "POST":
        action = request.POST.get("action")
        association_id = request.POST.get("association_id")
        try:
            if action == "create":
                union = associations.create_association(
                    name=request.POST.get("name", ""),
                    registration_reference=request.POST.get("registration_reference", ""),
                    geographic_scope=request.POST.get("geographic_scope", ""),
                )
                messages.success(request, f"{union.name} created. Name its administrator next.")
            elif action in {"activate", "suspend"}:
                union = associations.set_association_status(
                    association_id=association_id,
                    status=AssociationStatus.ACTIVE if action == "activate" else AssociationStatus.SUSPENDED,
                )
                messages.success(request, f"{union.name} is now {union.get_status_display().lower()}.")
            elif action == "add_admin":
                link, temporary_password = associations.add_association_administrator(
                    association_id=association_id,
                    email=request.POST.get("email", ""),
                    full_name=request.POST.get("full_name", ""),
                )
                if temporary_password:
                    # Shown this once and never stored readable; they must change it at first sign-in.
                    messages.warning(
                        request,
                        f"{link.user.email} can now administer {link.association.name}. "
                        f"Temporary password (shown only once): {temporary_password}",
                    )
                else:
                    messages.success(
                        request,
                        f"{link.user.email} can now administer {link.association.name}, "
                        "signing in with the SkulGen password they already have.",
                    )
            elif action == "remove_admin":
                link = associations.remove_association_administrator(
                    association_id=association_id, administrator_id=request.POST.get("administrator_id")
                )
                messages.success(request, f"{link.user.email} no longer administers {link.association.name}.")
        except Rejected as problem:
            messages.error(request, problem.message)
        return redirect(reverse("console:unions"))

    rows = SchoolProprietorAssociation.objects.annotate(
        active_schools=Count("school_memberships", filter=Q(school_memberships__status=AssociationMembershipStatus.ACTIVE)),
        pending_schools=Count("school_memberships", filter=Q(school_memberships__status=AssociationMembershipStatus.PENDING)),
    ).prefetch_related("administrators__user")
    return render(
        request,
        "console/unions.html",
        {
            "unions": [
                {"union": union, "administrators": [a for a in union.administrators.all() if a.is_active]}
                for union in rows
            ],
            # The union's own address when the deployment has one; it lands on the sign-in.
            "union_login_url": (settings.UNION_SITE_URL + "/")
            if settings.UNION_SITE_URL
            else request.build_absolute_uri(reverse("console:union_login")),
        },
    )


# --- The union's own administrator -----------------------------------------


class UnionLoginView(LoginView):
    """Five wrong passwords for one email within fifteen minutes locks that
    email for fifteen minutes (see SignInLock). While locked, even the right
    password is refused, and the page says the same thing whether or not the
    email belongs to anyone."""

    template_name = "console/union_login.html"
    redirect_authenticated_user = False

    def get_success_url(self):
        return reverse("console:union_home")

    def post(self, request, *args, **kwargs):
        minutes = SignInLock.minutes_locked(request.POST.get("username", ""))
        if minutes:
            return self._locked(minutes)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        SignInLock.clear(self.request.POST.get("username", ""))
        return super().form_valid(form)

    def form_invalid(self, form):
        minutes = SignInLock.record_failure(self.request.POST.get("username", ""))
        if minutes:
            return self._locked(minutes)
        return super().form_invalid(form)

    def _locked(self, minutes: int):
        return self.render_to_response(self.get_context_data(form=self.get_form_class()(self.request), locked_minutes=minutes), status=429)


class UnionPasswordChangeView(PasswordChangeView):
    template_name = "console/union_password.html"
    success_url = reverse_lazy("console:union_home")

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("console:union_login"))
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])
        messages.success(self.request, "Password changed.")
        return response


@require_POST
def union_logout(request):
    logout(request)
    return redirect(reverse("console:union_login"))


def union_admin_required(view):
    """Signed in, administering at least one union, and past the temporary
    password. Being SkulGen staff is neither needed nor enough."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("console:union_login"))
        if request.user.must_change_password:
            return redirect(reverse("console:union_password"))
        mine = associations.administered_associations(request.user)
        if not mine:
            return HttpResponseForbidden(
                render(request, "console/union_none.html", {}).content
            )
        request.administered_unions = mine
        return view(request, *args, **kwargs)

    return wrapped


@union_admin_required
def union_home(request):
    mine = request.administered_unions
    if len(mine) == 1:
        return redirect(reverse("console:union_detail", args=[mine[0].id]))
    return render(request, "console/union_home.html", {"unions": mine})


_MEMBER_ACTIONS = {
    "approve": (associations.approve_membership, "{school} is now a member."),
    "reject": (associations.reject_membership, "{school}'s request was declined."),
    "suspend": (associations.suspend_membership, "{school} is suspended from the union."),
    "reinstate": (associations.reinstate_membership, "{school} is a member again."),
}


@union_admin_required
def union_detail(request, association_id):
    if not any(union.id == association_id for union in request.administered_unions):
        return HttpResponseForbidden(render(request, "console/union_none.html", {}).content)

    if request.method == "POST":
        handler = _MEMBER_ACTIONS.get(request.POST.get("action"))
        try:
            if handler is None:
                raise Rejected("That action is not available.")
            act, said = handler
            item = act(
                user=request.user,
                association_id=str(association_id),
                membership_id=request.POST.get("membership_id"),
                note=request.POST.get("note", "").strip()[:500],
            )
            messages.success(request, said.format(school=item.school.name))
        except Rejected as problem:
            messages.error(request, problem.message)
        return redirect(reverse("console:union_detail", args=[association_id]))

    overview = associations.association_overview(user=request.user, association_id=str(association_id))
    return render(
        request,
        "console/union_detail.html",
        {**overview, "union": overview["association"], "several": len(request.administered_unions) > 1},
    )
