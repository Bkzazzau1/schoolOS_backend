"""The partner printer's portal, at /printer/ (print.md 9; step 8).

A small page for a phone. The printer signs in with their own login (never a school's, never SkulGen staff's), sees
the jobs SkulGen gave their business, and moves each on: accept or decline it, start printing, check it with a photo,
send it out. They never see a school's price, SkulGen's margin or a list of pupils. A job's files open through links
that last ten minutes, only while the job is being worked on, and every opening is recorded.

Wrong passwords lock the email for a while, as on the union sign-in (SignInLock).
"""

from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView, PasswordChangeView, redirect_to_login
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework.exceptions import APIException

from apps.core.errors import Rejected
from apps.media.storage.base import MediaStorageError
from apps.printing import id_card_orders, partners, production, sheet_orders
from apps.printing.constants import FILE_LINK_SECONDS, PHOTO_MAX_BYTES, PrinterJobStatus, ProductKind, State
from apps.printing.models import PrintJob

from .models import SignInLock

_ACTIVE = (PrinterJobStatus.ACCEPTED, PrinterJobStatus.IN_PRODUCTION, PrinterJobStatus.CHECKED)


class PrinterLoginView(LoginView):
    template_name = "console/printer_login.html"
    redirect_authenticated_user = False

    def get_success_url(self):
        return reverse("printer:home")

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
        return self.render_to_response(
            self.get_context_data(form=self.get_form_class()(self.request), locked_minutes=minutes), status=429)


class PrinterPasswordView(PasswordChangeView):
    template_name = "console/printer_password.html"
    success_url = reverse_lazy("printer:home")

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("printer:login"))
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
def printer_logout(request):
    logout(request)
    return redirect(reverse("printer:login"))


def printer_required(view):
    """Signed in, signing in for at least one active printer, and past the temporary password. SkulGen staff are
    refused: they use the console."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("printer:login"))
        if request.user.must_change_password:
            return redirect(reverse("printer:password"))
        mine = partners.partners_for(request.user)
        if not mine:
            return HttpResponseForbidden(render(request, "console/printer_none.html", {}).content)
        request.print_partners = mine
        return view(request, *args, **kwargs)

    return wrapped


def _card(job: PrintJob) -> dict:
    """What the printer may know about a job: no price, no margin, no pupils."""
    order = job.order
    product = order.product
    choices = []
    for key, value in (order.options or {}).items():
        spec = (product.options or {}).get(key) or {}
        choices.append(f"{spec.get('label', key)}: {(spec.get('choices') or {}).get(value, value)}")
    if order.sheet_kind:
        # The job sheet of exam sheets: size, paper, binding and pages (print.md 5).
        choices += sheet_orders.job_lines(order, sheet_orders.pages_each(order))
    elif product.kind == ProductKind.ID_CARD:
        # Plastic ID cards: the card, the bleed and the sides.
        choices += id_card_orders.job_lines(order)
    school = order.school
    place = ", ".join(part for part in (school.location, school.lga, school.get_state_display()) if part)
    today = timezone.localdate()
    return {
        "job": job, "order": order, "product": product.name, "quantity": order.quantity, "choices": choices,
        "rush": order.rush, "school": school.name, "place": place, "status": job.get_status_display(),
        "paused": order.state == State.ON_HOLD, "cancelled": order.state == State.CANCELLED,
        "late": job.status in production.OPEN_JOB_STATUSES and today > job.due_on,
        "days_left": (job.due_on - today).days,
    }


@printer_required
def printer_home(request):
    jobs = PrintJob.objects.filter(partner__in=request.print_partners).select_related(
        "order__product", "order__school", "partner").order_by("due_on")
    since = timezone.now() - timedelta(days=60)
    return render(request, "console/printer_home.html", {
        "offered": [_card(j) for j in jobs.filter(status=PrinterJobStatus.OFFERED)],
        "in_hand": [_card(j) for j in jobs.filter(status__in=_ACTIVE)],
        "done": [_card(j) for j in jobs.filter(status=PrinterJobStatus.DISPATCHED, dispatched_at__gte=since)
                 .order_by("-dispatched_at")[:30]],
        "partners": request.print_partners,
    })


def _photo(request) -> tuple[bytes | None, str]:
    upload = request.FILES.get("photo")
    if upload is None:
        return None, ""
    if upload.size > PHOTO_MAX_BYTES:
        raise Rejected(f"The photo is too big. Send one under {PHOTO_MAX_BYTES // (1024 * 1024)} MB.")
    return upload.read(PHOTO_MAX_BYTES + 1), (upload.content_type or "").lower()


def _act(request, job_id) -> str:
    post, user, step = request.POST, request.user, request.POST.get("step", "")
    if step == "accept":
        production.accept(user, job_id)
        return "Accepted. The files are open below."
    if step == "decline":
        production.decline(user, job_id, post.get("reason", ""))
        return "Declined. SkulGen will give it to another printer."
    if step == "start":
        production.start(user, job_id)
        return "Marked as printing."
    if step == "checked":
        data, kind = _photo(request)
        production.quality_checked(user, job_id, photo=data, photo_type=kind, note=post.get("note", ""))
        return "Quality checked. Send it out when it is packed."
    if step == "dispatched":
        production.dispatched(user, job_id, carrier=post.get("carrier", ""), tracking=post.get("tracking", ""),
                              note=post.get("note", ""))
        return "Sent out. Thank you."
    raise Rejected("Choose what to do.")


@printer_required
def printer_job(request, job_id):
    job = PrintJob.objects.filter(id=job_id, partner__in=request.print_partners).select_related(
        "order__product", "order__school", "partner").first()
    if job is None:
        raise Http404("There is no such job.")
    if request.method == "POST":
        try:
            messages.success(request, _act(request, job.id))
        except (Rejected, APIException) as error:
            messages.error(request, error.message if isinstance(error, Rejected) else str(error.detail))
        return redirect(reverse("printer:job", args=[job.id]))
    job.refresh_from_db()
    files = []
    if production.files_open(job):
        files = [{"file": f, "link": reverse("printer:file", args=[production.file_link(request.user, job, f)])}
                 for f in production.job_files(job)]
    return render(request, "console/printer_job.html", {
        "card": _card(job), "files": files, "link_minutes": FILE_LINK_SECONDS // 60,
        "may_go_out": production.may_go_out(job.order),
    })


@printer_required
def printer_file(request, token):
    try:
        file, data = production.open_file(request.user, token, ip=request.META.get("REMOTE_ADDR"))
    except Rejected as error:
        return HttpResponse(error.message, status=410, content_type="text/plain; charset=utf-8")
    except APIException:
        raise Http404("There is no such file.")
    except MediaStorageError:
        return HttpResponse("The file could not be read just now. Try again shortly.", status=503)
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{production.file_name(file.order, file)}.pdf"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
