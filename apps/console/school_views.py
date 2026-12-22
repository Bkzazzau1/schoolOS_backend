"""The console's school pages: every school across every account, and one
school in full, where SkulGen's staff can also close (terminate) or reopen it."""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.organizations.closure import ClosureError, close_school, reopen_organization, reopen_school
from apps.schools.models import School
from apps.schools.places import STATES, set_place

from .promo_views import handle_reward_action, school_rewards
from .school_profile import school_profile, with_list_figures

#: Which schools a list shows: open ones unless asked otherwise.
ACCOUNT_FILTERS = (("", "Open"), ("closed", "Closed"), ("all", "Open and closed"))
LIST_LIMIT = 500


def filter_by_open_state(queryset, which: str):
    if which == "closed":
        return queryset.filter(is_active=False)
    if which == "all":
        return queryset
    return queryset.filter(is_active=True)


def names_match(typed: str, name: str) -> bool:
    """The operator typed the name to confirm a close (spacing and case ignored)."""
    return " ".join(typed.split()).casefold() == " ".join(name.split()).casefold()


@staff_member_required
def school_list(request):
    q = request.GET.get("q", "").strip()
    state = request.GET.get("state", "").strip()
    which = request.GET.get("account", "").strip()

    schools = filter_by_open_state(School.objects.select_related("organization"), which)
    if q:
        schools = schools.filter(name__icontains=q)
    if state:
        schools = schools.filter(state=state)
    schools = with_list_figures(schools).order_by("name")
    total = schools.count()
    return render(
        request,
        "console/schools.html",
        {
            "schools": schools[:LIST_LIMIT],
            "total": total,
            "limited": total > LIST_LIMIT,
            "q": q,
            "state": state,
            "which": which,
            "states": STATES,
            "account_filters": ACCOUNT_FILTERS,
        },
    )


@staff_member_required
def school_detail(request, school_id):
    school = get_object_or_404(
        School.objects.select_related("organization", "organization__closed_by", "closed_by"), id=school_id
    )
    if request.method == "POST":
        _handle_school_action(request, school)
        return redirect(reverse("console:school_detail", args=[school.id]))

    return render(
        request,
        "console/school_detail.html",
        {
            "school": school,
            "organization": school.organization,
            "profile": school_profile(school),
            "rewards": school_rewards(school),
            "states": STATES,
        },
    )


def _handle_school_action(request, school) -> None:
    action = request.POST.get("action")
    if handle_reward_action(request, school, action):
        return
    try:
        if action == "set_place":
            set_place(school, state=request.POST.get("state"), lga=request.POST.get("lga"))
            messages.success(request, f"{school.name}: state and LGA saved.")
        elif action == "close":
            if not names_match(request.POST.get("confirm_name", ""), school.name):
                raise ClosureError(f"Type the school's name exactly ({school.name}) to confirm closing it.")
            closed_account = close_school(
                school,
                actor=request.user,
                reason=request.POST.get("reason", ""),
                close_account_if_last=request.POST.get("close_account") == "on",
            )
            messages.success(
                request,
                f"{school.name} is closed. Its people can no longer use it; nothing it recorded was erased."
                + (f" The {school.organization.name} account was closed with it." if closed_account else ""),
            )
        elif action == "reopen":
            organization = school.organization
            if organization is not None and not organization.is_active:
                reopened = reopen_organization(organization, actor=request.user)
                names = ", ".join(s.name for s in reopened) or "no schools"
                messages.success(request, f"The {organization.name} account is open again, with {names}.")
            else:
                reopen_school(school, actor=request.user)
                messages.success(request, f"{school.name} is open again. Everyone's access is back as it was.")
    except (ClosureError, ValueError) as problem:
        messages.error(request, str(problem))
