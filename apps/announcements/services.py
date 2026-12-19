"""Writing, sending and ending campaigns - what the console's Marketing pages do.

A campaign is written as a draft, checked (who it reaches, how it looks), then
sent: now, or at a time set in advance. Sending only marks it scheduled; the
send_campaigns command (apps.announcements.sending) does the rest within a
minute. A scheduled campaign can be taken back to a draft until it starts; one
that has started can only be ended, which stops its pop-up and anything it has
not sent yet. Nothing is ever deleted: a campaign stays as the record of what
was sent, to whom, and when.
"""

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.billing.models import SubscriptionStatus
from apps.notifications.models import Notification
from apps.schools.models import School, SchoolType
from apps.schools.places import STATE_VALUES, clean_lga

from . import audience, emails, termii
from .models import (
    AudienceGroup,
    Campaign,
    CampaignDelivery,
    CampaignStatus,
    CampaignView,
    DeliveryChannel,
    DeliveryStatus,
    SchoolScope,
)

PICTURE_MAX_BYTES = 1024 * 1024
_PICTURE_TYPES = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}


class CampaignProblem(ValueError):
    """Something about the campaign the person writing it must fix."""


def picture_type(data: bytes) -> str:
    for magic, kind in _PICTURE_TYPES.items():
        if data.startswith(magic):
            return kind
    return ""


def _clean_list(values, allowed) -> list[str]:
    return [value for value in dict.fromkeys(values or []) if value in allowed]


def save_draft(campaign: Campaign | None, data: dict, *, picture: bytes | None = None, remove_picture=False, actor=None) -> Campaign:
    """Creates or changes a draft from the console form's values. Raises CampaignProblem."""
    if campaign is not None and campaign.status != CampaignStatus.DRAFT:
        raise CampaignProblem("Only a draft can be changed. Copy this campaign to make a new one.")
    campaign = campaign or Campaign(created_by=actor)
    campaign.title = (data.get("title") or "").strip()[:120]
    campaign.body = (data.get("body") or "").strip()
    campaign.button_label = (data.get("button_label") or "").strip()[:40]
    campaign.button_url = (data.get("button_url") or "").strip()[:500]
    campaign.sms_text = " ".join((data.get("sms_text") or "").split())[:480]
    campaign.by_popup = bool(data.get("by_popup"))
    campaign.by_inbox = bool(data.get("by_inbox"))
    campaign.by_email = bool(data.get("by_email"))
    campaign.by_sms = bool(data.get("by_sms"))
    campaign.is_marketing = data.get("kind", "marketing") != "service"
    campaign.audience_groups = _clean_list(data.get("audience_groups"), AudienceGroup.values)
    scope = data.get("school_scope")
    campaign.school_scope = scope if scope in SchoolScope.values else SchoolScope.ALL
    campaign.states = _clean_list(data.get("states"), STATE_VALUES)
    campaign.lgas = [lga for lga in dict.fromkeys(clean_lga(v) for v in data.get("lgas") or []) if lga]
    campaign.plan_statuses = _clean_list(data.get("plan_statuses"), SubscriptionStatus.values)
    campaign.school_types = _clean_list(data.get("school_types"), SchoolType.values)
    campaign.effective_from = data.get("effective_from")
    campaign.effective_until = data.get("effective_until")

    if not campaign.title:
        raise CampaignProblem("Give the campaign a title.")
    if not campaign.body:
        raise CampaignProblem("Write the message.")
    if bool(campaign.button_label) != bool(campaign.button_url):
        raise CampaignProblem("A button needs both its words and the link it opens.")
    if campaign.button_url and not campaign.button_url.startswith(("https://", "http://")):
        raise CampaignProblem("The button's link must start with https://.")
    if campaign.effective_from and campaign.effective_until and campaign.effective_until <= campaign.effective_from:
        raise CampaignProblem("It must end after it starts.")
    if picture is not None:
        if len(picture) > PICTURE_MAX_BYTES:
            raise CampaignProblem("The picture is larger than 1 MB. Use a smaller one.")
        kind = picture_type(picture)
        if not kind:
            raise CampaignProblem("The picture must be a PNG or JPEG.")
        campaign.picture, campaign.picture_type = picture, kind
    elif remove_picture:
        campaign.picture, campaign.picture_type = None, ""

    with transaction.atomic():
        campaign.save()
        union_ids = [u for u in data.get("unions") or [] if u]
        campaign.unions.set(union_ids)
        school_ids = [s for s in data.get("schools") or [] if s]
        campaign.schools.set(School.objects.filter(id__in=school_ids, is_active=True))
    return campaign


def problems_before_sending(campaign: Campaign) -> list[str]:
    """Why this campaign cannot be sent yet; empty when it can."""
    found = []
    if not campaign.channels:
        found.append("Tick at least one way to send it: pop-up, inbox, email or SMS.")
    if not campaign.audience_groups:
        found.append("Tick who it is for: owners, leadership, staff, parents or students.")
    if campaign.school_scope == SchoolScope.CHOSEN and not campaign.schools.exists():
        found.append("Pick the schools it goes to.")
    if campaign.by_sms and not campaign.sms_text:
        found.append("Write the text message for SMS.")
    if campaign.by_sms and not termii.is_configured():
        found.append("SMS is not connected on this server yet (Termii key, base URL and sender ID).")
    if campaign.effective_until and campaign.effective_until <= timezone.now():
        found.append("Its end time has already passed.")
    return found


def send(campaign: Campaign, *, actor=None) -> Campaign:
    """Marks a draft to go out at its start time, or now. Raises CampaignProblem."""
    with transaction.atomic():
        campaign = Campaign.objects.select_for_update().get(id=campaign.id)
        if campaign.status != CampaignStatus.DRAFT:
            raise CampaignProblem("This campaign has already been sent.")
        found = problems_before_sending(campaign)
        if found:
            raise CampaignProblem(" ".join(found))
        now = timezone.now()
        if campaign.effective_from is None or campaign.effective_from < now:
            campaign.effective_from = now
        campaign.status = CampaignStatus.SCHEDULED
        campaign.save(update_fields=["effective_from", "status", "updated_at"])
    return campaign


def unschedule(campaign: Campaign) -> Campaign:
    """Takes a campaign that has not started yet back to a draft."""
    with transaction.atomic():
        campaign = Campaign.objects.select_for_update().get(id=campaign.id)
        if campaign.status != CampaignStatus.SCHEDULED:
            raise CampaignProblem("Only a campaign that has not started yet can be taken back.")
        campaign.status = CampaignStatus.DRAFT
        campaign.save(update_fields=["status", "updated_at"])
    return campaign


def end(campaign: Campaign) -> Campaign:
    """Stops the pop-up from now on and cancels anything not sent yet."""
    now = timezone.now()
    with transaction.atomic():
        campaign = Campaign.objects.select_for_update().get(id=campaign.id)
        if campaign.status in (CampaignStatus.DRAFT, CampaignStatus.SCHEDULED):
            raise CampaignProblem("It has not started. Take it back to a draft instead.")
        if campaign.effective_until and campaign.effective_until <= now:
            raise CampaignProblem("This campaign has already ended.")
        campaign.effective_until = now
        campaign.deliveries.filter(status=DeliveryStatus.PENDING).update(status=DeliveryStatus.SKIPPED, detail="ended")
        if campaign.status == CampaignStatus.SENDING:
            campaign.status, campaign.finished_at = CampaignStatus.SENT, now
        campaign.save(update_fields=["effective_until", "status", "finished_at", "updated_at"])
    return campaign


def copy(campaign: Campaign, *, actor=None) -> Campaign:
    """A new draft with the same message, picture and audience."""
    fresh = Campaign.objects.create(
        title=campaign.title[:120],
        body=campaign.body,
        picture=campaign.picture,
        picture_type=campaign.picture_type,
        button_label=campaign.button_label,
        button_url=campaign.button_url,
        sms_text=campaign.sms_text,
        by_popup=campaign.by_popup,
        by_inbox=campaign.by_inbox,
        by_email=campaign.by_email,
        by_sms=campaign.by_sms,
        is_marketing=campaign.is_marketing,
        audience_groups=list(campaign.audience_groups),
        school_scope=campaign.school_scope,
        states=list(campaign.states),
        lgas=list(campaign.lgas),
        plan_statuses=list(campaign.plan_statuses),
        school_types=list(campaign.school_types),
        created_by=actor,
    )
    fresh.unions.set(campaign.unions.all())
    fresh.schools.set(campaign.schools.all())
    return fresh


def send_test_email(campaign: Campaign, to: str) -> None:
    """The email as people will get it, to one address, now. Raises what sending raises."""
    emails.compose(campaign, to=to, school_name="your school").send(fail_silently=False)


def send_test_sms(campaign: Campaign, phone: str) -> str:
    number = audience.international(phone)
    if not number:
        raise CampaignProblem("Enter a Nigerian mobile number, e.g. 08031234567.")
    if not campaign.sms_text:
        raise CampaignProblem("Write the text message first.")
    return termii.send(number, campaign.sms_text)


def numbers(campaign: Campaign) -> dict:
    """What happened to a campaign, by way it was sent."""
    by = {}
    rows = campaign.deliveries.values("channel", "status").annotate(n=Count("id"))
    for row in rows:
        by.setdefault(row["channel"], {})[row["status"]] = row["n"]
    deliveries = campaign.deliveries
    inbox = Notification.objects.filter(kind="campaign", data__campaignId=str(campaign.id))
    views = CampaignView.objects.filter(campaign=campaign)
    result = {
        "popup": {"seen": views.count(), "clicked": views.filter(clicked_at__isnull=False).count()},
        "inbox": {"delivered": inbox.count(), "read": inbox.filter(read_at__isnull=False).count()},
    }
    for channel in DeliveryChannel.values:
        counts = by.get(channel, {})
        result[channel] = {
            "waiting": counts.get(DeliveryStatus.PENDING, 0),
            "sent": counts.get(DeliveryStatus.SENT, 0),
            "failed": counts.get(DeliveryStatus.FAILED, 0),
            "optedOut": deliveries.filter(channel=channel, status=DeliveryStatus.SKIPPED, detail="opted_out").count(),
            "notSentEnded": deliveries.filter(channel=channel, status=DeliveryStatus.SKIPPED, detail="ended").count(),
        }
    result["email"]["clicked"] = deliveries.filter(channel=DeliveryChannel.EMAIL, clicked_at__isnull=False).count()
    result["email"]["unsubscribed"] = deliveries.filter(unsubscribed_at__isnull=False).count()
    return result


def recent_failures(campaign: Campaign, limit: int = 20):
    return campaign.deliveries.filter(Q(status=DeliveryStatus.FAILED) | Q(status=DeliveryStatus.PENDING, attempts__gt=0)).order_by("-created_at")[:limit]


def record_seen(campaign: Campaign, membership) -> CampaignView:
    view, _ = CampaignView.objects.get_or_create(campaign=campaign, membership=membership)
    return view


def record_clicked(campaign: Campaign, membership) -> CampaignView:
    view = record_seen(campaign, membership)
    if view.clicked_at is None:
        view.clicked_at = timezone.now()
        view.save(update_fields=["clicked_at"])
    return view


def record_email_click(delivery: CampaignDelivery) -> None:
    if delivery.clicked_at is None:
        CampaignDelivery.objects.filter(id=delivery.id, clicked_at__isnull=True).update(clicked_at=timezone.now())


def unsubscribe(delivery: CampaignDelivery) -> None:
    """The person behind this email stops getting SkulGen's marketing by email."""
    from apps.accounts.models import User

    if delivery.user_id:
        User.objects.filter(id=delivery.user_id).update(marketing_emails=False)
    if delivery.unsubscribed_at is None:
        CampaignDelivery.objects.filter(id=delivery.id).update(unsubscribed_at=timezone.now())
