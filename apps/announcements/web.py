"""The two links in a campaign email, opened in a browser:

  /m/c/<delivery>/   the button: counts the press, then goes on to the campaign's link
  /m/u/<delivery>/   stop SkulGen news by email: asks, then does it on "Stop"

The unsubscribe link also takes a POST with no page at all, which is how mail
apps' own "Unsubscribe" button works (RFC 8058, List-Unsubscribe-Post), so it
cannot ask for a CSRF token. It only ever turns marketing email off for the
person the email was sent to.
"""

from django.conf import settings
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from . import services
from .models import CampaignDelivery, DeliveryChannel


def _delivery(delivery_id) -> CampaignDelivery:
    delivery = CampaignDelivery.objects.select_related("campaign").filter(id=delivery_id, channel=DeliveryChannel.EMAIL).first()
    if delivery is None:
        raise Http404
    return delivery


def _masked(address: str) -> str:
    name, _, domain = address.partition("@")
    return f"{name[:2]}{'*' * max(len(name) - 2, 1)}@{domain}"


@never_cache
def click(request, delivery_id):
    delivery = _delivery(delivery_id)
    services.record_email_click(delivery)
    target = delivery.campaign.button_url
    if not target.startswith(("https://", "http://")):
        target = settings.SIGN_IN_WEB_URL
    return HttpResponseRedirect(target)


@csrf_exempt
@never_cache
def unsubscribe(request, delivery_id):
    delivery = _delivery(delivery_id)
    done = request.method == "POST"
    if done:
        services.unsubscribe(delivery)
    response = render(request, "announcements/unsubscribe.html", {"done": done, "masked": _masked(delivery.address)})
    response["Referrer-Policy"] = "no-referrer"
    return response
