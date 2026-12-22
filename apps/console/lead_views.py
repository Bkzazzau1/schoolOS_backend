"""Marketing, from SkulGen's side: leads, the schools that are not on SkulGen yet (apps.leads).

  /console/marketing/leads/              every lead: counts by status, filters, search, who is due a follow-up
  /console/marketing/leads/new/          add one by hand
  /console/marketing/leads/import/       make leads of a union's register (only with the union's agreement)
  /console/marketing/leads/<id>/         call, WhatsApp or email them; status, who looks after it, next follow-up, the timeline
  /console/marketing/leads/<id>/edit/    correct its details
"""

import re
import uuid
from datetime import date

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.leads import services
from apps.leads.models import MANUAL_KINDS, OPEN_STATUSES, ActivityKind, ContactRole, Lead, LeadSource, LeadStatus, SchoolSize
from apps.schools.models import SchoolType
from apps.schools.places import STATE_LABELS, STATES
from apps.transferverify.models import SchoolProprietorAssociation

from .marketing_views import _unions

PAGE_SIZE = 50

_TONES = {
    LeadStatus.NEW: "info",
    LeadStatus.CONTACTED: "warn",
    LeadStatus.DEMO: "serious",
    LeadStatus.SIGNED_UP: "good",
    LeadStatus.WON: "good",
    LeadStatus.LOST: "muted",
}

_FIELDS = ("school_name", "contact_name", "contact_role", "phone", "email", "state", "lga", "school_type", "size", "message")


def _today() -> date:
    return timezone.localdate()


def _whatsapp(lead: Lead) -> str:
    """A wa.me link: the number in international form, digits only."""
    if lead.phone_normalized:
        return f"https://wa.me/234{lead.phone_normalized[1:]}"
    digits = re.sub(r"\D", "", lead.phone)
    return f"https://wa.me/{digits}" if lead.phone.strip().startswith("+") and digits else ""


def _staff_member(raw: str):
    """The SkulGen staff member a form named by id, or None."""
    try:
        return services.staff_people().filter(id=uuid.UUID(raw)).first()
    except (ValueError, TypeError):
        return None


def _choices() -> dict:
    return {
        "statuses": LeadStatus.choices,
        "sources": LeadSource.choices,
        "states": STATES,
        "roles": ContactRole.choices,
        "sizes": SchoolSize.choices,
        "school_types": SchoolType.choices,
        "kinds": [(k.value, k.label) for k in MANUAL_KINDS],
        "staff": services.staff_people(),
    }


@staff_member_required
def leads(request):
    today = _today()
    status = request.GET.get("status", "open")
    source = request.GET.get("source", "")
    state = request.GET.get("state", "")
    owner = request.GET.get("owner", "")
    due = request.GET.get("due") == "1"
    query = " ".join(request.GET.get("q", "").split())

    found = Lead.objects.select_related("owner", "union", "school")
    if status == "open":
        found = found.filter(status__in=OPEN_STATUSES)
    elif status in LeadStatus.values:
        found = found.filter(status=status)
    else:
        status = "all"
    if source in LeadSource.values:
        found = found.filter(source=source)
    if state in STATE_LABELS:
        found = found.filter(state=state)
    if owner == "me":
        found = found.filter(owner=request.user)
    elif owner == "none":
        found = found.filter(owner__isnull=True)
    elif owner:
        person = _staff_member(owner)
        found = found.filter(owner=person) if person else found.none()
    if due:
        found = found.filter(status__in=OPEN_STATUSES, next_follow_up__lte=today)
    if query:
        digits = re.sub(r"\D", "", query)
        match = Q(school_name__icontains=query) | Q(contact_name__icontains=query) | Q(email__icontains=query) | Q(lga__icontains=query)
        if len(digits) >= 4:
            match |= Q(phone_normalized__contains=digits[-10:]) | Q(phone__contains=digits)
        found = found.filter(match)
    if due:
        found = found.order_by("next_follow_up", "-created_at")

    counts = dict(Lead.objects.values_list("status").annotate(n=Count("id")))
    stats = [{"value": value, "label": label, "n": counts.get(value, 0), "tone": _TONES[value]} for value, label in LeadStatus.choices]
    page = Paginator(found, PAGE_SIZE).get_page(request.GET.get("page"))
    rows = [
        {
            "lead": lead,
            "tone": _TONES[lead.status],
            "overdue": lead.is_open and lead.next_follow_up and lead.next_follow_up <= today,
            "where": ", ".join(p for p in (lead.lga, STATE_LABELS.get(lead.state, "")) if p),
        }
        for lead in page
    ]
    keep = request.GET.copy()
    keep.pop("page", None)
    return render(
        request,
        "console/leads.html",
        {
            "rows": rows,
            "page": page,
            "keep": keep.urlencode(),
            "stats": stats,
            "open_count": sum(counts.get(s, 0) for s in OPEN_STATUSES),
            "total": sum(counts.values()),
            "due_count": Lead.objects.filter(status__in=OPEN_STATUSES, next_follow_up__lte=today).count(),
            "mine_count": Lead.objects.filter(status__in=OPEN_STATUSES, owner=request.user).count(),
            "filters": {"status": status, "source": source, "state": state, "owner": owner, "due": due, "q": query},
            "tab": "leads",
            **_choices(),
        },
    )


def _posted(request) -> dict:
    return {key: request.POST.get(key, "") for key in _FIELDS}


@staff_member_required
def lead_edit(request, lead_id=None):
    lead = get_object_or_404(Lead, id=lead_id) if lead_id else None
    values = {key: getattr(lead, key) for key in _FIELDS} if lead else {}
    if request.method == "POST":
        values = _posted(request)
        try:
            if lead:
                services.update(lead, values, actor=request.user)
                messages.success(request, "Saved.")
            else:
                lead = services.create(values, source=LeadSource.MANUAL, actor=request.user)
                if request.POST.get("mine") == "on":
                    services.assign(lead, request.user, actor=request.user)
                messages.success(request, f"{lead.school_name} added.")
            return redirect("console:lead_detail", lead.id)
        except services.LeadProblem as problem:
            messages.error(request, problem.message)
    return render(request, "console/lead_form.html", {"lead": lead, "values": values, "tab": "leads", **_choices()})


@staff_member_required
def lead_detail(request, lead_id):
    lead = get_object_or_404(Lead.objects.select_related("owner", "union", "union_member", "school", "created_by"), id=lead_id)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "status":
                services.set_status(lead, request.POST.get("status", ""), actor=request.user, lost_reason=request.POST.get("lost_reason", ""))
                messages.success(request, f"Status: {lead.get_status_display()}.")
            elif action == "owner":
                picked = request.POST.get("owner", "")
                person = _staff_member(picked)
                if picked and person is None:
                    raise services.LeadProblem("Choose someone from the list.")
                services.assign(lead, person, actor=request.user)
                messages.success(request, "Saved.")
            elif action == "follow_up":
                raw = request.POST.get("next_follow_up", "").strip()
                try:
                    when = date.fromisoformat(raw) if raw else None
                except ValueError as exc:
                    raise services.LeadProblem("Enter the follow-up as a date.") from exc
                services.follow_up(lead, when, actor=request.user)
                messages.success(request, "Follow-up saved." if when else "Follow-up cleared.")
            elif action == "note":
                services.note(lead, request.POST.get("kind", ""), request.POST.get("text", ""), author=request.user)
                when = request.POST.get("then_follow_up", "").strip()
                if when:
                    try:
                        services.follow_up(lead, date.fromisoformat(when), actor=request.user)
                    except ValueError as exc:
                        raise services.LeadProblem("Enter the follow-up as a date.") from exc
                messages.success(request, "Added to the timeline.")
            else:
                raise services.LeadProblem("Nothing to do.")
            return redirect("console:lead_detail", lead.id)
        except services.LeadProblem as problem:
            messages.error(request, problem.message)
            lead.refresh_from_db()

    today = _today()
    return render(
        request,
        "console/lead_detail.html",
        {
            "lead": lead,
            "tone": _TONES[lead.status],
            "state_label": STATE_LABELS.get(lead.state, ""),
            "invited_by": _invited_by(lead),
            "school_type_label": SchoolType(lead.school_type).label if lead.school_type in SchoolType.values else "",
            "whatsapp": _whatsapp(lead),
            "timeline": lead.activities.select_related("author"),
            "overdue": lead.is_open and lead.next_follow_up and lead.next_follow_up <= today,
            "today": today,
            "system_kind": ActivityKind.SYSTEM,
            "tab": "leads",
            **_choices(),
        },
    )


@staff_member_required
def lead_import(request):
    unions = [(u, "\u00a0\u00a0\u00a0" * depth + ("\u2514 " if depth else "")) for u, depth in _unions()]
    picked = request.POST.get("union") or request.GET.get("union", "")
    include_chapters = (request.POST.get("chapters") or request.GET.get("chapters", "on")) == "on"
    union = SchoolProprietorAssociation.objects.filter(id=picked).first() if picked else None
    if picked and union is None:
        messages.error(request, "Choose a union from the list.")

    if request.method == "POST" and union is not None:
        try:
            result = services.import_union(union, include_chapters=include_chapters, consent=request.POST.get("consent") == "on", actor=request.user)
        except services.LeadProblem as problem:
            messages.error(request, problem.message)
        else:
            parts = [f"{result['imported']} new lead{'s' if result['imported'] != 1 else ''} from {union.name}."]
            if result["already_leads"]:
                parts.append(f"{result['already_leads']} already leads.")
            if result["customers"]:
                parts.append(f"{result['customers']} already on SkulGen.")
            if result["no_contact"]:
                parts.append(f"{result['no_contact']} with no phone or email.")
            messages.success(request, " ".join(parts))
            for line in result["skipped"][:10]:
                messages.warning(request, f"Not imported - {line}")
            return redirect(f"{reverse('console:leads')}?source=union")

    plan = services.union_candidates(union, include_chapters=include_chapters) if union else None
    return render(
        request,
        "console/lead_import.html",
        {"unions": unions, "union": union, "include_chapters": include_chapters, "plan": plan, "preview": plan["new"][:100] if plan else [], "tab": "leads"},
    )


def _invited_by(lead):
    """The school whose invite link the lead came through (skulgen.com/?ref=CODE), if any."""
    if not lead.referral_code:
        return None
    from apps.promotions.models import ReferralCode

    found = ReferralCode.objects.select_related("school").filter(code=lead.referral_code).first()
    return found.school if found else None
