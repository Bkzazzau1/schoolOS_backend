"""A campaign as an email: the picture, the message and the button, from SkulGen.

The button goes through this server first (/m/c/<delivery>/), so the console can
count who pressed it, then on to the campaign's own link. A marketing email ends
with a link to stop SkulGen's news by email (/m/u/<delivery>/), also offered to
mail apps as a one-click "unsubscribe" (List-Unsubscribe); a service notice does
not, because it is not optional.
"""

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from .models import Campaign, CampaignDelivery


def picture_url(campaign: Campaign) -> str:
    if not campaign.picture_type:
        return ""
    version = int(campaign.updated_at.timestamp()) if campaign.updated_at else 0
    return f"{settings.PUBLIC_BASE_URL}/api/v1/campaigns/{campaign.id}/picture/?v={version}"


def click_url(delivery: CampaignDelivery) -> str:
    return f"{settings.PUBLIC_BASE_URL}/m/c/{delivery.id}/"


def unsubscribe_url(delivery: CampaignDelivery) -> str:
    return f"{settings.PUBLIC_BASE_URL}/m/u/{delivery.id}/"


def compose(campaign: Campaign, *, to: str, delivery: CampaignDelivery | None = None, school_name: str = "") -> EmailMultiAlternatives:
    """The email for one person. Without a delivery (a test sent from the console)
    the button goes straight to its link and there is no unsubscribe link."""
    button = ""
    if campaign.button_label and campaign.button_url:
        button = click_url(delivery) if delivery else campaign.button_url
    unsubscribe = unsubscribe_url(delivery) if delivery and campaign.is_marketing else ""
    context = {
        "campaign": campaign,
        "paragraphs": [p.strip() for p in campaign.body.split("\n") if p.strip()],
        "picture": picture_url(campaign),
        "button": button,
        "school_name": school_name,
        "unsubscribe": unsubscribe,
        "sign_in": settings.SIGN_IN_WEB_URL,
    }
    message = EmailMultiAlternatives(
        subject=campaign.title,
        body=render_to_string("announcements/campaign_email.txt", context),
        from_email=settings.CAMPAIGN_FROM_EMAIL,
        to=[to],
    )
    message.attach_alternative(render_to_string("announcements/campaign_email.html", context), "text/html")
    if unsubscribe:
        message.extra_headers["List-Unsubscribe"] = f"<{unsubscribe}>"
        message.extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    return message
