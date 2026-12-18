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
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_POST

from apps.core.errors import Rejected
from apps.transferverify import associations
from apps.unions import joining
from apps.unions import services as union_services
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
                    level=request.POST.get("level", ""),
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
            elif action == "update":
                union = associations.update_association(
                    association_id=association_id,
                    name=request.POST.get("name", ""),
                    level=request.POST.get("level", ""),
                    geographic_scope=request.POST.get("geographic_scope", ""),
                    registration_reference=request.POST.get("registration_reference", ""),
                )
                messages.success(request, f"Saved {union.name}.")
            elif action == "delete":
                name = associations.delete_association(association_id=association_id)
                messages.success(request, f"{name} was deleted.")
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
    ).select_related("parent").prefetch_related("administrators__user")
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


def union_join(request, association_id):
    """The one union page with no sign-in: a proprietor asking to join. It
    shows the chapter's name and the chapters under it, takes the form, and
    says thank you - never anything about who is already a member."""
    form = joining.joining_form(association_id)
    if form is None:
        return render(request, "console/union_join.html", {"closed": True}, status=404)
    context = {**form, "union": form["association"], "sent": request.GET.get("sent") == "1", "entered": {}}
    if request.method == "POST":
        # A field people never see; only a script fills it in. It gets the same thank-you and nothing is kept.
        if not request.POST.get("website"):
            try:
                joining.apply_to_join(association_id=association_id, payload=request.POST)
            except Rejected as problem:
                return render(request, "console/union_join.html",
                              {**context, "problem": problem.message, "entered": request.POST}, status=400)
        return redirect(request.path + "?sent=1")
    return render(request, "console/union_join.html", context)


@union_admin_required
def union_home(request):
    mine = request.administered_unions
    if len(mine) == 1:
        return redirect(reverse("console:union_members", args=[mine[0].id]))
    return render(request, "console/union_home.html", {"unions": _as_tree(mine)})


def _as_tree(chapters) -> list[dict]:
    """The chapters in reading order - each under the one it belongs to - with
    how deep it sits, for indenting."""
    known = {chapter.id for chapter in chapters}
    children: dict = {}
    for chapter in chapters:
        key = chapter.parent_id if chapter.parent_id in known else None
        children.setdefault(key, []).append(chapter)
    rows: list[dict] = []

    def walk(parent_id, depth):
        for chapter in sorted(children.get(parent_id, []), key=lambda c: c.name.lower()):
            rows.append({"chapter": chapter, "depth": depth, "indent": depth * 1.5})
            walk(chapter.id, depth + 1)

    walk(None, 0)
    return rows


def _union_page(view):
    """A page about one chapter the signed-in administrator runs. Hands the
    view that chapter's id as a string; a POST always comes back to the same
    page with what happened said plainly."""

    @union_admin_required
    @wraps(view)
    def wrapped(request, association_id, *args, **kwargs):
        if not any(union.id == association_id for union in request.administered_unions):
            return HttpResponseForbidden(render(request, "console/union_none.html", {}).content)
        try:
            response = view(request, str(association_id), *args, **kwargs)
        except Rejected as problem:
            messages.error(request, problem.message)
            response = None
        if response is None:
            return redirect(request.path)
        return response

    return wrapped


def _page(request, template, association, tab, **context):
    return render(request, template, {
        "union": association, "tab": tab, "several": len(request.administered_unions) > 1,
        "trail": list(reversed(association.ancestors())), **context,
    })


@_union_page
def union_members(request, association_id):
    who = {"user": request.user, "association_id": association_id}
    if request.method == "POST":
        action, member_id = request.POST.get("action"), request.POST.get("member_id")
        if action == "register":
            member = union_services.register_member(**who, payload=request.POST)
            messages.success(request, f"{member.full_name} registered as member {member.number}.")
        elif action == "update":
            member = union_services.update_member(**who, member_id=member_id, payload=request.POST)
            messages.success(request, f"Saved {member.full_name}.")
        elif action in {"active", "suspended", "left"}:
            member = union_services.set_member_status(**who, member_id=member_id, status=action)
            messages.success(request, f"{member.full_name} is now marked {member.get_status_display().lower()}.")
        elif action == "delete":
            name = union_services.delete_member(**who, member_id=member_id)
            messages.success(request, f"{name} was removed from the register.")
        elif action in {"open_joining", "close_joining"}:
            chapter = joining.set_open_to_applications(**who, is_open=action == "open_joining")
            messages.success(request, "The registration form is open. Share its link with proprietors."
                             if chapter.open_to_applications else "The registration form is closed.")
        elif action == "approve":
            member = joining.approve_application(**who, application_id=request.POST.get("application_id"))
            messages.success(request, f"{member.full_name} approved as member {member.number}.")
        elif action == "decline":
            name = joining.decline_application(**who, application_id=request.POST.get("application_id"))
            messages.success(request, f"{name}'s application was declined.")
        elif action == "import":
            report = joining.import_members(**who, upload=request.FILES.get("file"))
            if report["added"]:
                messages.success(request, f"{report['added']} member(s) added from the file.")
            if report["skipped_count"]:
                messages.warning(request, f"{report['skipped_count']} row(s) were not added - see the list below.")
                # Read once by the page this POST comes back to.
                request.session["union_import_report"] = {"skipped": report["skipped"], "count": report["skipped_count"]}
            if not report["added"] and not report["skipped_count"]:
                messages.warning(request, "That file has headings but no members under them.")
        return None
    if request.GET.get("template") == "csv":
        response = HttpResponse(joining.template_csv(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="union-members-template.csv"'
        return response
    data = union_services.register(**who, query=request.GET.get("q", ""), status=request.GET.get("status", ""))
    editing = next((m for m in data["members"] if str(m.id) == request.GET.get("edit")), None)
    join_path = reverse("console:union_join", args=[association_id])
    return _page(request, "console/union_members.html", data["association"], "members",
                 waiting=joining.waiting(data["association"]),
                 join_url=(settings.UNION_SITE_URL + join_path) if settings.UNION_SITE_URL
                 else request.build_absolute_uri(join_path),
                 import_report=request.session.pop("union_import_report", None),
                 max_rows=joining.MAX_ROWS,
                 members=data["members"], counts=data["counts"], editing=editing,
                 q=request.GET.get("q", ""), status=request.GET.get("status", ""))


@_union_page
def union_meetings(request, association_id):
    who = {"user": request.user, "association_id": association_id}
    if request.method == "POST":
        action, meeting_id = request.POST.get("action"), request.POST.get("meeting_id")
        if action == "schedule":
            meeting = union_services.schedule_meeting(**who, payload=request.POST)
            messages.success(request, f"{meeting.title} is scheduled.")
        elif action in {"held", "cancelled"}:
            meeting = union_services.close_meeting(**who, meeting_id=meeting_id, outcome=action,
                                                   minutes=request.POST.get("minutes", ""))
            messages.success(request, f"{meeting.title} is marked {meeting.get_status_display().lower()}.")
        elif action == "announce":
            _say_how_the_notice_went(request, union_services.announce_meeting(**who, meeting_id=meeting_id))
        elif action == "delete":
            messages.success(request, f"{union_services.delete_meeting(**who, meeting_id=meeting_id)} was deleted.")
        return None
    data = union_services.meetings(**who)
    return _page(request, "console/union_meetings.html", data["association"], "meetings",
                 coming=data["coming"], past=data["past"])


def _say_how_the_notice_went(request, notice):
    if notice.email_problem:
        messages.warning(request, f"Posted on the notice board. Not emailed: {notice.email_problem}")
    else:
        messages.success(request, f"Posted on the notice board and emailed to {notice.emailed_to} member(s).")


@_union_page
def union_notices(request, association_id):
    who = {"user": request.user, "association_id": association_id}
    if request.method == "POST":
        if request.POST.get("action") == "post":
            notice = union_services.post_notice(
                **who, title=request.POST.get("title", ""), body=request.POST.get("body", ""),
                include_sub_chapters=request.POST.get("include_sub_chapters") == "on",
            )
            _say_how_the_notice_went(request, notice)
        elif request.POST.get("action") == "delete":
            title = union_services.delete_notice(**who, notice_id=request.POST.get("notice_id"))
            messages.success(request, f"{title} was taken off the board.")
        return None
    data = union_services.notice_board(**who)
    association = data.pop("association")
    return _page(request, "console/union_notices.html", association, "notices",
                 has_chapters=association.chapters.exists(), **data)


@_union_page
def union_chapters(request, association_id):
    here = associations._association(association_id)
    if request.method == "POST":
        action = request.POST.get("action")
        target = str(request.POST.get("chapter_id") or association_id)
        # Everything here is about this chapter or one under it - never one beside or above it.
        if target not in {association_id, *[str(c.id) for c in here.descendants()]}:
            raise Rejected("That chapter is not under this one.")
        chapter = associations._association(target)
        if action == "create":
            made = associations.create_chapter(
                user=request.user, parent_id=target, name=request.POST.get("name", ""),
                level=request.POST.get("level", ""), geographic_scope=request.POST.get("geographic_scope", ""),
            )
            messages.success(request, f"{made.name} created under {made.parent.name}.")
        elif action == "update":
            saved = associations.update_association(
                association_id=target, name=request.POST.get("name", ""), level=request.POST.get("level", ""),
                geographic_scope=request.POST.get("geographic_scope", ""),
                registration_reference=chapter.registration_reference,
            )
            messages.success(request, f"Saved {saved.name}.")
        elif action == "delete":
            if target == association_id:
                raise Rejected("Open the chapter above this one to delete it.")
            messages.success(request, f"{associations.delete_association(association_id=target)} was deleted.")
        elif action == "add_admin":
            link, temporary_password = associations.add_chapter_administrator(
                user=request.user, association_id=target,
                email=request.POST.get("email", ""), full_name=request.POST.get("full_name", ""),
            )
            if temporary_password:
                messages.warning(request, f"{link.user.email} can now run {link.association.name}. "
                                          f"Temporary password (shown only once): {temporary_password}")
            else:
                messages.success(request, f"{link.user.email} can now run {link.association.name}, "
                                          "signing in with the SkulGen password they already have.")
        elif action == "remove_admin":
            link = associations.remove_chapter_administrator(
                user=request.user, association_id=target, administrator_id=request.POST.get("administrator_id"),
            )
            messages.success(request, f"{link.user.email} no longer runs {link.association.name}.")
        return None

    return _page(
        request, "console/union_chapters.html", here, "chapters",
        rows=[
            {**row,
             "administrators": [a for a in row["chapter"].administrators.select_related("user") if a.is_active],
             "member_count": row["chapter"].members.filter(status="active").count()}
            for row in _as_tree([here, *here.descendants()])
        ],
    )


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
        {**overview, "union": overview["association"], "several": len(request.administered_unions) > 1,
         "tab": "schools", "trail": list(reversed(overview["association"].ancestors()))},
    )
