"""Marketing, from SkulGen's side: campaigns to schools (apps.announcements).

  /console/marketing/                       every campaign, newest first
  /console/marketing/campaigns/new/         write one (saved as a draft)
  /console/marketing/campaigns/<id>/        who it reaches, how it looks, send it, its numbers
  /console/marketing/campaigns/<id>/edit/   change a draft
"""

from datetime import datetime

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.announcements import audience, emails, services, termii
from apps.announcements.models import AudienceGroup, Campaign, CampaignStatus, SchoolScope
from apps.billing.models import SubscriptionStatus
from apps.schools.models import School, SchoolType
from apps.schools.places import STATE_LABELS, STATES, lga_key
from apps.transferverify.models import SchoolProprietorAssociation

_LIST_FIELDS = ("audience_groups", "states", "lgas", "plan_statuses", "school_types", "unions", "schools")


def _when(raw: str):
    """A datetime-local value ("2026-12-20T09:00"), in Lagos time."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return timezone.make_aware(datetime.fromisoformat(raw))
    except ValueError as exc:
        raise services.CampaignProblem("Enter the start and end as a date and time.") from exc


def _form_data(request) -> dict:
    data = {key: request.POST.get(key, "") for key in ("title", "body", "button_label", "button_url", "sms_text", "kind", "school_scope")}
    for key in ("by_popup", "by_inbox", "by_email", "by_sms"):
        data[key] = request.POST.get(key) == "on"
    for key in _LIST_FIELDS:
        data[key] = request.POST.getlist(key)
    data["effective_from"] = _when(request.POST.get("effective_from"))
    data["effective_until"] = _when(request.POST.get("effective_until"))
    return data


def _picture(request) -> bytes | None:
    upload = request.FILES.get("picture")
    if not upload:
        return None
    return upload.read(services.PICTURE_MAX_BYTES + 1)


def _unions():
    """Every union with its chapters under it, for picking from: (union, depth)."""
    everyone = list(SchoolProprietorAssociation.objects.order_by("name"))
    children = {}
    for union in everyone:
        children.setdefault(union.parent_id, []).append(union)
    ordered = []

    def walk(parent_id, depth):
        for union in children.get(parent_id, []):
            ordered.append((union, depth))
            walk(union.id, depth + 1)

    walk(None, 0)
    return ordered


def _lga_choices():
    """Each LGA schools have given, once, however it was spelled."""
    found = {}
    for lga in School.objects.filter(is_active=True).exclude(lga="").values_list("lga", flat=True):
        found.setdefault(lga_key(lga), lga)
    return sorted(found.values(), key=str.lower)


def _local(value):
    return timezone.localtime(value).strftime("%Y-%m-%dT%H:%M") if value else ""


def _describe_schools(campaign: Campaign) -> str:
    if campaign.school_scope == SchoolScope.ALL:
        return "Every school"
    if campaign.school_scope == SchoolScope.CHOSEN:
        names = list(campaign.schools.order_by("name").values_list("name", flat=True)[:4])
        more = campaign.schools.count() - len(names)
        return ", ".join(names) + (f" and {more} more" if more > 0 else "")
    parts = []
    if campaign.states:
        parts.append(", ".join(STATE_LABELS.get(s, s) for s in campaign.states))
    if campaign.lgas:
        parts.append("LGA " + ", ".join(campaign.lgas))
    if campaign.plan_statuses:
        labels = dict(SubscriptionStatus.choices)
        parts.append("plan " + ", ".join(labels.get(s, s) for s in campaign.plan_statuses))
    if campaign.school_types:
        labels = dict(SchoolType.choices)
        parts.append(", ".join(labels.get(t, t) for t in campaign.school_types))
    unions = list(campaign.unions.values_list("name", flat=True))
    if unions:
        parts.append("members of " + ", ".join(unions))
    return "; ".join(parts) or "Every school"


def _describe_groups(campaign: Campaign) -> str:
    labels = dict(AudienceGroup.choices)
    return ", ".join(labels.get(g, g).split(" (")[0] for g in campaign.audience_groups) or "Nobody yet"


def _is_live(campaign: Campaign, now) -> bool:
    return campaign.status in (CampaignStatus.SENDING, CampaignStatus.SENT) and not (
        campaign.effective_until and campaign.effective_until <= now
    )


@staff_member_required
def campaigns(request):
    now = timezone.now()
    rows = []
    for campaign in Campaign.objects.prefetch_related("schools", "unions")[:200]:
        rows.append(
            {
                "campaign": campaign,
                "schools": _describe_schools(campaign),
                "groups": _describe_groups(campaign),
                "live": _is_live(campaign, now),
                "ended": bool(campaign.effective_until and campaign.effective_until <= now and campaign.status != CampaignStatus.DRAFT),
            }
        )
    return render(request, "console/marketing_campaigns.html", {"rows": rows})


@staff_member_required
def campaign_edit(request, campaign_id=None):
    campaign = get_object_or_404(Campaign, id=campaign_id) if campaign_id else None
    if campaign is not None and campaign.status != CampaignStatus.DRAFT:
        messages.error(request, "Only a draft can be changed. Copy it to make a new one.")
        return redirect(reverse("console:campaign_detail", args=[campaign.id]))
    if request.method == "POST":
        try:
            campaign = services.save_draft(
                campaign,
                _form_data(request),
                picture=_picture(request),
                remove_picture=request.POST.get("remove_picture") == "on",
                actor=request.user,
            )
        except services.CampaignProblem as problem:
            messages.error(request, str(problem))
            return render(request, "console/marketing_campaign_form.html", _form_context(campaign, request.POST), status=400)
        messages.success(request, "Draft saved. Check who it reaches and how it looks, then send it.")
        return redirect(reverse("console:campaign_detail", args=[campaign.id]))
    return render(request, "console/marketing_campaign_form.html", _form_context(campaign, None))


def _form_context(campaign: Campaign | None, posted) -> dict:
    """What the form shows: what was just typed (after a problem), else the draft, else blanks."""
    if posted is not None:
        values = {key: posted.get(key, "") for key in ("title", "body", "button_label", "button_url", "sms_text", "kind", "school_scope", "effective_from", "effective_until")}
        for key in ("by_popup", "by_inbox", "by_email", "by_sms"):
            values[key] = posted.get(key) == "on"
        chosen = {key: posted.getlist(key) for key in _LIST_FIELDS}
    elif campaign is not None:
        values = {
            "title": campaign.title, "body": campaign.body, "button_label": campaign.button_label,
            "button_url": campaign.button_url, "sms_text": campaign.sms_text,
            "kind": "marketing" if campaign.is_marketing else "service", "school_scope": campaign.school_scope,
            "effective_from": _local(campaign.effective_from), "effective_until": _local(campaign.effective_until),
            "by_popup": campaign.by_popup, "by_inbox": campaign.by_inbox, "by_email": campaign.by_email, "by_sms": campaign.by_sms,
        }
        chosen = {
            "audience_groups": campaign.audience_groups, "states": campaign.states, "lgas": campaign.lgas,
            "plan_statuses": campaign.plan_statuses, "school_types": campaign.school_types,
            "unions": [str(u) for u in campaign.unions.values_list("id", flat=True)],
            "schools": [str(s) for s in campaign.schools.values_list("id", flat=True)],
        }
    else:
        values = {"kind": "marketing", "school_scope": SchoolScope.ALL, "by_popup": True}
        chosen = {key: [] for key in _LIST_FIELDS}
    return {
        "campaign": campaign,
        "values": values,
        "chosen": chosen,
        "groups": AudienceGroup.choices,
        "states": STATES,
        "lgas": _lga_choices(),
        "plan_statuses": SubscriptionStatus.choices,
        "school_types": SchoolType.choices,
        "unions": _unions(),
        "schools": School.objects.filter(is_active=True).order_by("name"),
        "sms_ready": termii.is_configured(),
        "picture_url": emails.picture_url(campaign) if campaign else "",
    }


def _act(request, campaign: Campaign, action: str):
    if action == "send":
        campaign = services.send(campaign, actor=request.user)
        if campaign.effective_from > timezone.now():
            when = timezone.localtime(campaign.effective_from).strftime("%d %b %Y, %H:%M")
            return f"Scheduled. It starts on {when}."
        return "Sent. The pop-up shows now; inbox messages, emails and texts go out within a minute."
    if action == "unschedule":
        services.unschedule(campaign)
        return "Taken back to a draft. Nothing was sent."
    if action == "end":
        services.end(campaign)
        return "Ended. The pop-up no longer shows and nothing more will be sent."
    if action == "test_email":
        to = request.POST.get("to", "").strip() or request.user.email
        services.send_test_email(campaign, to)
        return f"Test email sent to {to}."
    if action == "test_sms":
        services.send_test_sms(campaign, request.POST.get("phone", ""))
        return "Test text sent."
    raise services.CampaignProblem("Unknown action.")


@staff_member_required
def campaign_detail(request, campaign_id):
    campaign = get_object_or_404(Campaign, id=campaign_id)
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "copy":
            fresh = services.copy(campaign, actor=request.user)
            messages.success(request, "Copied as a new draft.")
            return redirect(reverse("console:campaign_edit", args=[fresh.id]))
        try:
            messages.success(request, _act(request, campaign, action))
        except services.CampaignProblem as problem:
            messages.error(request, str(problem))
        except termii.SmsError as problem:
            messages.error(request, f"The text was not sent: {problem}")
        except Exception as problem:  # the email provider's own refusal, shown as it came
            messages.error(request, f"The email was not sent: {problem or type(problem).__name__}")
        return redirect(reverse("console:campaign_detail", args=[campaign.id]))

    now = timezone.now()
    not_sent = campaign.status in (CampaignStatus.DRAFT, CampaignStatus.SCHEDULED)
    reach = audience.reach_summary(campaign) if not_sent or not campaign.reach else campaign.reach
    group_labels = dict(AudienceGroup.choices)
    return render(
        request,
        "console/marketing_campaign_detail.html",
        {
            "campaign": campaign,
            "not_sent": not_sent,
            "live": _is_live(campaign, now),
            "ended": bool(campaign.effective_until and campaign.effective_until <= now and not not_sent),
            "starts_later": bool(campaign.effective_from and campaign.effective_from > now),
            "problems": services.problems_before_sending(campaign) if campaign.status == CampaignStatus.DRAFT else [],
            "reach": reach,
            "reach_groups": [(group_labels.get(g, g), n) for g, n in (reach.get("byGroup") or {}).items()],
            "schools_text": _describe_schools(campaign),
            "groups_text": _describe_groups(campaign),
            "sample_schools": audience.matching_schools(campaign)[:30] if not_sent else [],
            "numbers": None if not_sent else services.numbers(campaign),
            "failures": [] if not_sent else services.recent_failures(campaign),
            "picture_url": emails.picture_url(campaign),
            "paragraphs": [p.strip() for p in campaign.body.split("\n") if p.strip()],
            "sms_ready": termii.is_configured(),
            "sms_cost_pages": (reach.get("phones") or 0) * (reach.get("smsPages") or 0),
        },
    )
