"""Gate terminals, from SkulGen's side: schools' orders, and activating the
machines SkulGen delivers. A school cannot activate a terminal itself."""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.fingerprints import services as fingerprints
from apps.schools.models import School
from apps.terminals import activation


@staff_member_required
def terminals(request):
    if request.method == "POST":
        action = request.POST.get("action")
        school_id = request.POST.get("school_id", "").strip()
        order_id = request.POST.get("order_id", "").strip()
        try:
            if action == "deactivate":
                serial = request.POST.get("serial", "")
                activation.deactivate_terminal(serial)
                messages.success(request, f"Terminal {activation.tidy_serial(serial)} deactivated.")
            else:
                school = get_object_or_404(School, id=school_id) if school_id else None
                if school is None:
                    raise activation.ActivationProblem("Choose the school.")
                if action == "activate":
                    serial = activation.activate_terminal(
                        school=school,
                        serial=request.POST.get("serial", ""),
                        name=request.POST.get("name", ""),
                        order_id=order_id,
                    )
                    messages.success(request, f"Terminal {serial} is active for {school.name}.")
                elif action == "activate_readers":
                    allowed = activation.activate_readers(school=school, order_id=order_id)
                    messages.success(request, f"{school.name} may now use {allowed} fingerprint reader{'s' if allowed != 1 else ''}.")
                elif action == "set_readers":
                    try:
                        allowed = fingerprints.set_readers_allowed(school, request.POST.get("count", ""))
                    except fingerprints.SetupProblem as problem:
                        raise activation.ActivationProblem(str(problem)) from problem
                    messages.success(request, f"{school.name} may now use {allowed} fingerprint reader{'s' if allowed != 1 else ''}.")
                elif action == "remove_reader":
                    reader_id = request.POST.get("reader_id", "").strip()
                    try:
                        fingerprints.remove_reader(school, reader_id)
                    except fingerprints.SetupProblem as problem:
                        raise activation.ActivationProblem(str(problem)) from problem
                    messages.success(request, f"Reader {reader_id} removed from {school.name}. Its place is free again.")
                elif action == "arrange":
                    activation.arrange_order(school.id, order_id, request.POST.get("note", ""))
                    messages.success(request, f"{school.name} can see their order is being arranged.")
                elif action == "decline":
                    activation.decline_order(school.id, order_id, request.POST.get("note", ""))
                    messages.success(request, f"{school.name}'s order declined.")
                else:
                    raise activation.ActivationProblem("Unknown action.")
        except activation.ActivationProblem as problem:
            messages.error(request, str(problem))
        return redirect(reverse("console:terminals"))

    return render(
        request,
        "console/terminals.html",
        {
            "open_orders": activation.orders(open_only=True),
            "closed_orders": activation.orders(open_only=False),
            "terminals": activation.terminals_in_use(),
            "reader_schools": fingerprints.readers_everywhere(),
            "schools": School.objects.filter(is_active=True).order_by("name"),
        },
    )
