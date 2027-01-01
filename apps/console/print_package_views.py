"""SkulGen Print packages in the console (print.md 6, step 11).

SkulGen staff give a school a package for one of its terms once the school has paid SkulGen for it (outside the app
for now), with the number of pupils it covers, and see what its orders used. The catalogue and its quantities are
changed in the Django admin. Everything goes through apps/printing/packages.py.
"""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from rest_framework.exceptions import APIException

from apps.academics.models import AcademicTerm
from apps.core.errors import Rejected
from apps.printing import packages
from apps.printing.models import PrintPackage, PrintSchoolPackage
from apps.schools.models import School
from apps.students.services import billable_student_count

#: How many of a school's terms the page lists, the latest first.
_TERMS = 9


def _catalogue() -> list[dict]:
    return [{"package": package, "items": list(package.items.select_related("product").order_by("product__name"))}
            for package in PrintPackage.objects.filter(is_active=True)]


@staff_member_required
def print_packages(request):
    wanted = request.GET.get("school", "")
    if wanted:
        school = School.objects.filter(id=wanted).first() if _is_uuid(wanted) else None
        if school is not None:
            return redirect(reverse("console:print_school_packages", args=[school.id]))
        messages.error(request, "Choose the school.")
    given = PrintSchoolPackage.objects.select_related("school", "package", "assigned_by").order_by("-assigned_at")
    return render(request, "console/print_packages.html", {
        "catalogue": _catalogue(),
        "given": given[:100],
        "schools": School.objects.filter(is_active=True).order_by("name"),
    })


def _is_uuid(value) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _term(school, term_id) -> packages.SchoolTerm:
    term = AcademicTerm.objects.select_related("session").filter(id=term_id, session__school=school).first() \
        if _is_uuid(term_id) else None
    if term is None:
        raise Rejected("Choose one of the school's terms.")
    return packages.SchoolTerm(id=str(term.id), name=term.name, session=term.session.name, starts_on=term.starts_on,
                               ends_on=term.ends_on)


def _act(request, school) -> str:
    post = request.POST
    action = post.get("action", "")
    if action == "assign":
        given = packages.assign(request.user, school, _term(school, post.get("term_id")),
                                package_code=post.get("package", ""), pupils=post.get("pupils"),
                                note=post.get("note", ""))
        return f"{school.name} has the {given.package.name} package for {given.term_name} {given.session_name}, " \
               f"for {given.pupils:,} pupils."
    if action == "remove":
        removed = packages.remove(request.user, school, post.get("package_id"))
        return f"The package for {removed.term_name} {removed.session_name} was taken away."
    raise Rejected("Unknown action.")


@staff_member_required
def print_school_packages(request, school_id):
    school = get_object_or_404(School, id=school_id)
    if request.method == "POST":
        try:
            messages.success(request, _act(request, school))
        except (Rejected, APIException) as error:
            messages.error(request, error.message if isinstance(error, Rejected) else str(error.detail))
        return redirect(reverse("console:print_school_packages", args=[school.id]))

    given = {found.term_id: found for found in PrintSchoolPackage.objects.filter(school=school)
             .select_related("package", "assigned_by")}
    terms = AcademicTerm.objects.select_related("session").filter(session__school=school) \
        .order_by("-starts_on")[:_TERMS]
    rows = []
    for term in terms:
        found = given.pop(str(term.id), None)
        rows.append({"term": term, "given": found, "summary": packages.summary(found) if found else None})
    return render(request, "console/print_school_packages.html", {
        "school": school,
        "rows": rows,
        # A package whose term is no longer among the latest (or was deleted from the school's records).
        "older": [{"given": found, "summary": packages.summary(found)} for found in given.values()],
        "catalogue": _catalogue(),
        "pupils": billable_student_count(school),
    })
