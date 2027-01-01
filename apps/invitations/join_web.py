"""The pages someone opens from a staff join link (apps/invitations/join.py), in any browser, without the app.

  /join/<link>/        the registration form: their details and the password they choose
  /join/<link>/code/   from the shared link: the code emailed to them, which sends the registration to the school

Plain server-rendered pages, like the invitation pages (web.py): never cached, never passing the link on as a
referrer. The registration waiting for a code is remembered in the browser's session, never in the address.
"""

from django.core.cache import cache
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache

from apps.core.errors import Rejected
from apps.staff.constants import STUDY_LEVELS

from . import join
from .models import StaffJoinLink, StaffRegistration
from .service import InvitationError
from .tokens import hash_token
from .web import _page

#: Form posts per link and address in 15 minutes: enough for a staff room sharing one Wi-Fi, not for guessing.
MAX_POSTS = 40
WINDOW = 15 * 60
SESSION_KEY = "staff_join_registration"
FIELDS = ("name", "email", "phone", "nin", "gender", "dateOfBirth", "stateOfOrigin", "address", "jobTitle",
          "workArea", "level", "institution", "course", "year", "nextOfKinName", "nextOfKinPhone", "bankName",
          "accountName", "accountNumber", "password", "password2")


def _too_many(request, token: str) -> bool:
    key = f"join-web:{request.META.get('REMOTE_ADDR', '')}:{hash_token(token)[:16]}"
    cache.add(key, 0, WINDOW)
    try:
        return cache.incr(key) > MAX_POSTS
    except ValueError:
        return False


def _link_or_page(request, token):
    try:
        return join.find_link(token, request_school=getattr(request, "school", None)), None
    except InvitationError as error:
        return None, _page(request, "invalid", {"message": error.message}, status=error.status)


def _done(request, reg: StaffRegistration):
    request.session.pop(SESSION_KEY, None)
    return _page(request, "join_done", {"name": reg.name, "school": reg.school.name, "email": reg.email})


@never_cache
def join_page(request, token):
    link, refused = _link_or_page(request, token)
    if refused is not None:
        return refused
    context = {
        "school": link.school.name, "email_fixed": link.email if link.kind == StaffJoinLink.Kind.EMAIL else "",
        "areas": join.work_areas(link.school), "levels": STUDY_LEVELS, "genders": join.GENDERS,
        "values": {}, "error": "",
    }
    if request.method != "POST":
        return _page(request, "join", context)
    if _too_many(request, token):
        return _page(request, "invalid", {"message": "Too many tries. Please wait a while and try again."}, status=429)
    form = {key: request.POST.get(key, "") for key in FIELDS}
    context["values"] = {key: value for key, value in form.items() if not key.startswith("password")}
    try:
        reg = join.register(link, form)
    except Rejected as rejected:
        context["error"] = rejected.message
        return _page(request, "join", context, status=400)
    if reg.status == StaffRegistration.Status.PENDING:
        return _done(request, reg)
    request.session[SESSION_KEY] = str(reg.id)
    return redirect(f"/join/{token}/code/")


@never_cache
def code_page(request, token):
    link, refused = _link_or_page(request, token)
    if refused is not None:
        return refused
    reg = join.waiting_for_code(request.session.get(SESSION_KEY))
    if reg is None or reg.link_id != link.id:
        return _page(request, "invalid", {"message": "Open the registration link again and fill in the form."},
                     status=404)
    context = {"school": reg.school.name, "email": reg.email, "error": "", "notice": ""}
    if request.method != "POST":
        return _page(request, "join_code", context)
    if _too_many(request, token):
        return _page(request, "invalid", {"message": "Too many tries. Please wait a while and try again."}, status=429)
    try:
        if request.POST.get("resend"):
            join.resend_code(reg)
            context["notice"] = "We sent you a new code."
            return _page(request, "join_code", context)
        reg = join.confirm_code(reg.id, request.POST.get("code", ""))
    except Rejected as rejected:
        context["error"] = rejected.message
        return _page(request, "join_code", context, status=400)
    return _done(request, reg)
