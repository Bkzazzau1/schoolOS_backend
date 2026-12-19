"""Sending campaigns: run every minute by the send_campaigns command.

1. start_due: each campaign sent from the console whose start time has come is
   expanded - its inbox messages are made, and one CampaignDelivery is queued per
   email address and per phone number (people who turned off marketing are
   recorded as not sent, so the console can count them).
2. work_queue: queued emails and texts are sent, oldest first, for up to a time
   budget, so one run never overlaps the next. A failure is tried again on later
   runs, up to MAX_ATTEMPTS, unless the provider says retrying cannot help.
3. finish: a campaign with nothing left waiting is marked sent.

Campaign texts go on Termii's promotional ("generic") route, which MTN does not
deliver between 8 PM and 8 AM, so texts wait for 8 AM (Lagos time) when that
route is used. Ending a campaign stops whatever it has not sent yet.
"""

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.notifications.services import notify_many

from . import audience, emails, termii
from .models import Campaign, CampaignDelivery, CampaignStatus, DeliveryChannel, DeliveryStatus

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
INBOX_CHUNK = 500
LAGOS = ZoneInfo("Africa/Lagos")


def sms_quiet_hours(now: datetime) -> bool:
    if settings.TERMII_CHANNEL != "generic":
        return False
    hour = now.astimezone(LAGOS).hour
    return hour < 8 or hour >= 20


def inbox_data(campaign: Campaign) -> dict:
    return {
        "campaignId": str(campaign.id),
        "buttonLabel": campaign.button_label,
        "buttonUrl": campaign.button_url,
        "pictureUrl": emails.picture_url(campaign),
    }


def _queue(campaign: Campaign, channel: str, folks: list, now) -> int:
    rows, seen = [], set()
    for person in folks:
        address = person.email if channel == DeliveryChannel.EMAIL else person.phone
        if not address or address in seen:
            continue
        seen.add(address)
        wants = person.user.marketing_emails if channel == DeliveryChannel.EMAIL else person.user.marketing_sms
        opted_out = campaign.is_marketing and not wants
        rows.append(
            CampaignDelivery(
                campaign=campaign,
                channel=channel,
                user=person.user,
                school=person.school,
                address=address,
                status=DeliveryStatus.SKIPPED if opted_out else DeliveryStatus.PENDING,
                detail="opted_out" if opted_out else "",
            )
        )
    CampaignDelivery.objects.bulk_create(rows, ignore_conflicts=True, batch_size=1000)
    return sum(1 for row in rows if row.status == DeliveryStatus.PENDING)


def expand(campaign: Campaign, now) -> None:
    """Makes the inbox messages and queues the emails and texts of one campaign."""
    schools = audience.matching_schools(campaign)
    member_list = audience.memberships(campaign, schools)
    folks = audience.people(member_list)
    if campaign.by_inbox:
        data = inbox_data(campaign)
        for start in range(0, len(member_list), INBOX_CHUNK):
            notify_many(member_list[start : start + INBOX_CHUNK], "campaign", campaign.title, campaign.body, data)
    waiting = 0
    if campaign.by_email:
        waiting += _queue(campaign, DeliveryChannel.EMAIL, folks, now)
    if campaign.by_sms and campaign.sms_text:
        waiting += _queue(campaign, DeliveryChannel.SMS, folks, now)
    campaign.reach = audience.reach_summary(campaign)
    campaign.sent_at = now
    campaign.status = CampaignStatus.SENDING if waiting else CampaignStatus.SENT
    campaign.finished_at = None if waiting else now
    campaign.save(update_fields=["reach", "sent_at", "status", "finished_at", "updated_at"])


def start_due(now=None) -> int:
    now = now or timezone.now()
    started = 0
    due = Campaign.objects.filter(status=CampaignStatus.SCHEDULED, effective_from__lte=now).values_list("id", flat=True)
    for campaign_id in list(due):
        with transaction.atomic():
            campaign = Campaign.objects.select_for_update().get(id=campaign_id)
            if campaign.status != CampaignStatus.SCHEDULED:
                continue
            expand(campaign, now)
            started += 1
    return started


def _deliver(delivery: CampaignDelivery) -> str:
    campaign = delivery.campaign
    if delivery.channel == DeliveryChannel.EMAIL:
        school_name = delivery.school.name if delivery.school_id else ""
        message = emails.compose(campaign, to=delivery.address, delivery=delivery, school_name=school_name)
        message.send(fail_silently=False)
        return ""
    return termii.send(delivery.address, campaign.sms_text)


def _send_one(delivery: CampaignDelivery, now) -> None:
    campaign, user = delivery.campaign, delivery.user
    if campaign.effective_until and campaign.effective_until <= now:
        delivery.status, delivery.detail = DeliveryStatus.SKIPPED, "ended"
        delivery.save(update_fields=["status", "detail"])
        return
    if campaign.is_marketing and user is not None:
        wants = user.marketing_emails if delivery.channel == DeliveryChannel.EMAIL else user.marketing_sms
        if not wants:
            delivery.status, delivery.detail = DeliveryStatus.SKIPPED, "opted_out"
            delivery.save(update_fields=["status", "detail"])
            return
    delivery.attempts += 1
    try:
        reference = _deliver(delivery)
    except termii.SmsError as problem:
        _failed(delivery, str(problem), permanent=problem.permanent)
        return
    except Exception as problem:  # the email provider's own error, whatever its kind
        logger.warning("Campaign email to delivery %s failed: %s", delivery.id, type(problem).__name__)
        _failed(delivery, str(problem) or type(problem).__name__, permanent=False)
        return
    delivery.status, delivery.detail = DeliveryStatus.SENT, ""
    delivery.provider_reference = reference[:100]
    delivery.sent_at = now
    delivery.save(update_fields=["status", "detail", "provider_reference", "sent_at", "attempts"])


def _failed(delivery: CampaignDelivery, reason: str, *, permanent: bool) -> None:
    delivery.detail = reason[:200]
    if permanent or delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = DeliveryStatus.FAILED
    delivery.save(update_fields=["status", "detail", "attempts"])


def work_queue(now=None, *, budget_seconds: float = 50.0) -> int:
    """Sends what is waiting, oldest first, until the queue or the time runs out.
    Returns how many were handled."""
    now = now or timezone.now()
    deadline = time.monotonic() + budget_seconds
    channels = [DeliveryChannel.EMAIL]
    if termii.is_configured() and not sms_quiet_hours(now):
        channels.append(DeliveryChannel.SMS)
    handled, tried = 0, set()
    while time.monotonic() < deadline:
        batch = list(
            CampaignDelivery.objects.filter(status=DeliveryStatus.PENDING, channel__in=channels)
            .exclude(id__in=tried)
            .select_related("campaign", "user", "school")
            .order_by("created_at", "id")[:50]
        )
        if not batch:
            break
        for delivery in batch:
            if time.monotonic() >= deadline:
                break
            tried.add(delivery.id)
            _send_one(delivery, timezone.now())
            handled += 1
    return handled


def finish(now=None) -> int:
    now = now or timezone.now()
    done = 0
    for campaign in Campaign.objects.filter(status=CampaignStatus.SENDING):
        if not campaign.deliveries.filter(status=DeliveryStatus.PENDING).exists():
            campaign.status, campaign.finished_at = CampaignStatus.SENT, now
            campaign.save(update_fields=["status", "finished_at", "updated_at"])
            done += 1
    return done


def run(now=None, *, budget_seconds: float = 50.0) -> dict:
    now = now or timezone.now()
    return {
        "started": start_due(now),
        "handled": work_queue(now, budget_seconds=budget_seconds),
        "finished": finish(),
    }
